"""Pre-decision issuer evidence shared by the loss study and current reports."""

from math import log1p

from data_sources.models import INDIA

ISSUER = (
    "qib_log",
    "nii_log",
    "retail_log",
    "overall_log",
    "revenue_growth",
    "profit_growth",
    "net_margin",
    "debt_equity",
    "pe",
    "peer_pe",
    "fresh_pct",
    "ofs_pct",
    "anchor_pct",
    "news_balance",
)


def calendar(opened, closed):
    if not opened or not closed or opened >= closed:
        return {}
    return {"bid_days": (closed - opened).days + 1, "close_weekday": closed.weekday()}


def demand_features(rows, at):
    """Only observed bids, never final summaries or end-of-day reconstructions."""
    items = [
        x
        for x in rows
        if x.status == "Ongoing"
        and x.source.observed_at
        and x.source.observed_at <= at
        and x.day == x.source.observed_at.astimezone(INDIA).date()
        and (at.date() - x.day).days <= 5
    ]
    result = {}
    for key in ("qib", "nii", "retail", "overall"):
        points = [x for x in items if getattr(x, key) is not None]
        if points:
            stamp = max(x.source.observed_at for x in points)
            values = {getattr(x, key) for x in points if x.source.observed_at == stamp}
            if len(values) == 1:
                result[key + "_log"] = log1p(values.pop())
    return result


def report_features(report):
    ipo = report.ipo
    values = calendar(ipo.open_date, ipo.close_date)
    values.update(
        demand_features(
            [x for x in report.demand.history if x.source.known_at(report.now)], report.now.astimezone(INDIA)
        )
    )
    if report.financial.years and not report.financial.stale:
        y = report.financial.years[-1]
        values.update(
            revenue_growth=y.revenue_growth,
            profit_growth=y.pat_growth,
            net_margin=y.net_margin,
            debt_equity=y.debt_equity,
            pe=report.pe,
            peer_pe=report.peer_pe,
        )
    if ipo.issue_size_cr:
        for name, amount in (
            ("fresh_pct", ipo.fresh_issue_cr),
            ("ofs_pct", ipo.ofs_cr),
            ("anchor_pct", report.summary.anchor_cr if report.summary else None),
        ):
            if amount is not None and 0 <= float(amount) <= float(ipo.issue_size_cr):
                values[name] = 100 * float(amount) / float(ipo.issue_size_cr)
    if report.context and report.context.news_tone != "Unavailable":
        votes = [x.tone for x in report.context.headlines if x.tone]
        values["news_balance"] = sum(votes) / len(votes)
    return {k: v for k, v in values.items() if v is not None}
