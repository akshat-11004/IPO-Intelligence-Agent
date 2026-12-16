from collections import Counter, defaultdict
from hashlib import sha256
from datetime import timedelta
import json

from pydantic import ConfigDict, ValidationError

from agents.ipo_analysis import IPOAnalysisService
from config.strategy import default_strategy
from data_sources.analysis_models import AnalysisInputs, CapitalInputs, FinancialYear, GMPObservation, MarketClose, Peer, SubscriptionObservation
from data_sources.models import INDIA, IPO, IPOFields
from ml.config import SCHEMA_VERSION, cutoff
from ml.feature_engineering import FEATURES, features, observed
from ml.schemas import Dataset, DatasetRow, HistoricalInputs
from ml.target_builder import targets


class StrictIPOFields(IPOFields):
    model_config = ConfigDict(extra="forbid")


MODELS = {
    "gmp": GMPObservation, "subscription": SubscriptionObservation, "financial": FinancialYear,
    "capital": CapitalInputs, "peer": Peer, "market": MarketClose,
}
PRE_BID_BANNED = {
    "listing_gain_percent", "qib_times", "nii_times", "retail_times", "subscription_times", "gmp_inr",
}
OUTCOME_COLUMNS = {
    "listing_classifier": "target_listing", "thirty_day_classifier": "target_30_days",
    "listing_regressor": "listing_return_pct",
}


def demo_record(*names: str) -> bool:
    return any(name.casefold().startswith(("demo ", "fictional ", "synthetic ", "local|demo ")) for name in names)


def observation_identity(item):
    data = item.data
    return (
        item.ipo_id, item.kind, item.source.observed_at,
        json.dumps([data.get(key) for key in
                    ("period_end", "basis", "day", "company", "series", "index_name", "session", "name")],
                   sort_keys=True),
    )


def validated_observations(items, issue_ids, errors):
    groups = defaultdict(list)
    for item in items:
        if ((item.ipo_id not in issue_ids and item.ipo_id != "*") or
                (item.ipo_id == "*" and item.kind not in {"market", "recent_listing"})):
            errors.append(f"{item.ipo_id}: observation has no matching issue")
            continue
        if demo_record(item.ipo_id, item.source.name):
            errors.append(f"{item.ipo_id}: fictional observations excluded")
            continue
        groups[observation_identity(item)].append(item)
    for records in groups.values():
        if any(item.data != records[0].data for item in records[1:]):
            errors.append(f"{records[0].ipo_id}: conflicting {records[0].kind} observations excluded")
            continue
        yield min(records, key=lambda item: item.source.known)


def snapshot(issue, cutoff_at, items, errors):
    fields = {"name": issue.company, "board": issue.board}
    attribution, applied, recent_listings = {}, [], []
    categories = defaultdict(list)
    for item in sorted(items, key=lambda row: (row.source.observed_at, row.source.known)):
        if item.source.known > cutoff_at:
            continue
        ref = item.source.calculation_source()
        try:
            if item.kind in {"ipo", "recent_listing"}:
                data = StrictIPOFields.model_validate(item.data)
                if demo_record(data.name):
                    raise ValueError
                values = data.model_dump(exclude_none=True)
                if item.kind == "ipo":
                    if PRE_BID_BANNED & values.keys() or (data.board and data.board != issue.board):
                        raise ValueError
                    candidate = fields | values
                    IPOFields.model_validate(candidate)
                    fields = candidate
                    attribution.update(dict.fromkeys(values, ref))
                else:
                    if (data.listing_date is None or data.listing_gain_percent is None or
                            data.listing_date >= cutoff_at.astimezone(INDIA).date() or
                            data.listing_date > item.source.observed_at.astimezone(INDIA).date()):
                        raise ValueError
                    recent_listings.append(IPO.attributed(data, ref))
            else:
                if "source" in item.data:
                    raise ValueError
                values = MODELS[item.kind].model_validate(item.data | {"source": ref})
                if item.kind == "subscription" and values.status == "Final":
                    # The simulated decision happens during bidding, before final close.
                    raise ValueError
                categories[item.kind].append(values)
            applied.append(item.source)
        except (ValidationError, ValueError):
            errors.append(f"{issue.ipo_id}: invalid or post-deadline {item.kind} input")
    ipo = IPO(**fields, slug=issue.ipo_id, sources=attribution)
    sector_names = {row.index_name for row in categories["market"] if row.series == "Sector"}
    sector = next(iter(sector_names)) if len(sector_names) == 1 else None
    inputs = AnalysisInputs(
        gmp=categories["gmp"], subscription=categories["subscription"], financials=categories["financial"],
        capital=categories["capital"][-1] if categories["capital"] else None, peers=categories["peer"],
        market=categories["market"], sector_index=sector,
    )
    service = IPOAnalysisService([ipo], market_catalog=recent_listings)
    report = service.analyse_ipo(next(iter(service.issues)), default_strategy(), cutoff_at, evidence=inputs)
    return report, applied, recent_listings


def build(raw: HistoricalInputs, *, board="Mainboard") -> Dataset:
    errors = list(raw.imported_errors)
    issues_by_id = defaultdict(list)
    issue_key_counts = Counter()
    for item in raw.issues:
        issues_by_id[item.ipo_id].append(item)
    for records in issues_by_id.values():
        issue = records[0]
        issue_key_counts[(issue.isin or " ".join(issue.company.casefold().split()), issue.close_date)] += 1
    evidence, bars = defaultdict(list), defaultdict(list)
    for item in validated_observations(raw.observations, set(issues_by_id), errors):
        if item.source.retrieved_at > raw.timestamp:
            errors.append(f"{item.ipo_id}: observation retrieval follows dataset capture")
        else:
            evidence[item.ipo_id].append(item)
    for bar in raw.bars:
        if bar.ipo_id not in issues_by_id or demo_record(bar.ipo_id, bar.source.name):
            errors.append(f"{bar.ipo_id}: unmatched or fictional price bar excluded")
        elif bar.source.retrieved_at > raw.timestamp:
            errors.append(f"{bar.ipo_id}: bar retrieval follows dataset capture")
        else:
            bars[bar.ipo_id].append(bar)
    rows, coverage = [], Counter()
    late_observations = 0
    late_schedules = 0
    for key, matches in issues_by_id.items():
        issue = matches[0]
        if (any(record != issue for record in matches[1:]) or
                issue_key_counts[(issue.isin or " ".join(issue.company.casefold().split()), issue.close_date)] > 1):
            errors.append(f"{key}: conflicting or duplicate IPO identity excluded")
            continue
        if demo_record(key, issue.company, issue.source.name):
            errors.append(f"{key}: fictional issue excluded")
            continue
        if issue.source.retrieved_at > raw.timestamp:
            errors.append(f"{key}: issue retrieval follows dataset capture")
            continue
        if issue.board != board or issue.close_date < raw.attempted_start or cutoff(issue.close_date) > raw.timestamp:
            continue
        decision = cutoff(issue.close_date)
        items = evidence[key] + [item for item in evidence["*"]
                                 if decision - timedelta(days=120) <= item.source.known <= decision]
        late_observations += sum(item.source.known > decision for item in evidence[key])
        result, applied, recent_listings = snapshot(issue, decision, items, errors)
        schedule_known = result.ipo.close_date == issue.close_date and "close_date" in result.ipo.sources
        issue_features = features(result, recent_listings) if schedule_known else dict.fromkeys(FEATURES)
        late_schedules += not schedule_known
        label = targets(issue, bars[key], raw.timestamp)
        refs = [issue.source, *applied, *(bar.source for bar in bars[key] if bar.source.known <= raw.timestamp)]
        coverage.update({ref.name for ref in refs})
        rows.append(DatasetRow(
            ipo_id=key, company=issue.company, prediction_cutoff=decision, listing_date=issue.listing_date,
            features=issue_features, outcomes=label,
            evidence=list({ref.model_dump_json(): ref for ref in refs}.values()),
            market_regime=result.market.classification,
        ))
    rows.sort(key=lambda row: (row.prediction_cutoff, row.ipo_id))
    distributions, usable = {}, {}
    for target, field in OUTCOME_COLUMNS.items():
        values = [getattr(row.outcomes, field) for row in rows]
        distributions[target] = (dict(Counter(str(v) if v is not None else "missing" for v in values))
                                 if target.endswith("classifier") else
                                 {"labelled": sum(v is not None for v in values), "missing": sum(v is None for v in values)})
        usable[target] = sum(
            value is not None and bool(observed(row.features)) and bool(known and known <= raw.timestamp)
            for row, value in zip(rows, values)
            for known in [row.outcomes.thirty_day_train_at if target == "thirty_day_classifier"
                          else row.outcomes.listing_known_at]
        )
    quality = {
        "origin": raw.origin, "attempted_start": raw.attempted_start.isoformat(), "board": board,
        "total_ipo_records": len(raw.issues), "included_ipo_records": len(rows), "bars": len(raw.bars),
        "cutoff_date_from": rows[0].prediction_cutoff.date().isoformat() if rows else None,
        "cutoff_date_to": rows[-1].prediction_cutoff.date().isoformat() if rows else None,
        "usable_by_target": usable, "target_distribution": distributions,
        "missing_by_feature": {column: sum(row.features[column] is None for row in rows) for column in FEATURES},
        "sectors": dict(Counter(row.features["sector"] or "Unavailable" for row in rows)),
        "source_coverage_issues": dict(coverage), "excluded_late_observations": late_observations,
        "cutoff_schedules_unverified": late_schedules,
        "validation_messages": list(dict.fromkeys(errors)),
        "outcome_coverage_notes": dict(Counter(note for row in rows for note in row.outcomes.notes)),
        "reliability": "Archived-publication rows depend on verified immutable disclosures supplied with the import.",
    }
    digest = sha256(raw.model_dump_json(exclude={"timestamp"}).encode()).hexdigest()[:16]
    return Dataset(version=digest, schema_version=SCHEMA_VERSION, rows=rows, quality=quality, built_at=raw.timestamp)
