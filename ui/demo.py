from datetime import date, timedelta

from data_sources.models import IPO, IPOFields, Source, utc_now


def demo_records(today: date) -> list[IPO]:
    now = utc_now()
    source = Source(name="Fictional demo", retrieved_at=now, observed_at=now)
    examples = [
        dict(name="Demo Harbour Cables", symbol="DEMOHC", board="Mainboard",
             open_date=today - timedelta(days=1), close_date=today + timedelta(days=1),
             price_band_min_inr=124, price_band_max_inr=130, lot_size_shares=110,
             gmp_inr=33, subscription_times="19.67", qib_times=27, nii_times=20, retail_times=12),
        dict(name="Demo Cedar Logistics", symbol="DEMOCL", board="Mainboard",
             open_date=today + timedelta(days=2), close_date=today + timedelta(days=5),
             price_band_min_inr=208, price_band_max_inr=220, lot_size_shares=65),
        dict(name="Demo Vertex Components", symbol="DEMOVC", board="Mainboard",
             open_date=today - timedelta(days=11), close_date=today - timedelta(days=8),
             listing_date=today - timedelta(days=4), issue_price_inr=180,
             lot_size_shares=80, subscription_times="7.3", listing_gain_percent="8.1"),
        dict(name="Demo Orchid Tools", symbol="DEMOOT", board="SME",
             open_date=today, close_date=today + timedelta(days=2),
             price_band_min_inr=85, price_band_max_inr=90, lot_size_shares=1600),
    ]
    return [IPO.attributed(IPOFields.model_validate(item), source) for item in examples]
