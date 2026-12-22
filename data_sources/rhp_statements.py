"""Conservative parsing of annual summary statements in Indian RHPs."""

import re
from datetime import date, datetime
from typing import Literal

import pymupdf
from pydantic import BaseModel, Field

from data_sources.analysis_models import FinancialYear, Reference
from data_sources.base_provider import ProviderError
from data_sources.filing_inputs import ComparablePeer
from data_sources.models import INDIA, utc_now
from services.opening import identity


class Filing(BaseModel):
    source: Reference
    board: Literal["Mainboard", "SME"] | None
    years: list[FinancialYear] = Field(default_factory=list)
    peers: list[ComparablePeer] = Field(default_factory=list)
    pages: dict[str, int] = Field(default_factory=dict)
    company_id: str | None = None
    sections: dict[str, int] = Field(default_factory=dict)


def cover_board(cover, ipo):
    text = " ".join(cover.lower().split())
    issuer = re.split(r"corporate identi(?:fication|ty)|formerly known", cover[:850].lower())[0]
    names = {identity(line) for line in issuer.splitlines() if line.strip().endswith((" limited", " ltd."))}
    name = identity(ipo.name)
    if (
        not name
        or name not in names
        or "red herring prospectus" not in text
        or "draft red herring prospectus" in text[:160]
        or any(
            not d or f"{d:%B} {d.day}, {d.year}".lower() not in text for d in (ipo.open_date, ipo.close_date)
        )
    ):
        raise ProviderError("The RHP cover could not confirm the issuer and bidding dates.")
    if re.search(r"emerge platform|nse emerge|sme platform|bse sme", text):
        return "SME"
    venues = ("bse limited", "national stock exchange of india limited")
    if any(re.search(r"listed on .{0,55}" + a + r".{0,75}" + b, text) for a, b in (venues, venues[::-1])):
        return "Mainboard"


def number(cell):
    value = (cell or "").strip().replace("−", "-")
    negative = value.startswith("(") and value.endswith(")")
    if negative:
        value = value[1:-1].strip()
    if not re.fullmatch(r"-?(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})(?:\.\d+)?", value):
        return None
    if negative and value.startswith("-"):
        return None
    return (-1 if negative else 1) * float(value.replace(",", ""))


def annual_columns(rows, balance=False):
    if not rows or not rows[0] or not any(r and label(r[0]) == "particulars" for r in rows[:3]):
        return {}
    headings = list(rows[0])
    for row in rows[1:12]:
        if not row or label(row[0]) not in ("", "particulars") or len(row) != len(headings):
            break
        headings = [(old or "") + " " + (new or "") for old, new in zip(headings, row)]
    prefix = r"(?:as at )?" if balance else r"(?:for the )?(?:financial )?year ended "
    result = {}
    for i, h in enumerate(headings[1:], 1):
        match = re.fullmatch(prefix + r"march 31,? (20\d\d)", " ".join((h or "").lower().split()))
        if match:
            end = date(int(match[1]), 3, 31)
            if end in result:
                return {}
            result[end] = i
    return result


def label(raw):
    clean = " ".join((raw or "").lower().split())
    return re.sub(r"^(?:(?:[ivx]+\.?|\([a-z]\))\s+)?(?:restated )?", "", clean)


def normal_rows(rows):
    """Collapse split serial numbers and labels before the first period column."""
    if not rows or not rows[0]:
        return []
    start = next(
        (
            j
            for j in range(1, len(rows[0]))
            if any(
                len(r) > j
                and re.match(r"(?:as at|for|year|three|six|nine|twelve|period|march)\b", label(r[j]))
                for r in rows[:3]
            )
        ),
        None,
    )
    if not start:
        return []
    return [[" ".join(c.strip() for c in r[:start] if c and c.strip()), *r[start:]] for r in rows]


def borrowings(rows, i):
    group = None
    components = {}
    for row in rows:
        if not row:
            continue
        key = re.sub(r"^(?:[a-z]\.|[0-9]+|-) +", "", label(row[0])).rstrip(":")
        if key in ("non-current liabilities", "current liabilities"):
            group = key
        if group and key == "borrowings":
            amount = number(row[i]) if i < len(row) else None
            if group in components or amount is None or amount < 0:
                return None
            components[group] = amount
    if len(components) == 2:
        return sum(components.values())


def value(rows, i, pattern):
    cells = [r[i] for r in rows if len(r) > i and re.fullmatch(pattern, label(r[0]))]
    return number(cells[0]) if len(cells) == 1 else None


def reconciled(rows, i):
    revenue = value(rows, i, r"revenue from operations")
    other = value(rows, i, r"other income")
    total = value(rows, i, r"total income(?: \(.*)?")
    before = value(rows, i, r"profit(?:\s*/\s*\(loss\))? before tax(?: \(.*)?")
    tax = value(rows, i, r"total (?:income )?tax expenses?(?: \(.*)?")
    pat = value(rows, i, r"profit (?:after tax(?: for the period / year)?(?: \(.*)?|/ \(loss\) for the year)")
    if None in (revenue, other, total, before, tax, pat) or revenue < 0:
        return None
    if abs(revenue + other - total) > 0.03 or abs(before - tax - pat) > 0.03:
        return None
    eps = value(rows, i, r"diluted (?:\(in (?:₹|inr)\)|earnings /\(loss\) per share \(inr\))")
    return {"revenue": revenue, "pat": pat, "eps_inr": eps}


HEADING = re.compile(
    r"restated (?:(consolidated|standalone) )?statement of (profit and loss|cash flows?|assets and liabilities)"
)


def statement(page):
    title = " ".join(page.get_text().lower().split())[:240]
    heading = HEADING.search(title[:170])
    units = re.findall(r"(?:₹|inr|rs\.?)\s*(million|lakh|crore)s?\b", title)
    if not heading or len(set(units)) != 1:
        return None
    basis = heading[1].title() if heading[1] else "Restated as filed"
    kind = heading[2]
    finder = page.find_tables()
    tables = []
    for table in finder.tables:
        rows = normal_rows(table.extract())
        columns = annual_columns(rows, kind.startswith("assets"))
        if columns:
            tables.append((rows, columns))
    if len(tables) == 1:
        return kind, basis, "INR " + units[0], *tables[0]


def statements(doc, filing):
    for pos in range(min(120, len(doc))):
        page = doc[pos]
        title = " ".join(page.get_text().lower().split())[:170]
        if "statement of profit and loss" not in title:
            continue
        income = statement(page)
        if not income or income[0] != "profit and loss":
            continue
        _, basis, unit, rows, columns = income
        years = {}
        for end, i in columns.items():
            values = reconciled(rows, i)
            if values and end < filing.source.retrieved_at.date():
                years[end] = values
        if not years:
            continue
        filing.pages["Income statement"] = pos + 1
        if (
            pos + 1 < len(doc)
            and any(row and "diluted earnings per share" in label(row[0]) for row in rows[-4:])
            and all(v["eps_inr"] is None for v in years.values())
        ):
            continuation = doc[pos + 1]
            finder = continuation.find_tables()
            if finder.tables:
                tail = normal_rows(finder.tables[0].extract())
                periods = annual_columns(tail)
                if periods.keys() == columns.keys() and tail and label(tail[-1][0]) == "diluted":
                    for end, values in years.items():
                        values["eps_inr"] = value(tail, periods[end], r"diluted")
                    filing.pages["Diluted EPS"] = pos + 2
        for idx, name, kind, fields in [
            (
                pos - 1,
                "Balance sheet",
                "assets",
                {
                    "equity": r"total equity(?: \([a-z]\))?",
                    "assets": r"total assets(?: \(.*)?",
                    "debt": r"total borrowings",
                },
            ),
            (
                pos + 1,
                "Cash flows",
                "cash flow",
                {"operating_cash_flow": r"net cash(?: ?flows?)? .*operating activities(?: \(a\))?"},
            ),
        ]:
            if not 0 <= idx < len(doc):
                continue
            adjacent = statement(doc[idx])
            if not adjacent:
                idx += 1 if idx > pos else -1
                if not 0 <= idx < len(doc):
                    continue
                adjacent = statement(doc[idx])
            if not adjacent or not adjacent[0].startswith(kind) or adjacent[1:3] != (basis, unit):
                continue
            for end, i in adjacent[4].items():
                if end in years:
                    for key, pattern in fields.items():
                        amount = value(adjacent[3], i, pattern)
                        if key == "debt" and amount is None:
                            amount = borrowings(adjacent[3], i)
                        if amount is not None and (key not in ("assets", "debt") or amount >= 0):
                            years[end][key] = amount
                            filing.pages[name] = idx + 1
        source = filing.source.model_copy(update={"page": pos + 1})
        filing.years = [
            FinancialYear(period_end=end, basis=basis, unit=unit, verified=True, source=source, **years[end])
            for end in sorted(years)[-3:]
        ]
        return


def listed_peers(doc, filing, ipo):
    """Use only explicit peer P/E columns with a dated exchange closing price."""
    continuation = None
    for pos in range(65, min(200, len(doc))):
        page = doc[pos]
        text = " ".join(page.get_text().lower().split())
        if "p/e" not in text or "peer" not in text or "diluted" not in text:
            continue
        dates = set(
            re.findall(
                r"closing market price of equity shares on (?:nse|bse) on ([a-z]+ \d{1,2}, 20\d\d)", text
            )
        )
        if len(dates) != 1:
            continue
        try:
            # Reports give a closing date only. Use day-end as a conservative knowledge boundary.
            observed = datetime.strptime(dates.pop(), "%B %d, %Y").replace(
                hour=23, minute=59, second=59, tzinfo=INDIA
            )
        except ValueError:
            continue
        if observed > filing.source.retrieved_at:
            continue
        finder = page.find_tables()
        for t in finder.tables:
            rows = t.extract()
            if not rows or not rows[0] or label(rows[0][0]) not in ("name of company", "name of the company"):
                continue
            columns = [j for j, h in enumerate(rows[0]) if re.fullmatch(r"p/e(?: ratio\(\d+\))?", label(h))]
            if len(columns) != 1:
                continue
            column = columns[0]
            active = continuation == (pos, observed, column)
            for row in rows[1:]:
                if not row or not row[0]:
                    continue
                if label(row[0]) in ("listed peers", "listed peer"):
                    active = True
                    continuation = (pos + 1, observed, column)
                    continue
                name = " ".join(row[0].split()).rstrip("*")
                pe = number(row[column]) if len(row) > column else None
                if (
                    active
                    and pe
                    and pe > 0
                    and name.lower().endswith((" limited", " ltd", " ltd."))
                    and identity(name) != identity(ipo.name)
                ):
                    source = filing.source.model_copy(update={"page": pos + 1, "observed_at": observed})
                    filing.peers.append(ComparablePeer(company=name, pe=pe, source=source))


def company_sections(doc, filing):
    """Point to actual section headings, using PDF page numbers rather than printed folios."""
    ids = set(re.findall(r"\b[UL]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}\b", doc[0].get_text().upper()))
    if len(ids) == 1:
        filing.company_id = ids.pop()
    headings = {
        "Business": r"our business",
        "Management": r"our management",
        "Use of funds": r"objects of the (?:offer|issue)",
        "Risk factors": r"(?:section ii\W+)?risk factors",
    }
    for i in range(10, min(len(doc), 350)):
        text = " ".join(doc[i].get_text().lower().split())[:100]
        for name, heading in headings.items():
            if re.match(r"^(?:\d+ )?" + heading + r"\b(?!\s*\.{2})", text):
                filing.sections.setdefault(name, i + 1)
        if len(filing.sections) == len(headings):
            break


def parse_filing(content, url, ipo):
    source = Reference(name="SEBI RHP", url=url, retrieved_at=utc_now(), page=1)
    try:
        with pymupdf.open(stream=content, filetype="pdf") as doc:
            if doc.needs_pass or not 0 < len(doc) <= 1200:
                raise ProviderError("The RHP is encrypted or outside the supported page limit.")
            cover = " ".join(doc[i].get_text() for i in range(min(len(doc), 3)))
            filing = Filing(source=source, board=cover_board(cover, ipo))
            if filing.board == "Mainboard":
                statements(doc, filing)
                listed_peers(doc, filing, ipo)
                company_sections(doc, filing)
            return filing
    except (RuntimeError, ValueError, IndexError, KeyError, TypeError, OverflowError):
        raise ProviderError("Could not verify the prospectus layout. Check the filing manually.") from None
