import html

import pandas as pd
import plotly.express as px


def dataset_table(dataset):
    rows = []
    for row in dataset.rows:
        rows.append({
            "ipo_id": row.ipo_id, "company": row.company, "prediction_cutoff": row.prediction_cutoff.isoformat(),
            "listing_date": row.listing_date, "market_regime": row.market_regime,
            **row.features, **row.outcomes.model_dump(exclude={"notes"}),
        })
    return pd.DataFrame(rows)


def charts(dataset):
    data = dataset_table(dataset)
    if not len(data):
        return []
    missing = pd.DataFrame([{"Feature": key, "Missing": count} for key, count in dataset.quality["missing_by_feature"].items()])
    figures = [px.bar(missing.sort_values("Missing", ascending=False), x="Feature", y="Missing")]
    labelled = data.dropna(subset=["listing_return_pct"]).copy()
    goals = data.dropna(subset=["target_30_days"]).copy()
    if not goals.empty:
        counts = goals.groupby("target_30_days").size().rename("IPOs").reset_index()
        figures.append(px.bar(counts, x="target_30_days", y="IPOs", title="Known 30-day target outcomes"))
    if labelled.empty:
        return figures
    labelled["Listing year"] = labelled["prediction_cutoff"].str[:4]
    figures.extend([
        px.histogram(labelled, x="listing_return_pct", title="Opening return distribution"),
        px.box(labelled, x="Listing year", y="listing_return_pct", title="Opening returns and outliers by decision year"),
    ])
    if labelled["sector"].notna().any():
        figures.append(px.box(labelled.dropna(subset=["sector"]), x="sector", y="listing_return_pct",
                              title="Recorded opening returns by sector"))
    for key in ("gmp_pct", "qib_log", "overall_log", "revenue_growth", "debt_equity", "net_margin"):
        if key in labelled and labelled[key].notna().sum() >= 3:
            figures.append(px.scatter(labelled, x=key, y="listing_return_pct", title=f"{key} versus opening return"))
    numeric = labelled.select_dtypes("number").dropna(axis=1, how="all")
    fields = [key for key in numeric if key not in {"target_listing", "target_30_days", "listing_return_pct"}
              and key in dataset.quality["missing_by_feature"] and numeric[key].notna().sum() >= 5][:24]
    if fields:
        figures.append(px.imshow(numeric[fields + ["listing_return_pct"]].corr(min_periods=5),
                                 zmin=-1, zmax=1, title="Exploratory correlations", color_continuous_scale="RdBu_r"))
    return figures


def write_eda(dataset, path):
    from json import dumps

    content = ["<!doctype html><meta charset='utf-8'><title>Historical IPO evidence</title>",
               "<h1>Historical IPO evidence</h1>",
               "<p>Observed associations describe the historical sample.</p>",
               "<pre>" + html.escape(dumps(dataset.quality, indent=2)) + "</pre>"]
    content.extend(fig.to_html(full_html=False, include_plotlyjs=(index == 0))
                   for index, fig in enumerate(charts(dataset)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(content), encoding="utf-8")
