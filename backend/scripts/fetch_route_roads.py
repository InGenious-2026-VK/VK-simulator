"""Fetch the real road path of every route in the Östergötland milk dataset.

For each row of `transport_routes.csv` this asks an OSRM road router for the
driving route between the two ends and writes `route_roads.geojson`: one
LineString per stretch of road, tagged with the route it belongs to and the
road's class. The simulator draws routes along these lines and moves its
shipments along them; `generate_milk_dataset.py` uses their length as the
route's road distance.

    python backend/scripts/fetch_route_roads.py            # only missing routes
    python backend/scripts/fetch_route_roads.py --all      # fetch every route again

Road classes come from the Swedish road numbering in the route's `ref`:

| class      | roads                                         |
|------------|-----------------------------------------------|
| motorway   | European routes (E4, E22, …) and motorways    |
| national   | national roads 1–99 (riksväg, e.g. Rv 36)     |
| regional   | primary county roads 100–499                  |
| county     | other numbered county roads (500 and up)      |

Swedish county roads carry their county's letter in OSM (`E 1050` is county
road 1050 in Östergötland, letter E), so only `E` + a number below 100 is a
European route.
| local      | streets and unnumbered roads                  |

The router is the public OSRM demo server by default (map data © OpenStreetMap
contributors, ODbL). Set OSRM_URL to use your own.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "app" / "data" / "ostergotland_milk"
OUT = DATA / "route_roads.geojson"
OSRM = os.environ.get("OSRM_URL", "https://router.project-osrm.org").rstrip("/")
NODE_FILES = {
    "dairy_farms.csv": "farm_id",
    "dairy_facilities.csv": "facility_id",
    "external_supply.csv": "source_id",
    "retail_stores.csv": "store_id",
}
TOLERANCE = 0.00012  # degrees, about 8–13 m: keeps the file small, invisible on the map
CLASS_RANK = {"motorway": 4, "national": 3, "regional": 2, "county": 1, "local": 0}


def km(a, b) -> float:
    (lon1, lat1), (lon2, lat2) = a, b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def length(coords) -> float:
    return sum(km(a, b) for a, b in zip(coords, coords[1:]))


def road_class(step: dict) -> tuple[str, str]:
    """(class, label) of one OSRM step."""
    ref = (step.get("ref") or "").replace(" ", " ")
    classes = {c for i in step.get("intersections", []) for c in (i.get("classes") or [])}
    refs = [r.strip() for r in re.split(r"[;,]", ref) if r.strip()]
    best, label = "local", step.get("name") or ""
    for r in refs:
        m = re.fullmatch(r"([A-ZÅÄÖ]{0,2})\s*(\d+)", r)
        if not m:
            continue
        letters, n = m.group(1), int(m.group(2))
        if letters == "E" and n < 100:  # European route: E 4, E 22
            cls, lab = "motorway", f"E{n}"
        elif not letters and n < 100:  # national road (riksväg): 34, 50
            cls, lab = "national", f"Rv {n}"
        else:  # county road; Swedish refs carry the county letter (E = Östergötland): E 1050
            cls = "regional" if n < 500 else "county"
            lab = f"Väg {n}"
        if CLASS_RANK[cls] > CLASS_RANK[best]:
            best, label = cls, lab
    if "motorway" in classes and CLASS_RANK[best] < CLASS_RANK["motorway"]:
        best = "motorway"
    return best, label


def simplify(coords, tol=TOLERANCE):
    """Douglas–Peucker."""
    if len(coords) < 3:
        return coords
    (x1, y1), (x2, y2) = coords[0], coords[-1]
    dx, dy = x2 - x1, y2 - y1
    norm = math.hypot(dx, dy) or 1e-12
    idx, dmax = 0, 0.0
    for i in range(1, len(coords) - 1):
        x, y = coords[i]
        d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm
        if d > dmax:
            idx, dmax = i, d
    if dmax <= tol:
        return [coords[0], coords[-1]]
    return simplify(coords[: idx + 1], tol)[:-1] + simplify(coords[idx:], tol)


def rnd(c):
    return [round(c[0], 5), round(c[1], 5)]


def load_nodes() -> dict[str, list[float]]:
    nodes = {}
    for name, key in NODE_FILES.items():
        with open(DATA / name, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                nodes[r[key]] = [float(r["lon"]), float(r["lat"])]
    return nodes


def osrm(a, b) -> dict:
    url = (f"{OSRM}/route/v1/driving/{a[0]:.6f},{a[1]:.6f};{b[0]:.6f},{b[1]:.6f}"
           "?overview=false&steps=true&geometries=geojson&alternatives=false")
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "foodchainiq-dataset-builder"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
            if data.get("code") == "Ok":
                return data["routes"][0]
            raise RuntimeError(data.get("code"))
        except Exception as exc:  # noqa: BLE001 - network: retry with backoff
            if attempt == 4:
                raise
            print(f"  retry ({exc})", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def stretches(route_id: str, src, dst, route: dict) -> list[dict]:
    """Merge consecutive steps of the same road class into one feature each."""
    runs: list[dict] = []
    for leg in route["legs"]:
        for step in leg["steps"]:
            coords = step["geometry"]["coordinates"]
            if len(coords) < 2:
                continue
            cls, label = road_class(step)
            if runs and runs[-1]["cls"] == cls:
                runs[-1]["coords"] += coords[1:]
                if label and label not in runs[-1]["labels"]:
                    runs[-1]["labels"].append(label)
            else:
                start = runs[-1]["coords"][-1:] if runs else []
                runs.append({"cls": cls, "coords": start + coords, "labels": [label] if label else []})
    # Connect the node itself to the road (farms and stores sit a little off it).
    if runs:
        first, last = runs[0]["coords"], runs[-1]["coords"]
        if km(src, first[0]) > 0.01:
            first.insert(0, src)
        else:
            first[0] = src  # exactly on the site
        if km(dst, last[-1]) > 0.01:
            last.append(dst)
        else:
            last[-1] = dst
    else:
        runs = [{"cls": "local", "coords": [src, dst], "labels": []}]
    feats = []
    for i, r in enumerate(runs):
        coords = [rnd(c) for c in simplify(r["coords"])]
        feats.append({
            "type": "Feature",
            "properties": {
                "route_id": route_id,
                "seq": i,
                "road_class": r["cls"],
                "road": ", ".join(r["labels"][:3]),
                "length_km": round(length(r["coords"]), 2),
            },
            "geometry": {"type": "LineString", "coordinates": coords},
        })
    return feats


def main() -> None:
    refetch = "--all" in sys.argv
    nodes = load_nodes()
    with open(DATA / "transport_routes.csv", newline="", encoding="utf-8") as fh:
        routes = list(csv.DictReader(fh))
    have: dict[str, list[dict]] = {}
    if OUT.exists() and not refetch:
        for f in json.loads(OUT.read_text(encoding="utf-8"))["features"]:
            have.setdefault(f["properties"]["route_id"], []).append(f)
    wanted = {r["route_id"] for r in routes}
    have = {k: v for k, v in have.items() if k in wanted}
    todo = [r for r in routes if r["route_id"] not in have]
    print(f"{len(routes)} routes, {len(todo)} to fetch from {OSRM}")
    for i, r in enumerate(todo, 1):
        src, dst = nodes[r["source"]], nodes[r["target"]]
        have[r["route_id"]] = stretches(r["route_id"], src, dst, osrm(src, dst))
        km_total = sum(f["properties"]["length_km"] for f in have[r["route_id"]])
        print(f"  [{i}/{len(todo)}] {r['route_id']}: {km_total:.1f} km")
        time.sleep(1.0)  # be polite to the public server
        if i % 25 == 0:
            write(routes, have)
    write(routes, have)


def write(routes, have) -> None:
    feats = [f for r in routes for f in have.get(r["route_id"], [])]
    fc = {
        "type": "FeatureCollection",
        "attribution": "Road paths: OSRM routing on OpenStreetMap data, © OpenStreetMap contributors (ODbL)",
        "features": feats,
    }
    OUT.write_text(json.dumps(fc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(DATA.parents[2])}: {len(feats)} stretches, "
          f"{OUT.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    main()
