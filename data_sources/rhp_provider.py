import re

from pydantic import BaseModel, Field


SECTION_TERMS = {
    "Financial statements": r"restated (?:consolidated |standalone )?(?:financial|statement)|revenue from operations|balance sheet|statement of cash flows",
    "Objects of the issue": r"objects of (?:the|this) (?:offer|issue)|utili[sz]ation of (?:the )?net proceeds",
    "Risk factors": r"risk factors|risks related to our business",
    "Industry information": r"industry overview|industry specific",
    "Listed peer comparisons": r"listed peers|peer group|comparison with listed",
    "Promoter information": r"our promoters|promoter group",
    "Customer concentration": r"customer concentration|top (?:five|ten|10|5) customers|largest customer",
    "Legal and regulatory disclosures": r"outstanding litigation|material litigations?|regulatory actions?",
}
FINANCIAL_LABELS = {
    "revenue": r"revenue from operations|total revenue",
    "pat": r"profit(?: or loss)? after tax|(?:net )?profit for the (?:year|period)(?: after tax)?|profit / \(loss\) for the year",
    "ebitda": r"ebitda",
    "ebit": r"ebit|operating profit",
    "operating_cash_flow": r"net cash (?:generated from|from|used in) operating activities|operating cash flow",
    "debt": r"total debt|total borrowings",
    "equity": r"total equity",
    "assets": r"total assets",
    "liabilities": r"total liabilities",
    "current_liabilities": r"total current liabilities",
    "cash": r"cash and cash equivalents",
    "eps_inr": r"(?:diluted )?earnings per share|diluted eps",
}


class DocumentExtract(BaseModel):
    filename: str
    page_count: int
    scanned_pages: int
    excerpts: dict[str, list[tuple[int, str]]]
    tables: dict[int, list[list[list[str | None]]]]
    messages: list[str] = Field(default_factory=list)


def extract_pdf(data: bytes, filename: str, *, anchor=False) -> DocumentExtract:
    import pymupdf

    if len(data) > 35 * 1024 * 1024:
        raise ValueError("Upload a PDF no larger than 35 MB.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except (RuntimeError, ValueError):
        raise ValueError("The document could not be opened as a PDF.") from None
    with doc:
        if doc.needs_pass:
            raise ValueError("The document requires a password.")
        return extract_document(doc, filename, anchor=anchor)


def extract_document(doc, filename: str, *, anchor=False) -> DocumentExtract:
    limit = min(len(doc), 1_000)
    result = DocumentExtract(filename=filename, page_count=len(doc), scanned_pages=limit,
                             excerpts={section: [] for section in SECTION_TERMS}, tables={})
    matches = {section: re.compile(pattern, re.IGNORECASE) for section, pattern in SECTION_TERMS.items()}
    pages_with_text = table_pages = failed_pages = 0
    for page_index in range(limit):
        page = doc[page_index]
        page_number = page_index + 1
        try:
            content = page.get_text(sort=True)
        except (RuntimeError, ValueError):
            failed_pages += 1
            continue
        if content.strip():
            pages_with_text += 1
        normalized = " ".join(content.split())
        for section, pattern in matches.items():
            match = pattern.search(normalized)
            if match and len(result.excerpts[section]) < 5:
                excerpt = normalized[max(0, match.start() - 70):match.end() + 250]
                result.excerpts[section].append((page_number, excerpt))
        if (table_pages < 35 and (anchor or matches["Financial statements"].search(normalized))
                and re.search(r"\d[\d,.]{2,}", normalized)):
            table_pages += 1
            try:
                tables = [table.extract()[:65] for table in page.find_tables().tables[:5]]
            except (RuntimeError, ValueError, IndexError):
                failed_pages += 1
                continue
            if tables:
                result.tables[page_number] = tables
    if not pages_with_text:
        result.messages.append("Readable text was unavailable. Use a text-based PDF or enter verified figures manually.")
    if not result.tables:
        result.messages.append("Structured financial tables were unavailable. Use the excerpts and enter verified figures manually.")
    if failed_pages:
        result.messages.append(f"Extraction failed in {failed_pages} page operations.")
    if limit < len(doc):
        result.messages.append(f"Extraction scanned the first {limit:,} of {len(doc):,} pages.")
    return result


def proposed_values(table: list[list[str | None]], column: int) -> dict[str, float]:
    result = {}
    for row in table:
        if len(row) <= column or not row[0] or not row[column]:
            continue
        label = " ".join(row[0].split())
        value = row[column].strip().replace(",", "")
        if not re.fullmatch(r"(?:[+-]?\d+(?:\.\d+)?|\(\d+(?:\.\d+)?\))", value):
            continue
        parsed = float("-" + value[1:-1] if value.startswith("(") else value)
        for field, pattern in FINANCIAL_LABELS.items():
            if re.fullmatch(pattern, label, re.IGNORECASE):
                result.setdefault(field, parsed)
    return result
