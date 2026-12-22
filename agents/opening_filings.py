"""Only pass public catalog records and public links into these functions."""

from datetime import date, timedelta

from data_sources import sebi
from data_sources.base_provider import ProviderError
from data_sources.rhp_statements import Filing, parse_filing
from services.opening import identity

# Reviewed RHP cover, page 1. One feed calls this NSE Emerge issue mainboard.
# Keep the exclusion even during a primary catalog outage.
SME_COVERS = {
    (
        "ecofuelsystemsindia",
        date(2026, 12, 21),
        date(2026, 12, 23),
    ): "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2026/1797586397375.pdf#page=1",
}


class ExcludedOffer(Exception):
    """A newly checked prospectus disqualifies this issue."""


def reviewed_sme(ipo):
    return SME_COVERS.get((identity(ipo.name), ipo.open_date, ipo.close_date))


def load_filing(agent, http, public, documents, refresh):
    key = sebi.filing_key(public)

    def fetch():
        links = [str(v) for v in [public.rhp_url, documents.get("rhp_detail"), documents.get("rhp")] if v]
        link = next((u for u in links if sebi.allowed(u, sebi.DETAIL) or sebi.allowed(u, sebi.PDF)), None)
        if not link:
            result = agent.load(
                "sebi:directory",
                sebi.Directory,
                lambda: sebi.directory(http),
                refresh,
                ttl=timedelta(hours=3),
            )
            if not result.data:
                raise ProviderError(result.message or "The recent SEBI RHP list is unavailable.")
            link = result.data.lookup(public.name)
            if not link:
                raise ProviderError(
                    "No unique match in SEBI's recent RHP list. Check the offer documents below."
                )
        url = sebi.resolve(http, link)
        return parse_filing(sebi.read(http, url), url, public)

    return agent.load(key, Filing, fetch, refresh, ttl=timedelta(days=7))
