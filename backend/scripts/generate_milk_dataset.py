"""Generate the synthetic "Östergötland milk supply chain" dataset package.

    python backend/scripts/generate_milk_dataset.py

Writes the CSV files and metadata.json to backend/app/data/ostergotland_milk/
(README.md there is written by hand). Real road paths come from
`fetch_route_roads.py`, which writes route_roads.geojson; when that file
exists, its lengths are the routes' road distances and it is part of the
package. Run the fetch script after this one when routes change. The output is deterministic (fixed
random seed), so re-running only changes files when this script changes.

WHAT IS REAL AND WHAT IS NOT
- Municipality populations, national dairy statistics (cows, farms, milk
  delivered to dairies) and per-capita consumption are rounded values based on
  published statistics (Statistics Sweden, SCB; Swedish Board of Agriculture,
  Jordbruksverket). They are approximate: check them against the latest
  official tables before relying on them. Edit STATS below to update.
- Östergötland's dairy figures are DERIVED from the national ones with an
  assumed regional share (COUNTY_SHARE_*).
- Every facility (farms, the dairy, terminals, shops, substations), its
  location, size and every route is SYNTHETIC. The Arla Linköping dairy is
  named to make the scenario recognisable; its capacities are invented and do
  not describe the real plant.
"""

from __future__ import annotations

import csv
import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "backend" / "app" / "data" / "ostergotland_milk"
BOUNDARY = ROOT / "frontend" / "src" / "data" / "ostergotland-boundary.json"
SEED = 2026
BASE_YEAR = 2024

# ---------------------------------------------------------------- statistics (approximate)

# Population per municipality, end of 2023, rounded (SCB). Seat coordinates (lat, lon).
MUNICIPALITIES = [
    # code, name, population, seat, lat, lon
    ("0509", "Ödeshög", 5300, "Ödeshög", 58.2290, 14.6540),
    ("0512", "Ydre", 3700, "Österbymo", 57.8230, 15.2770),
    ("0513", "Kinda", 10000, "Kisa", 57.9870, 15.6330),
    ("0560", "Boxholm", 5500, "Boxholm", 58.1960, 15.0540),
    ("0561", "Åtvidaberg", 11600, "Åtvidaberg", 58.2010, 16.0000),
    ("0562", "Finspång", 22200, "Finspång", 58.7058, 15.7674),
    ("0563", "Valdemarsvik", 7700, "Valdemarsvik", 58.2020, 16.6020),
    ("0580", "Linköping", 167400, "Linköping", 58.4108, 15.6214),
    ("0581", "Norrköping", 145000, "Norrköping", 58.5877, 16.1924),
    ("0582", "Söderköping", 14800, "Söderköping", 58.4800, 16.3240),
    ("0583", "Motala", 44000, "Motala", 58.5371, 15.0365),
    ("0584", "Vadstena", 7500, "Vadstena", 58.4480, 14.8900),
    ("0586", "Mjölby", 28800, "Mjölby", 58.3260, 15.1310),
]

# Sweden: dairy cows (June), dairy farms, milk delivered to dairies (tonnes).
# Rounded values based on Jordbruksverket statistics.
NATIONAL = {
    2015: (340400, 4390, 2933000),
    2016: (333600, 4080, 2862000),
    2017: (322400, 3850, 2818000),
    2018: (318700, 3610, 2760000),
    2019: (305900, 3370, 2705000),
    2020: (302600, 3190, 2797000),
    2021: (301900, 3010, 2793000),
    2022: (300300, 2880, 2775000),
    2023: (295000, 2700, 2722000),
    2024: (292000, 2550, 2750000),
}
COUNTY_SHARE_COWS = 0.074  # assumed share of Swedish dairy cows in Östergötland
COUNTY_SHARE_FARMS = 0.069  # assumed share of Swedish dairy farms
COUNTY_YIELD_FACTOR = 1.02  # assumed: county yield per cow vs national average

# Per-capita consumption in Sweden, kg/person/year (rounded, Jordbruksverket).
CONSUMPTION = {
    # year: (drinking milk, fermented milk & yoghurt, cream)
    2019: (72.5, 26.0, 10.6),
    2020: (72.0, 26.5, 10.9),
    2021: (69.4, 25.8, 10.6),
    2022: (66.8, 25.1, 10.3),
    2023: (64.9, 24.6, 10.1),
    2024: (63.6, 24.3, 10.0),
}
POP_GROWTH = 0.006  # assumed yearly county population growth, to back-cast populations

# Monthly patterns (index, 1.0 = average month). Typical Swedish shape:
# spring flush in production; consumption dips in July holidays.
PRODUCTION_MONTHLY = [0.98, 0.93, 1.03, 1.05, 1.09, 1.04, 1.00, 0.98, 0.95, 0.96, 0.96, 1.03]
CONSUMPTION_MONTHLY = [1.02, 0.99, 1.02, 1.00, 1.00, 0.97, 0.90, 0.96, 1.02, 1.03, 1.02, 1.07]

# ---------------------------------------------------------------- synthetic network design

# Dairy farms per municipality (sum ≈ derived county farm count for BASE_YEAR).
FARMS_PER_MUNI = {"Linköping": 30, "Mjölby": 22, "Motala": 18, "Kinda": 18, "Ödeshög": 16,
                  "Ydre": 14, "Norrköping": 12, "Boxholm": 10, "Åtvidaberg": 10, "Vadstena": 9,
                  "Söderköping": 9, "Finspång": 4, "Valdemarsvik": 4}
FARM_RADIUS_KM = {"Linköping": 20, "Norrköping": 20, "Motala": 16, "Mjölby": 15, "Kinda": 15,
                  "Ydre": 12, "Åtvidaberg": 14, "Söderköping": 12, "Finspång": 14, "Valdemarsvik": 12,
                  "Ödeshög": 12, "Boxholm": 10, "Vadstena": 9}

# Stores per municipality: (hypermarkets, supermarkets, convenience stores)
STORES = {"Linköping": (3, 9, 12), "Norrköping": (3, 8, 10), "Motala": (1, 3, 3), "Mjölby": (1, 2, 2),
          "Finspång": (0, 2, 2), "Söderköping": (0, 2, 1), "Åtvidaberg": (0, 2, 1), "Kinda": (0, 1, 1),
          "Valdemarsvik": (0, 1, 1), "Vadstena": (0, 1, 1), "Boxholm": (0, 1, 1), "Ödeshög": (0, 1, 1),
          "Ydre": (0, 1, 1)}
STORE_WEIGHT = {"hypermarket": 3.0, "supermarket": 1.5, "convenience": 0.5}
STORE_STOCK_DAYS = {"hypermarket": 2.2, "supermarket": 2.0, "convenience": 1.6}  # shelf + backroom + home fridges
STORE_DELIVERIES = {"hypermarket": 7, "supermarket": 6, "convenience": 3}
TOWN_RADIUS_KM = {"Linköping": 5, "Norrköping": 5, "Motala": 3}

# Which terminal serves which municipality, and the road used.
TERMINAL_FOR = {
    "Linköping": ("t-lkp", "City distribution"), "Kinda": ("t-lkp", "Rv 34"),
    "Ydre": ("t-lkp", "Rv 34 / Rv 32"), "Åtvidaberg": ("t-lkp", "Rv 35"),
    "Norrköping": ("t-nkp", "City distribution"), "Söderköping": ("t-nkp", "E22"),
    "Valdemarsvik": ("t-nkp", "E22"), "Finspång": ("t-nkp", "Rv 51"),
    "Motala": ("t-mot", "City distribution"), "Vadstena": ("t-mot", "Rv 50"),
    "Mjölby": ("t-mjo", "Local"), "Boxholm": ("t-mjo", "Rv 32"), "Ödeshög": ("t-mjo", "E4"),
}

FACILITIES = [
    # id, name, type, municipality, lat, lon, capacity_tpd, stock_tonnes, energy
    ("arla-lkp-dairy", "Arla Linköping dairy (synthetic capacities)", "dairy", "Linköping",
     58.4310, 15.6560, 160, 120, "e-linkoping"),
    ("t-lkp", "Linköping city terminal", "distribution terminal", "Linköping",
     58.4205, 15.6640, 85, 25, "e-linkoping"),
    ("t-nkp", "Norrköping cross-dock", "distribution terminal", "Norrköping",
     58.6085, 16.1500, 65, 20, "e-norrkoping"),
    ("t-mot", "Motala cross-dock", "distribution terminal", "Motala",
     58.5460, 15.0700, 30, 10, "e-motala"),
    ("t-mjo", "Mjölby hub", "distribution terminal", "Mjölby",
     58.3330, 15.1550, 25, 8, "e-mjolby"),
]

EXTERNAL = [
    # Packaged milk that can be brought in from dairies outside the county.
    ("ext-arla-jkp", "Arla Jönköping dairy (outside the county)", "import", 57.7826, 14.1618, 40),
    ("ext-arla-sthlm", "Arla Stockholm dairy (outside the county)", "import", 59.4500, 17.8000, 40),
]

TRUNK_ROUTES = [
    # id, source, target, road, capacity_tpd, kind
    ("r-dairy-tlkp", "arla-lkp-dairy", "t-lkp", "Tornby local road", 90, "primary"),
    ("r-dairy-tnkp-e4", "arla-lkp-dairy", "t-nkp", "E4 Linköping–Norrköping", 60, "primary"),
    ("r-dairy-tmot-rv36", "arla-lkp-dairy", "t-mot", "Rv 34 / väg 1050 Linköping–Motala", 35, "primary"),
    ("r-dairy-tmjo-e4", "arla-lkp-dairy", "t-mjo", "E4 Linköping–Mjölby", 30, "primary"),
    ("r-tnkp-tlkp-e4", "t-nkp", "t-lkp", "E4 Norrköping–Linköping", 30, "backup"),
    ("r-tlkp-tnkp-e4", "t-lkp", "t-nkp", "E4 Linköping–Norrköping", 30, "backup"),
    ("r-tlkp-tmjo-e4", "t-lkp", "t-mjo", "E4 Linköping–Mjölby", 15, "backup"),
    ("r-tmjo-tmot-rv50", "t-mjo", "t-mot", "Rv 50 Mjölby–Motala", 15, "backup"),
    ("r-tmot-tmjo-rv50", "t-mot", "t-mjo", "Rv 50 Motala–Mjölby", 15, "backup"),
    ("r-jkp-tmjo-e4", "ext-arla-jkp", "t-mjo", "E4 Jönköping–Mjölby", 40, "import"),
    ("r-sthlm-tnkp-e4", "ext-arla-sthlm", "t-nkp", "E4 Stockholm–Norrköping", 40, "import"),
]

ROAD_FACTOR = 1.25  # road distance ≈ straight line × 1.25 (when no road path was fetched)
ROADS_FILE = "route_roads.geojson"


def road_lengths() -> dict[str, float]:
    """Route id -> road distance (km) from route_roads.geojson, if fetched."""
    path = OUT / ROADS_FILE
    if not path.exists():
        return {}
    out: dict[str, float] = {}
    for f in json.loads(path.read_text(encoding="utf-8"))["features"]:
        rid = f["properties"]["route_id"]
        out[rid] = out.get(rid, 0.0) + f["properties"]["length_km"]
    return out


# ---------------------------------------------------------------- helpers

def km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def inside(lon, lat, ring) -> bool:
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def scatter(rng, lat, lon, radius_km, ring=None, min_km=0.0):
    for _ in range(500):
        r = radius_km * math.sqrt(rng.random())
        a = rng.random() * 2 * math.pi
        dlat = r * math.cos(a) / 111.0
        dlon = r * math.sin(a) / (111.0 * math.cos(math.radians(lat)))
        plat, plon = lat + dlat, lon + dlon
        if ring and not inside(plon, plat, ring):
            continue
        if km(lat, lon, plat, plon) < min_km:
            continue
        return round(plat, 5), round(plon, 5)
    return round(lat, 5), round(lon, 5)


def write_csv(name: str, rows: list[dict]) -> None:
    with open(OUT / name, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


# ---------------------------------------------------------------- build

def county_stats(year: int) -> dict:
    cows, farms, delivered = NATIONAL[year]
    c_cows = round(cows * COUNTY_SHARE_COWS, -2)
    yield_kg = delivered * 1000 / cows * COUNTY_YIELD_FACTOR  # tonnes -> kg per cow
    return {"dairy_cows": int(c_cows), "dairy_farms": int(round(farms * COUNTY_SHARE_FARMS)),
            "milk_per_cow_kg": round(yield_kg), "milk_delivered_tonnes": int(round(c_cows * yield_kg / 1000, -2))}


def main() -> None:
    rng = random.Random(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    ring = json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"][0]
    ring = [tuple(p) for p in ring]
    muni = {m[1]: m for m in MUNICIPALITIES}
    base = county_stats(BASE_YEAR)
    drink, ferm, _cream = CONSUMPTION[BASE_YEAR]
    fresh_kg_day = (drink + ferm) / 365  # fresh dairy reaching households via stores

    # --- energy
    energy = []
    for code, name, pop, seat, lat, lon in MUNICIPALITIES:
        eid = "e-" + seat.lower().replace("ö", "o").replace("å", "a").replace("ä", "a").replace(" ", "-")
        if name == "Ydre":
            eid = "e-ydre"
        if name == "Kinda":
            eid = "e-kinda"
        energy.append({"substation_id": eid, "name": f"{name} substation (synthetic)", "municipality": name,
                       "lat": round(lat + 0.012, 5), "lon": round(lon - 0.018, 5)})
    energy_for = {e["municipality"]: e["substation_id"] for e in energy}

    # --- farms
    total_cows = base["dairy_cows"]
    n_farms = sum(FARMS_PER_MUNI.values())
    raw = [rng.lognormvariate(0, 0.55) for _ in range(n_farms)]
    scale = total_cows / sum(raw)
    herd = [max(20, round(r * scale)) for r in raw]
    farms, i = [], 0
    for m, count in FARMS_PER_MUNI.items():
        _, name, _, _, lat, lon = muni[m]
        for _ in range(count):
            flat, flon = scatter(rng, lat, lon, FARM_RADIUS_KM[m], ring, min_km=2.5)
            cows = herd[i]
            yield_kg = base["milk_per_cow_kg"] * rng.uniform(0.9, 1.1)
            farms.append({
                "farm_id": f"f-{i + 1:03d}", "name": f"Dairy farm {i + 1:03d} ({name})", "municipality": name,
                "lat": flat, "lon": flon, "dairy_cows": cows, "milk_per_cow_kg_year": round(yield_kg),
                "milk_tpd": round(cows * yield_kg / 365 / 1000, 3), "depends_on": energy_for[name],
                "collection_interval_days": 2,
            })
            i += 1

    # --- facilities + external supply
    facilities = [{"facility_id": fid, "name": nm, "type": typ, "municipality": mu, "lat": la, "lon": lo,
                   "capacity_tpd": cap, "stock_tonnes": st, "depends_on": en}
                  for fid, nm, typ, mu, la, lo, cap, st, en in FACILITIES]
    external = [{"source_id": sid, "name": nm, "type": typ, "lat": la, "lon": lo, "supply_tpd": sup}
                for sid, nm, typ, la, lo, sup in EXTERNAL]

    # --- stores (demand)
    stores = []
    for code, name, pop, seat, lat, lon in MUNICIPALITIES:
        kinds = (["hypermarket"] * STORES[name][0] + ["supermarket"] * STORES[name][1]
                 + ["convenience"] * STORES[name][2])
        weights = [STORE_WEIGHT[k] * rng.uniform(0.85, 1.15) for k in kinds]
        demand_total = pop * fresh_kg_day / 1000
        for j, (kind, w) in enumerate(zip(kinds, weights)):
            share = w / sum(weights)
            slat, slon = scatter(rng, lat, lon, TOWN_RADIUS_KM.get(name, 1.5), ring)
            stores.append({
                "store_id": f"s-{code}-{j + 1:02d}", "name": f"{name} {kind} {j + 1}", "type": kind,
                "municipality": name, "municipality_code": code, "lat": slat, "lon": slon,
                "population_served": round(pop * share),
                "fresh_dairy_tpd": round(demand_total * share, 3),
                "local_stock_days": round(STORE_STOCK_DAYS[kind] * rng.uniform(0.9, 1.1), 2),
            })

    # --- routes
    pos = {f["farm_id"]: (f["lat"], f["lon"]) for f in farms}
    pos.update({f["facility_id"]: (f["lat"], f["lon"]) for f in facilities})
    pos.update({e["source_id"]: (e["lat"], e["lon"]) for e in external})
    pos.update({s["store_id"]: (s["lat"], s["lon"]) for s in stores})

    road_km = road_lengths()

    def dist(a, b, rid=None):
        if rid in road_km:
            return round(max(0.5, road_km[rid]), 1)
        return round(max(1.0, km(*pos[a], *pos[b]) * ROAD_FACTOR), 1)

    routes, schedule = [], []
    for f in farms:
        rid = f"c-{f['farm_id']}"
        routes.append({"route_id": rid, "source": f["farm_id"], "target": "arla-lkp-dairy", "mode": "road",
                       "road": "Milk collection", "route_type": "collection",
                       "capacity_tpd": round(f["milk_tpd"] * 1.5, 3),
                       "distance_km": dist(f["farm_id"], "arla-lkp-dairy", rid)})
        schedule.append({"route_id": rid, "vehicle": "Milk tanker (30 t)", "trips_per_week": 3.5,
                         "days": "every other day", "departure_time": "05:00",
                         "avg_load_t": round(f["milk_tpd"] * 2, 2)})
    for rid, s, t, road, cap, kind in TRUNK_ROUTES:
        routes.append({"route_id": rid, "source": s, "target": t, "mode": "road", "road": road,
                       "route_type": kind, "capacity_tpd": cap, "distance_km": dist(s, t, rid)})
        schedule.append({"route_id": rid, "vehicle": "Refrigerated truck (18 t)",
                         "trips_per_week": 14 if kind == "primary" else 2,
                         "days": "daily, two departures" if kind == "primary" else "on demand",
                         "departure_time": "02:00" if kind == "primary" else "—",
                         "avg_load_t": round(cap * 7 / (14 if kind == "primary" else 2) * 0.6, 1)})
    for st in stores:
        term, road = TERMINAL_FOR[st["municipality"]]
        rid = f"d-{st['store_id']}"
        routes.append({"route_id": rid, "source": term, "target": st["store_id"], "mode": "road", "road": road,
                       "route_type": "store delivery", "capacity_tpd": round(st["fresh_dairy_tpd"] * 1.5, 3),
                       "distance_km": dist(term, st["store_id"], rid)})
        trips = STORE_DELIVERIES[st["type"]]
        schedule.append({"route_id": rid, "vehicle": "Refrigerated truck (12 t)" if st["type"] != "convenience"
                         else "Refrigerated van (3 t)", "trips_per_week": trips,
                         "days": "Mon–Sun" if trips == 7 else ("Mon–Sat" if trips == 6 else "Mon, Wed, Fri"),
                         "departure_time": "04:00", "avg_load_t": round(st["fresh_dairy_tpd"] * 7 / trips, 3)})

    # --- statistics
    prod_yearly = []
    for y in sorted(NATIONAL):
        cows, fms, deliv = NATIONAL[y]
        cs = county_stats(y)
        prod_yearly.append({"year": y, "dairy_farms": cs["dairy_farms"], "dairy_cows": cs["dairy_cows"],
                            "milk_per_cow_kg": cs["milk_per_cow_kg"],
                            "milk_delivered_tonnes": cs["milk_delivered_tonnes"],
                            "sweden_dairy_farms": fms, "sweden_dairy_cows": cows,
                            "sweden_milk_delivered_tonnes": deliv})
    pop_now = sum(m[2] for m in MUNICIPALITIES)
    cons_yearly = []
    for y in sorted(CONSUMPTION):
        d, f_, c = CONSUMPTION[y]
        pop = round(pop_now / (1 + POP_GROWTH) ** (2023 - y), -2)
        cons_yearly.append({"year": y, "population": int(pop), "drinking_milk_kg_per_capita": d,
                            "fermented_kg_per_capita": f_, "cream_kg_per_capita": c,
                            "fresh_dairy_tonnes_region": int(round(pop * (d + f_ + c) / 1000, -1))})
    month_names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    monthly = []
    for k in range(12):
        days = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][k]
        monthly.append({"month": f"{BASE_YEAR}-{k + 1:02d}", "month_name": month_names[k],
                        "production_index": PRODUCTION_MONTHLY[k], "consumption_index": CONSUMPTION_MONTHLY[k],
                        "milk_delivered_tonnes": round(base["milk_delivered_tonnes"] / 366 * days * PRODUCTION_MONTHLY[k]),
                        "fresh_dairy_sold_tonnes": round(pop_now * fresh_kg_day / 1000 * days * CONSUMPTION_MONTHLY[k])})
    municipalities = [{"municipality_code": c, "municipality": n, "population": p, "seat": s, "lat": la, "lon": lo,
                       "fresh_dairy_tpd": round(p * fresh_kg_day / 1000, 2),
                       "dairy_farms": FARMS_PER_MUNI[n], "stores": sum(STORES[n])}
                      for c, n, p, s, la, lo in MUNICIPALITIES]

    files = {
        "dairy_farms.csv": farms, "dairy_facilities.csv": facilities, "external_supply.csv": external,
        "retail_stores.csv": stores, "transport_routes.csv": routes, "delivery_schedule.csv": schedule,
        "energy_substations.csv": energy, "municipalities.csv": municipalities,
        "milk_production_yearly.csv": prod_yearly, "milk_consumption_yearly.csv": cons_yearly,
        "monthly_pattern.csv": monthly,
    }
    for name, rows in files.items():
        write_csv(name, rows)

    meta = metadata(farms, stores)
    (OUT / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    supply = sum(f["milk_tpd"] for f in farms)
    demand = sum(s["fresh_dairy_tpd"] for s in stores)
    print(f"farms={len(farms)} cows={sum(f['dairy_cows'] for f in farms)} raw milk={supply:.0f} t/day "
          f"stores={len(stores)} fresh dairy demand={demand:.1f} t/day routes={len(routes)} -> {OUT}")


def col(name, typ, role=None, unit=None, desc=None):
    c = {"name": name, "type": typ}
    if role:
        c["role"] = role
    if unit:
        c["unit"] = unit
    if desc:
        c["description"] = desc
    return c


LATLON = [col("lat", "number", "latitude"), col("lon", "number", "longitude")]


def metadata(farms, stores) -> dict:
    has_roads = (OUT / ROADS_FILE).exists()
    return {
        "schema_version": "1.0",
        "title": "Östergötland milk supply chain (synthetic)",
        "description": (
            "A complete, self-contained synthetic network of how milk is produced, collected, processed and "
            "distributed in Östergötland: dairy farms, milk collection to the Arla Linköping dairy, regional "
            "terminals, deliveries to grocery stores, the roads between them, the substations they depend on, "
            "plus ten years of production and six years of consumption statistics. Selected for simulation, it "
            "replaces the platform's built-in network entirely, and only this dataset's data is used. "
            "Populations and national dairy statistics are rounded figures based on SCB and Jordbruksverket; "
            "county dairy figures are derived from them; all facilities, capacities and routes are invented. "
            "See README.md."
        ),
        "category": "production",
        "keywords": ["milk", "dairy", "Arla", "Östergötland", "distribution", "synthetic", "scenario"],
        "source": {
            "organization": "FoodChainIQ (synthetic dataset)",
            "collected_at": "2026-12-01",
            "method": ("Generated by backend/scripts/generate_milk_dataset.py from rounded public statistics "
                       "(SCB population; Jordbruksverket dairy and consumption statistics) and invented "
                       "facilities and routes."),
        },
        "license": "CC0-1.0",
        "contact": {"name": "FoodChainIQ team"},
        "sensitivity": "open",
        "spatial": {"crs": "EPSG:4326", "region": "Östergötland",
                    "geometry_type": "mixed" if has_roads else "point",
                    "bbox": [14.1, 57.7, 17.9, 59.5]},
        "temporal": {"start": "2015-01-01", "end": "2024-12-31", "resolution": "year"},
        "files": [
            {"name": "dairy_farms.csv", "format": "csv",
             "description": f"{len(farms)} dairy farms: herd size, yield and daily milk; collected every second day.",
             "columns": [col("farm_id", "string", "id"), col("name", "string", "name"),
                         col("municipality", "string", "category"), *LATLON,
                         col("dairy_cows", "integer", "measure", "cows"),
                         col("milk_per_cow_kg_year", "number", "measure", "kg/year"),
                         col("milk_tpd", "number", "measure", "t/day", "Raw milk produced per day"),
                         col("depends_on", "string", desc="Substation the farm needs for milking and cooling"),
                         col("collection_interval_days", "integer", unit="days")]},
            {"name": "dairy_facilities.csv", "format": "csv",
             "description": "The Arla Linköping dairy and four regional distribution terminals.",
             "columns": [col("facility_id", "string", "id"), col("name", "string", "name"),
                         col("type", "string", "category"), col("municipality", "string"), *LATLON,
                         col("capacity_tpd", "number", "measure", "t/day",
                             "Fresh dairy throughput available to the region"),
                         col("stock_tonnes", "number", "measure", "tonnes", "Finished goods in cold storage"),
                         col("depends_on", "string")]},
            {"name": "external_supply.csv", "format": "csv",
             "description": "Packaged milk that can be brought in from Arla dairies outside the county.",
             "columns": [col("source_id", "string", "id"), col("name", "string", "name"),
                         col("type", "string", "category"), *LATLON,
                         col("supply_tpd", "number", "measure", "t/day")]},
            {"name": "retail_stores.csv", "format": "csv",
             "description": f"{len(stores)} grocery stores; daily fresh dairy sales and days of stock on hand.",
             "columns": [col("store_id", "string", "id"), col("name", "string", "name"),
                         col("type", "string", "category"), col("municipality", "string", "category"),
                         col("municipality_code", "string", "municipality_code"), *LATLON,
                         col("population_served", "integer", "measure", "people"),
                         col("fresh_dairy_tpd", "number", "measure", "t/day"),
                         col("local_stock_days", "number", "measure", "days",
                             "Store shelf and backroom stock plus household fridges")]},
            {"name": "transport_routes.csv", "format": "csv",
             "description": "Milk collection, trunk, backup, import and store-delivery routes.",
             "columns": [col("route_id", "string", "id"), col("source", "string"), col("target", "string"),
                         col("mode", "string"), col("road", "string", "category"),
                         col("route_type", "string", "category"),
                         col("capacity_tpd", "number", "measure", "t/day"),
                         col("distance_km", "number", "measure", "km")]},
            *([{"name": ROADS_FILE, "format": "geojson",
                "description": ("Real road path of every route, one line per stretch of road, from OSRM routing "
                                "on OpenStreetMap data (© OpenStreetMap contributors, ODbL)."),
                "columns": [col("route_id", "string", "id"), col("seq", "integer"),
                            col("road_class", "string", "category",
                                desc="motorway | national | regional | county | local"),
                            col("road", "string", "name"),
                            col("length_km", "number", "measure", "km")]}] if has_roads else []),
            {"name": "delivery_schedule.csv", "format": "csv",
             "description": "Usual distribution pattern for every route: vehicle, trips, days and loads.",
             "columns": [col("route_id", "string", "id"), col("vehicle", "string", "category"),
                         col("trips_per_week", "number", "measure"), col("days", "string"),
                         col("departure_time", "string"), col("avg_load_t", "number", "measure", "tonnes")]},
            {"name": "energy_substations.csv", "format": "csv",
             "description": "One substation per municipality; farms and facilities depend on them.",
             "columns": [col("substation_id", "string", "id"), col("name", "string", "name"),
                         col("municipality", "string", "category"), *LATLON]},
            {"name": "municipalities.csv", "format": "csv",
             "description": "The 13 municipalities: population and fresh dairy demand.",
             "columns": [col("municipality_code", "string", "municipality_code"),
                         col("municipality", "string", "name"), col("population", "integer", "measure", "people"),
                         col("seat", "string"), *LATLON, col("fresh_dairy_tpd", "number", "measure", "t/day"),
                         col("dairy_farms", "integer", "measure"), col("stores", "integer", "measure")]},
            {"name": "milk_production_yearly.csv", "format": "csv",
             "description": "Dairy cows, farms and milk delivered, 2015–2024: Sweden and derived Östergötland.",
             "columns": [col("year", "integer", "time"), col("dairy_farms", "integer", "measure"),
                         col("dairy_cows", "integer", "measure"), col("milk_per_cow_kg", "number", "measure", "kg"),
                         col("milk_delivered_tonnes", "number", "measure", "tonnes"),
                         col("sweden_dairy_farms", "integer", "measure"),
                         col("sweden_dairy_cows", "integer", "measure"),
                         col("sweden_milk_delivered_tonnes", "number", "measure", "tonnes")]},
            {"name": "milk_consumption_yearly.csv", "format": "csv",
             "description": "Per-capita consumption and regional fresh dairy demand, 2019–2024.",
             "columns": [col("year", "integer", "time"), col("population", "integer", "measure", "people"),
                         col("drinking_milk_kg_per_capita", "number", "measure", "kg/year"),
                         col("fermented_kg_per_capita", "number", "measure", "kg/year"),
                         col("cream_kg_per_capita", "number", "measure", "kg/year"),
                         col("fresh_dairy_tonnes_region", "number", "measure", "tonnes")]},
            {"name": "monthly_pattern.csv", "format": "csv",
             "description": f"Seasonal pattern of production and consumption, {BASE_YEAR}.",
             "columns": [col("month", "string", "time"), col("month_name", "string"),
                         col("production_index", "number", "measure"), col("consumption_index", "number", "measure"),
                         col("milk_delivered_tonnes", "number", "measure", "tonnes"),
                         col("fresh_dairy_sold_tonnes", "number", "measure", "tonnes")]},
        ],
        "simulation": {
            "role": "network",
            "baseline": "none",
            "components": [
                {"role": "energy", "file": "energy_substations.csv",
                 "mapping": {"id": "substation_id", "name": "name"}},
                {"role": "production", "file": "dairy_farms.csv",
                 "mapping": {"id": "farm_id", "name": "name", "production_tpd": "milk_tpd",
                             "depends_on": "depends_on"}},
                {"role": "production", "file": "external_supply.csv",
                 "mapping": {"id": "source_id", "name": "name", "production_tpd": "supply_tpd", "type": "type"}},
                {"role": "processing", "file": "dairy_facilities.csv",
                 "mapping": {"id": "facility_id", "name": "name", "type": "type", "capacity_tpd": "capacity_tpd",
                             "stock_tonnes": "stock_tonnes", "depends_on": "depends_on"}},
                {"role": "demand", "file": "retail_stores.csv",
                 "mapping": {"id": "store_id", "name": "name", "population": "population_served",
                             "demand_tpd": "fresh_dairy_tpd", "local_stock_days": "local_stock_days"}},
                {"role": "logistics", "file": "transport_routes.csv",
                 "mapping": {"id": "route_id", "source": "source", "target": "target", "mode": "mode",
                             "capacity_tpd": "capacity_tpd", "distance_km": "distance_km"}},
                *([{"role": "route_geometry", "file": ROADS_FILE,
                    "mapping": {"route_id": "route_id", "road_class": "road_class", "road": "road",
                                "seq": "seq"}}] if has_roads else []),
            ],
            "scenarios": SCENARIOS,
        },
    }


SCENARIOS = [
    {"id": "milk-dairy-shutdown", "name": "Arla Linköping dairy shut down",
     "description": ("The dairy stops for a week (fire, contamination or IT failure). Milk can only come in "
                     "as packaged product from Arla Jönköping and Stockholm, over the E4."),
     "scenario": {"name": "Arla Linköping dairy shut down", "duration_days": 7,
                  "disruptions": [{"kind": "node_outage", "node_id": "arla-lkp-dairy", "capacity_factor": 0}]}},
    {"id": "milk-power-linkoping", "name": "Power cut in Linköping",
     "description": ("The Linköping substation fails. The dairy, the city terminal and the Linköping farms "
                     "run on backup power at 20% of capacity for five days."),
     "scenario": {"name": "Power cut in Linköping", "duration_days": 5,
                  "disruptions": [{"kind": "energy_outage", "node_id": "e-linkoping", "backup_factor": 0.2}]}},
    {"id": "milk-e4-closed", "name": "E4 closed between Linköping and Norrköping",
     "description": ("The E4 is closed both ways for ten days. Norrköping, Söderköping, Valdemarsvik and "
                     "Finspång lose their supply from the dairy and depend on milk from Stockholm."),
     "scenario": {"name": "E4 closed Linköping–Norrköping", "duration_days": 10,
                  "disruptions": [{"kind": "edge_closure", "edge_id": "r-dairy-tnkp-e4"},
                                  {"kind": "edge_closure", "edge_id": "r-tnkp-tlkp-e4"},
                                  {"kind": "edge_closure", "edge_id": "r-tlkp-tnkp-e4"}]}},
    {"id": "milk-diesel-shortage", "name": "Diesel shortage",
     "description": "Diesel rationing cuts every road transport, from milk tankers to store deliveries, by 40%.",
     "scenario": {"name": "Diesel shortage (−40%)", "duration_days": 14,
                  "disruptions": [{"kind": "fuel_shortage", "factor": 0.6}]}},
    {"id": "milk-feed-crisis", "name": "Feed crisis: farm output −60%",
     "description": ("Drought and feed shortage cut milk output on every farm by 60% for three weeks. "
                     "Shows how much surplus the region's farms have over its own demand."),
     "scenario": {"name": "Feed crisis (−60% milk)", "duration_days": 21,
                  "disruptions": [{"kind": "production_shock", "factor": 0.4}]}},
    {"id": "milk-winter-storm", "name": "Winter storm",
     "description": ("Snowstorm: the E4 north of Linköping and the road to Motala (väg 1050) close, and diesel deliveries "
                     "are disrupted (−30% road capacity) for six days."),
     "scenario": {"name": "Winter storm", "duration_days": 6,
                  "disruptions": [{"kind": "edge_closure", "edge_id": "r-dairy-tnkp-e4"},
                                  {"kind": "edge_closure", "edge_id": "r-dairy-tmot-rv36"},
                                  {"kind": "fuel_shortage", "factor": 0.7}]}},
]


if __name__ == "__main__":
    main()
