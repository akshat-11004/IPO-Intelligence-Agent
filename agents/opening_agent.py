import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, Field

from agents.data_agent import merge_records
from config.strategy import default_strategy
from data_sources.analysis_models import (
    FinancialYear,
    Reference,
    SubscriptionObservation,
)
from data_sources.analysis_provider import (
    catalog_subscription,
    published_detail,
    published_snapshot,
)
from data_sources.base_provider import ProviderError, PublicHTTP
from data_sources.filing_inputs import Anchor, ComparablePeer, anchors
from data_sources.models import INDIA, IPO, utc_now
from data_sources.opening_provider import (
    EXCLUDED,
    Annual,
    Disclosure,
    Index,
    annual,
    disclosure,
    index,
)
from services.demand import SubscriptionResult, analyse_subscription, issue_price
from services.fundamentals import (
    FinancialResult,
    analyse_financials,
    analyse_valuation,
    ratio,
)
from services.opening import (
    Position,
    Profile,
    Range,
    assess,
    estimate,
    identity,
)


@dataclass
class Evidence:
    years: list[FinancialYear] = field(default_factory=list)
    peers: list[ComparablePeer] = field(default_factory=list)
    allocations: list[Anchor] = field(default_factory=list)
    observations: list[SubscriptionObservation] = field(default_factory=list)


@dataclass
class Report:
    ipo: IPO
    price: Decimal | None
    assumption: str
    comparison: Range
    financial: FinancialResult
    rating: str
    notes: list[str]
    risks: list[str]
    demand: SubscriptionResult
    pe: float | None
    peer_pe: float | None
    anchor: dict
    documents: dict
    summary: Disclosure | None
    warnings: list[str]
    now: datetime

    def position(self, lots=1):
        if self.price and self.ipo.lot_size_shares:
            return Position(price=self.price, shares=self.ipo.lot_size_shares, lots=lots)


def stamp(source):
    return source.observed_at or source.snapshot_at or source.retrieved_at


def daily_stage(ipo, reading):
    if not reading.daily or not ipo.close_date:
        return "Timing unavailable"
    if reading.publication_status == "Final":
        return "Final"
    return "Closing day" if reading.daily[-1].day == ipo.close_date else "Early bidding"


def calculate(ipo, history, evidence, rules, now, extra=None, docs=None, warnings=None):
    config = default_strategy()
    warnings = list(warnings or [])
    if (
        extra
        and extra.terms.sources.get("name")
        and now - stamp(extra.terms.sources["name"]) > timedelta(hours=24)
    ):
        warnings.append("The filing summary snapshot is older than 24 hours.")
    basis = issue_price(ipo)
    price = ipo.issue_price_inr or ipo.price_band_max_inr
    financial = analyse_financials(evidence.years, now, config)
    last = financial.years[-1] if financial.years else None
    peers = [p for p in evidence.peers if identity(p.company) != identity(ipo.name)]
    valuation = analyse_valuation(financial, None, peers, basis, now, config)
    profit = last.amounts_cr["pat"] if last else None
    eps = last.year.eps_inr if last else None
    pe = (
        ratio(float(price), eps) if price and not financial.stale and (profit is None or profit > 0) else None
    )
    debt = [p.debt_equity for p in valuation.peers if p.debt_equity is not None]
    rating, notes, risks = assess(financial, pe, valuation.peer_pe, debt)
    if len(valuation.peers) < len(peers):
        warnings.append("Some peers were duplicated, undated or outside the 90-day window.")
    rows = [
        o
        for o in catalog_subscription(ipo) + evidence.observations
        if (not ipo.open_date or ipo.open_date <= o.day) and (not ipo.close_date or o.day <= ipo.close_date)
    ]
    demand = analyse_subscription(rows, now, config)
    qib = demand.categories["qib"]
    if qib.status in ("Stale", "Conflicting"):
        risks.append("Institutional demand is stale or conflicting.")
    comparison = Range(peers=[], basis="An issue price or upper price band is needed.")
    if price:
        cutoff = min(now, datetime.combine(ipo.close_date, time.max, INDIA)) if ipo.close_date else now
        profile = Profile(
            name=ipo.name,
            price=price,
            industry=ipo.industry,
            sector=ipo.sector,
            profitable=profit > 0 if profit is not None and not financial.stale else None,
            growth=last.revenue_growth if last and not financial.stale else None,
            pe=pe,
            qib=qib.value if qib.status in ("Available", "Provisional") else None,
            size=ipo.issue_size_cr,
            fresh_share=ipo.fresh_issue_cr / ipo.issue_size_cr
            if ipo.issue_size_cr
            and ipo.fresh_issue_cr is not None
            and ipo.fresh_issue_cr <= ipo.issue_size_cr
            else None,
        )
        comparison = estimate(profile, history, cutoff, rules)
    if comparison.prices and comparison.prices[0] < price:
        risks.append("The lower historical scenario is below the issue price.")
    if not comparison.prices:
        risks.append("Insufficient comparable IPO data.")
    if not financial.years:
        risks.append("Verified annual financial statements are missing.")
    anchor = anchors([a for a in evidence.allocations if a.source.known_at(now)])
    if extra and extra.anchor_shares and anchor and extra.anchor_shares != anchor["Total shares"]:
        warnings.append("Anchor share totals disagree. Check the allocation document.")
    return Report(
        ipo,
        price,
        basis.label if basis else "Price unavailable",
        comparison,
        financial,
        rating,
        notes,
        risks,
        demand,
        pe,
        valuation.peer_pe,
        anchor,
        docs or {},
        extra,
        warnings,
        now,
    )


def matching(a, b):
    return (
        a.open_date == b.open_date
        and a.close_date == b.close_date
        and (
            a.symbol
            and b.symbol
            and a.symbol.casefold() == b.symbol.casefold()
            or identity(a.name) == identity(b.name)
        )
    )


class PublicProfile(BaseModel):
    name: str
    listed: date
    published: AwareDatetime
    decision: AwareDatetime
    sector: str | None
    industry: str | None
    qib: float | None = Field(ge=0, allow_inf_nan=False)
    source: str


def record_profile(cache, issue, observations, now):
    if not issue.listing_date or not issue.close_date or not issue.open_date:
        return
    cutoff = datetime.combine(issue.close_date, time(14), INDIA)
    if (
        not issue.open_date <= now.astimezone(INDIA).date()
        or now > cutoff
        or issue.listing_date <= issue.close_date
    ):
        return
    demand = analyse_subscription(observations, now, default_strategy()).categories["qib"]
    qib = (
        demand.value
        if (
            demand.status in ("Available", "Provisional")
            and daily_stage(issue, demand) == "Closing day"
            and demand.source.observed_at
        )
        else None
    )

    def known(key):
        source = issue.sources.get(key)
        if source and Reference.from_source(source).known_at(now):
            return getattr(issue, key)

    profile = PublicProfile(
        name=issue.name,
        listed=issue.listing_date,
        published=now,
        decision=cutoff,
        sector=known("sector"),
        industry=known("industry"),
        qib=qib,
        source=str(demand.source.url if qib is not None else issue.sources["name"].url),
    )
    if not (profile.sector or profile.industry or qib is not None):
        return
    key = f"opening:profile:{identity(issue.name)}:{issue.listing_date}"
    old = cache.get(key)
    if old and old.payload:
        prior = PublicProfile.model_validate_json(old.payload)
        if prior.qib is not None and qib is None:
            return
        if prior.model_dump(exclude={"published"}) == profile.model_dump(exclude={"published"}):
            return
    cache.save(key, profile.model_dump_json(), now)


def attach_profiles(rows, saved):
    profiles = {}
    for (payload,) in saved:
        item = PublicProfile.model_validate_json(payload)
        if item.published <= item.decision and item.decision.astimezone(INDIA).date() < item.listed:
            profiles[identity(item.name), item.listed] = item
    for row in rows:
        profile = profiles.get((identity(row.name), row.listed))
        if profile:
            row.decision, row.published = profile.decision, profile.published
            row.sector, row.industry, row.qib = profile.sector, profile.industry, profile.qib
            row.source += " + " + profile.source


class Desk:
    """One public universe per rerun. Private rows are merged only after public calls."""

    def __init__(self, agent, rules, refresh=False, cross_check=False):
        self.agent, self.rules, self.refresh = agent, rules, refresh
        self.cross_check = cross_check
        self.http = PublicHTTP()
        self.today = utc_now().astimezone(INDIA).date()
        self.warnings, self.receipts, self.history, self.public = [], [], [], []
        self.market, self.details = {}, {}
        if not agent:
            return
        primary = self.fetch("The IPO List", lambda: agent.catalog(refresh))
        alternate = self.fetch(
            "ipos.markets", lambda: agent.load("opening:index", Index, lambda: index(self.http), refresh)
        )
        if alternate:
            self.market = alternate.records
        self.public = [x for x in (primary.records if primary else []) if self.active(x)]
        self.prefer_alt = bool(
            primary
            and alternate
            and any("Using saved data" in m and "The IPO List" in m for m in self.warnings)
        )
        for issue in self.market.values():
            if self.active(issue) and not any(matching(issue, x) for x in self.public):
                self.public.append(issue)
        self.public, _ = merge_records(self.public)
        self.public.sort(key=lambda x: x.open_date or self.today)
        if self.public:
            self.load_history()

    def active(self, ipo):
        return (
            ipo.board == "Mainboard"
            and not EXCLUDED.search(ipo.name)
            and ipo.status(self.today) in ("Upcoming", "Open")
        )

    def fetch(self, label, call, warnings=None):
        messages = self.warnings if warnings is None else warnings
        try:
            result = call()
            if result.message:
                messages.append(f"{label} - {result.message}" + (" Using saved data." if result.data else ""))
            if result.data and result.fetched_at and utc_now() - result.fetched_at > timedelta(hours=24):
                messages.append(
                    f"{label} - stale data, retrieved {result.fetched_at.astimezone(INDIA):%d %b %H:%M IST}."
                )
            if result.fetched_at:
                self.receipts.append((label, result.fetched_at))
            return result.data
        except (sqlite3.Error, OSError, ProviderError, ValueError, TypeError, AttributeError, KeyError):
            messages.append(f"{label} unavailable. Check the source or add verified figures.")
            return None

    def load_history(self):
        if not self.agent or getattr(self, "_loaded", False):
            return
        self._loaded = True
        first = self.today.year - (self.rules.months + 12 - self.today.month) // 12
        for year in range(first, self.today.year + 1):
            result = self.fetch(
                f"Kredfit {year}",
                lambda year=year: self.agent.load(
                    f"opening:annual:{year}", Annual, lambda: annual(self.http, year), self.refresh
                ),
            )
            if result:
                self.history.extend(result.rows)

        if self.history:
            try:
                attach_profiles(self.history, self.agent.cache.opening_profiles())
            except (sqlite3.Error, ValueError):
                self.warnings.append("Archived bidding profiles unavailable.")

    def enrich(self, public):
        notes, docs, observations, extra = [], {}, [], None
        issue = public
        possible = [(slug, x) for slug, x in self.market.items() if matching(public, x)]
        if len(possible) == 1:
            slug, alt = possible[0]
            extra = self.fetch(
                "Filing summary",
                lambda: self.agent.load(
                    f"opening:terms:{slug}",
                    Disclosure,
                    lambda: disclosure(self.http, slug, alt),
                    self.refresh,
                ),
                notes,
            )
            alternatives = [alt]
            if extra:
                alternatives.append(extra.terms)
                observations.extend(extra.demand)
                docs.update(extra.documents)
            if alt is not public:
                if self.prefer_alt:
                    alternatives.insert(0, public)
                else:
                    alternatives.append(public)
            issue = merge_records(alternatives)[0][-1]
        if public.slug:
            detail = self.fetch(
                "Offer documents", lambda: self.agent.detail(public.slug, self.refresh), notes
            )
            if detail and matching(public, detail.ipo):
                newer = stamp(detail.ipo.sources["name"]) >= stamp(issue.sources["name"])
                issue = merge_records([issue, detail.ipo] if newer else [detail.ipo, issue])[0][-1]
                observations.extend(published_detail(detail))
                docs.update(detail.documents)
        if self.cross_check and public.symbol and public.status(self.today) == "Open":
            snapshot = self.fetch(
                "Subscription",
                lambda: self.agent.subscription(public.symbol, "Mainboard", self.refresh),
                notes,
            )
            if snapshot:
                observations.extend(published_snapshot(public, snapshot))
        try:
            record_profile(self.agent.cache, issue, observations, utc_now())
        except (sqlite3.Error, ValueError, OSError):
            notes.append("Could not store the pre-close observation.")
        return issue, extra, docs, observations, notes

    def report(self, selected, evidence, additional=()):
        public = next((x for x in self.public if x is selected or matching(selected, x)), None)
        docs, obs, warnings, extra = {}, [], [], None
        if public:
            if id(public) not in self.details:
                self.details[id(public)] = self.enrich(public)
            enriched, extra, docs, obs, warnings = self.details[id(public)]
            if selected is public:
                selected = enriched
            else:
                selected = merge_records([enriched, selected])[0][-1]
        if selected.rhp_url:
            docs = {**docs, "rhp": selected.rhp_url}
        if selected.issue_price_inr or selected.price_band_max_inr:
            self.load_history()
        inputs = Evidence(evidence.years, evidence.peers, evidence.allocations, obs + evidence.observations)
        return calculate(
            selected, [*self.history, *additional], inputs, self.rules, utc_now(), extra, docs, warnings
        )
