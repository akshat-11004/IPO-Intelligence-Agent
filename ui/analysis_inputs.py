from hashlib import sha256

import pandas as pd
import streamlit as st
from pydantic import BaseModel, ValidationError

from data_sources.analysis_models import (
    AnalysisInputs, CapitalInputs, Disclosures, FinancialYear, GMPObservation, MarketClose, Peer,
    SubscriptionObservation, knowledge_time,
)
from data_sources.analysis_provider import CSV_TYPES, csv_header, manual_reference, parse_evidence_csv, present
from data_sources.import_provider import validation_summary
from data_sources.models import utc_now
from data_sources.rhp_provider import DocumentExtract, extract_pdf, proposed_values
from services.fundamentals import MONEY_FIELDS
from ui.strategy_settings import archive


MARKET_KEY = "market:session"
SCOPE = {
    GMPObservation: "gmp", SubscriptionObservation: "subscription", FinancialYear: "financials",
    Peer: "peers", MarketClose: "market", CapitalInputs: "capital", Disclosures: "disclosures",
}


def store_observation(ipo_id: str, row):
    key = MARKET_KEY if isinstance(row, MarketClose) else ipo_id
    archive().add(SCOPE[type(row)], key, row, knowledge_time(row.source), utc_now())


def session_evidence(ipo_id: str) -> AnalysisInputs:
    now = utc_now()
    storage = archive()

    def read(model):
        return storage.entries(SCOPE[model], MARKET_KEY if model is MarketClose else ipo_id, now, model)

    documents = st.session_state.get("reviewed_documents", {})
    pending = st.session_state.get("pdf_extractions", {}).get(ipo_id)
    return AnalysisInputs(
        gmp=read(GMPObservation), subscription=read(SubscriptionObservation), financials=read(FinancialYear),
        capital=next(reversed(read(CapitalInputs)), None), peers=read(Peer), market=read(MarketClose),
        disclosures=next(reversed(read(Disclosures)), None),
        sector_index=st.session_state.get("issue_sector_index", {}).get(ipo_id) or None,
        unreviewed_pdf=bool(pending and (ipo_id, pending[0]) not in documents),
    )


def input_panel(ipo_id: str):
    with st.expander("Add evidence for this analysis"):
        st.caption("Uploads and manual entries are private to this session. Use sources you have permission to use.")
        sectors = st.session_state.setdefault("issue_sector_index", {})
        sectors[ipo_id] = st.text_input(
            "Sector index to use for this IPO", value=sectors.get(ipo_id, ""),
            key=f"sector-selection:{ipo_id}", help="Enter the matching sector name from your market data upload.",
        ).strip()
        csv_tab, manual_tab, pdf_tab = st.tabs(["Data CSV", "Manual entry", "Review RHP PDF"])
        with csv_tab:
            import_panel(ipo_id)
        with manual_tab:
            manual_panel(ipo_id)
        with pdf_tab:
            pdf_panel(ipo_id)


def import_panel(ipo_id: str):
    kind = st.selectbox("CSV data type", list(CSV_TYPES), key=f"kind:{ipo_id}")
    model = CSV_TYPES[kind]
    st.download_button("Download data CSV header", ",".join(csv_header(model)) + "\n",
                       f"ipo-{SCOPE[model]}.csv", mime="text/csv", key=f"csv-template:{ipo_id}:{kind}")
    defaults = {}
    if model is MarketClose:
        st.caption("Use permitted daily close data. Market closes can be reused for other IPOs in this session.")
        st.link_button("NSE Indices historical reports", "https://www.niftyindices.com/reports/historical-data")
        series = st.selectbox("Series for Date/Close files", ["Nifty 50", "Sector", "India VIX"])
        index_name = st.text_input("Sector index name for this upload") if series == "Sector" else None
        defaults = {"series": series, "index_name": index_name,
                    "source_url": st.text_input("Original market data source URL") or None}
    if model is FinancialYear:
        st.caption("Financial rows take part in scoring only when verified. Use one labelled unit per row.")
    if model is GMPObservation:
        st.caption("Enter a dated observation using ISO 8601 with a timezone. GMP is unofficial.")
    upload = st.file_uploader("Analysis CSV", type="csv", max_upload_size=2, key=f"csv:{ipo_id}:{kind}")
    if st.button("Import evidence", disabled=upload is None, key=f"import:{ipo_id}") and upload is not None:
        records, errors = parse_evidence_csv(upload.getvalue(), model, defaults=defaults)
        for row in records:
            store_observation(ipo_id, row)
        if records:
            st.success(f"Accepted {len(records):,} observations.")
        if errors:
            st.error("\n\n".join(errors[:10]) + (f"\n\n{len(errors)} errors total." if len(errors) > 10 else ""))
        if not records and not errors:
            st.info("The CSV has no data rows.")


def reference_fields(prefix: str, default_page=None, *, pdf_only=False):
    keys = {
        "source_url": st.text_input("Source URL", key=f"{prefix}:url"),
        "observed_at": st.text_input("Observation or publication time (ISO 8601 with timezone)",
                                     key=f"{prefix}:stamp"),
    }
    if pdf_only:
        keys["page"] = st.number_input("PDF page", min_value=1, value=default_page or 1, key=f"{prefix}:page")
    else:
        keys["source_name"] = st.text_input("Source name", key=f"{prefix}:name")
        keys["page"] = st.text_input("Document page (optional)", key=f"{prefix}:page")
    return keys


def manual_panel(ipo_id: str):
    kind = st.selectbox("Record type", ["GMP", "Subscription", "Financial year", "Post-issue capital",
                                        "Peer valuation", "Reviewed disclosures"], key=f"manual-kind:{ipo_id}")
    if kind == "Financial year":
        statement_form(ipo_id, f"manual-statement:{ipo_id}")
        return
    prefix = f"analysis-manual:{ipo_id}:{kind}"
    with st.form(prefix):
        field = lambda label, name: st.text_input(label, key=f"{prefix}:{name}")
        models: dict[str, type[BaseModel]] = {
            "GMP": GMPObservation, "Subscription": SubscriptionObservation, "Post-issue capital": CapitalInputs,
            "Peer valuation": Peer, "Reviewed disclosures": Disclosures,
        }
        if kind == "GMP":
            values = {"value_inr": field("Unofficial GMP per share (₹)", "gmp")}
        elif kind == "Subscription":
            values = {
                "day": field("Bidding day (YYYY-MM-DD)", "day"),
                "status": st.selectbox("Publication status", ["Ongoing", "Final", "Unconfirmed"]),
                **{key: field(f"{label} (×)", key) for key, label in
                   (("qib", "QIB"), ("nii", "NII"), ("retail", "Retail"), ("overall", "Overall"))},
            }
        elif kind == "Post-issue capital":
            values = {
                "basis": st.selectbox("Accounting basis", ["Consolidated", "Standalone"]),
                "post_issue_diluted_shares_cr": field("Post-issue diluted shares (crore shares)", "shares"),
                "post_issue_equity_cr": field("Post-issue equity (₹ crore)", "equity"),
                "post_issue_diluted_eps_inr": field("Disclosed post-issue diluted EPS (₹)", "eps"),
            }
        elif kind == "Peer valuation":
            values = {"company": field("Peer company", "peer"), "pe": field("Peer P/E", "pe"),
                      "pb": field("Peer price-to-book", "pb")}
        else:
            values = {
                "proceeds_clear": choice("Is the use of proceeds clear?"),
                "top_customer_pct": field("Largest customer revenue share (%)", "top"),
                "material_litigation": choice("Material litigation disclosed?"),
                "note": st.text_area("Reviewed disclosure notes"),
            }
        source_fields = reference_fields(prefix)
        if st.form_submit_button("Save evidence"):
            save_manual(ipo_id, models[kind], values, source_fields)


def choice(label: str):
    value = st.selectbox(label, ["Unknown", "Yes", "No"])
    return {"Unknown": None, "Yes": True, "No": False}[value]


def save_manual(ipo_id, model, values, source_fields, *, label="Manual entry") -> bool:
    try:
        row = model.model_validate({**present(values), "source": manual_reference(source_fields, label)})
        if isinstance(row, (GMPObservation, SubscriptionObservation, Peer)) and not row.source.observed_at:
            raise ValueError("Provide a publication or observation time with a timezone.")
    except ValidationError as error:
        st.error(validation_summary(error))
        return False
    except ValueError as error:
        st.error(str(error))
        return False
    store_observation(ipo_id, row)
    st.success("Saved for this session. Generate a report to apply the new evidence.")
    return True


def statement_form(ipo_id, prefix, data=None, page=None, document: DocumentExtract | None = None):
    data = data or {}
    with st.form(prefix):
        date_col, basis_col, unit_col = st.columns(3)
        period = date_col.text_input("Financial year end (YYYY-MM-DD)", key=f"{prefix}:period")
        basis = basis_col.selectbox("Accounting basis", ["Consolidated", "Standalone"], key=f"{prefix}:basis")
        unit = unit_col.selectbox("Document currency unit", ["INR crore", "INR lakh", "INR million", "INR"], key=f"{prefix}:unit")
        cols = st.columns(3)
        fields = {}
        for index, field in enumerate((*MONEY_FIELDS, "eps_inr")):
            label = field.replace("_", " ").capitalize() if field != "eps_inr" else "EPS (₹ per share)"
            fields[field] = cols[index % 3].text_input(label, str(data[field]) if field in data else "",
                                                       key=f"{prefix}:{field}")
        src = reference_fields(prefix, page, pdf_only=document is not None)
        checked = st.checkbox("I verified the figures, year, accounting basis, units and source", key=f"{prefix}:confirm")
        if st.form_submit_button("Save verified financial year"):
            if not checked:
                st.error("Confirm the statement against the original disclosure before saving.")
            elif document is not None and src["page"] > document.page_count:
                st.error(f"The uploaded PDF contains {document.page_count} pages.")
            else:
                save_manual(ipo_id, FinancialYear, {
                    **fields, "period_end": period, "basis": basis, "unit": unit, "verified": True,
                }, src, label=f"Reviewed RHP · {document.filename}" if document else "Manual financial statement")


def pdf_panel(ipo_id: str):
    st.caption("The extraction identifies candidate sections and tables. Confirm values against the PDF and save each financial year.")
    upload = st.file_uploader("Red Herring Prospectus PDF", type="pdf", max_upload_size=35, key=f"pdf:{ipo_id}")
    extractions = st.session_state.setdefault("pdf_extractions", {})
    st.session_state.setdefault("reviewed_documents", {})
    if st.button("Extract PDF candidates", disabled=upload is None, key=f"extract:{ipo_id}") and upload is not None:
        data = upload.getvalue()
        try:
            with st.spinner("Reading RHP text and tables…"):
                extractions[ipo_id] = (sha256(data).hexdigest(), extract_pdf(data, upload.name))
        except ValueError as error:
            st.error(str(error))
    if ipo_id not in extractions:
        return
    digest, document = extractions[ipo_id]
    st.caption(f"{document.filename} · {document.scanned_pages}/{document.page_count} pages scanned")
    for message in document.messages:
        st.warning(message)
    section = st.selectbox("Disclosure section", list(document.excerpts), key=f"sections:{ipo_id}:{digest}")
    excerpts = document.excerpts[section]
    if excerpts:
        for page_number, excerpt in excerpts:
            st.caption(f"PDF page {page_number}")
            st.text(excerpt)
    else:
        st.info("No matching excerpt was extracted for this section.")
    initial, page = {}, None
    selection = table_id = None
    if document.tables:
        table_id = st.selectbox("Candidate financial table", [
            (page, index) for page, tables in document.tables.items() for index in range(len(tables))
        ], key=f"tables:{ipo_id}:{digest}", format_func=lambda item: f"PDF page {item[0]}, table {item[1]+1}")
        page, index = table_id
        table = document.tables[page][index]
        st.dataframe(pd.DataFrame(table), hide_index=True)
        width = max(map(len, table), default=0)
        if width >= 2:
            selection = st.selectbox("Data column to review", range(1, width),
                                     key=f"table-col:{ipo_id}:{digest}:{table_id}",
                                     format_func=lambda column: f"Column {column + 1}")
            initial = proposed_values(table, selection)
    statement_form(ipo_id, f"rhp:{ipo_id}:{digest}:{table_id}:{selection}", initial, page, document)
    if st.checkbox("Mark extraction reviewed", key=f"reviewed:{ipo_id}:{digest}"):
        st.session_state.reviewed_documents[(ipo_id, digest)] = True
    else:
        st.session_state.reviewed_documents.pop((ipo_id, digest), None)
