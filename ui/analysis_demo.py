from datetime import date, datetime, timedelta

from data_sources.analysis_models import (
    AnalysisInputs, CapitalInputs, Disclosures, FinancialYear, GMPObservation, MarketClose, Peer, Reference,
    SubscriptionObservation,
)
from data_sources.models import INDIA, IPO, IPOFields, utc_now


def demo_inputs(ipo: IPO) -> AnalysisInputs:
    now = utc_now()
    today = now.astimezone(INDIA).date()
    if ipo.symbol == "DEMOOT":
        return AnalysisInputs()
    strong = ipo.symbol == "DEMOHC"
    high_risk = ipo.symbol == "DEMOVC"
    market = []
    sessions = [today - timedelta(days=n) for n in range(99, 0, -1)
                if (today - timedelta(days=n)).weekday() < 5]
    for index, day in enumerate(sessions):
        close = datetime.combine(day, datetime.min.time(), INDIA) + timedelta(hours=17)
        for series, value, name in (
            ("Nifty 50", 20_000 * 1.0026**index, None),
            ("Sector", 5_000 * (0.997 if high_risk else 1.002)**index, "Demo Industrial Index"),
            ("India VIX", 14 + index % 3, None),
        ):
            market.append(MarketClose(series=series, session=day, value=value, index_name=name,
                                      source=Reference(name="Fictional market series", observed_at=close,
                                                       retrieved_at=now)))
    fiscal_year = today.year - (today.month <= 3)
    financials = []
    for index, year in enumerate(range(fiscal_year - 2, fiscal_year + 1)):
        period_end = date(year, 3, 31)
        source = Reference(
            name="Fictional statements", retrieved_at=now, page=20 + index,
            observed_at=min(now, datetime(year, 5, 15, 10, tzinfo=INDIA)),
        )
        revenue = (610 - 50 * index) if high_risk else 550 * (1.22 if strong else 1.10)**index
        profit = (12, 26, -18)[index] if high_risk else revenue * (.135 if strong else .075)
        financials.append(FinancialYear(
            period_end=period_end, basis="Consolidated", unit="INR crore", revenue=revenue, pat=profit,
            ebitda=revenue * .20, ebit=revenue * .16, operating_cash_flow=profit + 8,
            debt=500 if high_risk else 70, equity=200, assets=450,
            liabilities=250, current_liabilities=95, cash=20, eps_inr=profit / 10, source=source, verified=True,
        ))
    current = Reference(name="Fictional verified input", observed_at=now, retrieved_at=now)
    first, last = ((15, 33) if strong else (6, 13))
    gmp = [GMPObservation(
        value_inr=first + (last - first) * index / 4,
        source=Reference(name="Fictional GMP", observed_at=now - timedelta(days=4 - index), retrieved_at=now),
    ) for index in range(5)]
    if high_risk:
        gmp = [GMPObservation(value_inr=-3, source=Reference(
            name="Fictional GMP", observed_at=now - timedelta(days=5), retrieved_at=now,
        ))]
    demand = []
    if strong or high_risk:
        end = (ipo.close_date if high_risk else min(today, ipo.close_date))
        days = [ipo.open_date + timedelta(days=i) for i in range((end - ipo.open_date).days + 1)]
        for index, day in enumerate(days):
            if high_risk and index not in (0, len(days) - 1):
                continue
            published = min(now, datetime.combine(day, datetime.min.time(), INDIA) + timedelta(hours=18))
            qib, nii, retail = ((0.1, .6, .8) if high_risk else (19 + 8 * index, 12 + 8 * index, 8 + 4 * index))
            demand.append(SubscriptionObservation(
                day=day, status="Final" if high_risk and index == len(days) - 1 else "Ongoing",
                qib=qib, nii=nii, retail=retail, overall=(qib + nii + retail) / 3,
                source=Reference(name="Fictional demand", observed_at=published, retrieved_at=now),
            ))
    price = float(ipo.issue_price_inr or ipo.price_band_max_inr)
    return AnalysisInputs(
        gmp=gmp, subscription=demand, financials=financials, market=market, sector_index="Demo Industrial Index",
        capital=CapitalInputs(basis="Consolidated", post_issue_diluted_shares_cr=10,
                              post_issue_equity_cr=price * 10 / (5 if high_risk else 2),
                              post_issue_diluted_eps_inr=price / (14 if strong else 24) if not high_risk else -1.8,
                              source=current),
        peers=[Peer(company=name, pe=pe, pb=pb, source=current) for name, pe, pb in
               (("Fictional Peer A", 22, 2), ("Fictional Peer B", 24, 2.4), ("Fictional Peer C", 26, 2.1))],
        disclosures=Disclosures(
            proceeds_clear=not high_risk, top_customer_pct=47 if high_risk else 14,
            material_litigation=high_risk, note="Fictional disclosure for demonstration.", source=current,
        ),
    )


def demo_listing_sample() -> list[IPO]:
    now = utc_now()
    today = now.astimezone(INDIA).date()
    ref = Reference(name="Fictional recent listing sample", retrieved_at=now)
    return [
        IPO.attributed(IPOFields(name=f"Demo Historical Issue {index + 1}", board="Mainboard",
                                 listing_date=today - timedelta(days=5 + 3 * index),
                                 listing_gain_percent=gain), ref)
        for index, gain in enumerate((13, -4, 6, 18, 3, 12, -2))
    ]
