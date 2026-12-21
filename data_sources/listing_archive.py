import csv
import io


def published_rows(year, http):
    key = f"ipo-statistics-{year}"
    base = f"https://ipoagent.kredfit.com/data/{key}/"
    info = http.get_json(base + "datapackage.json")
    if "CC-BY-4.0" not in [item["name"] for item in info["licenses"]]:
        raise ValueError("Unexpected license")
    resource = info["resources"][0]
    fields = {item["name"]: item["description"] for item in resource["schema"]["fields"]}
    if "opening price" not in fields["listing_price_inr"].lower():
        raise ValueError("Unverified listing basis")
    body = http.get_json(base + key + ".csv", csv=True)
    rows = list(csv.DictReader(io.StringIO(body)))
    if not rows or len(rows) != resource["rowCount"] or set(rows[0]) != set(fields):
        raise ValueError("Annual schema or row count mismatch")
    return rows, info["homepage"]
