# Östergötland milk supply chain (synthetic dataset)

A self-contained network of how milk is produced, collected, processed and
distributed in Östergötland. Selected in the Data Lake and sent to the
simulator, it **replaces the platform's built-in network**: the simulation uses
only the data in these files.

Regenerate with `python backend/scripts/generate_milk_dataset.py` (deterministic).
Road paths come from `python backend/scripts/fetch_route_roads.py`, which asks
an OSRM road router for every route and writes `route_roads.geojson` (only
missing routes; `--all` fetches all again). Run it after the generator when
routes change, then run the generator again so route distances use the road
lengths.

## What is real and what is not

| Part | Basis |
|---|---|
| Municipality populations (end of 2023) | Rounded, based on Statistics Sweden (SCB) |
| Swedish dairy cows, dairy farms, milk delivered 2015–2024 | Rounded, based on Jordbruksverket statistics |
| Per-capita consumption of drinking milk, fermented milk, cream 2019–2024 | Rounded, based on Jordbruksverket statistics |
| Östergötland cows, farms and milk | **Derived**: national figures × an assumed county share (7.4% of cows, 6.9% of farms) |
| Monthly patterns | Typical Swedish shape (spring flush, July dip), assumed |
| Farms, the dairy's capacities, terminals, stores, substations, routes, schedules | **Invented** |
| Road paths and road distances of the routes | Real roads: OSRM routing on OpenStreetMap data (© OpenStreetMap contributors, ODbL) between the invented sites |

The statistics are approximate: check them against the latest official tables
before quoting them. They are the constants at the top of the generator
(`MUNICIPALITIES`, `NATIONAL`, `CONSUMPTION`), so updating them and re-running
is all it takes. The Arla Linköping dairy is
named to make the scenario recognisable. Its capacities and stocks are invented
and do not describe the real plant.

## The network

```
176 dairy farms ──collection (every 2nd day)──► Arla Linköping dairy ──► 4 terminals ──► 79 stores
                                                   ▲                     (Linköping, Norrköping,
          Arla Jönköping / Arla Stockholm ─────────┴── packaged milk ──►  Motala, Mjölby)
          (outside the county, backup supply)
```

- **Supply:** about 570 t of raw milk a day from 21,600 cows, far more than
  the region drinks. Surplus milk leaves the region for other products.
- **Demand:** about 114 t of fresh dairy a day (drinking milk plus fermented
  products) sold through 79 grocery stores to about 474,000 people.
- **Buffers:** the dairy holds 120 t of finished goods and the terminals
  63 t. Stores and households hold 1.6–2.2 days.
- **Power:** every farm and facility depends on its municipality's substation.

## Files

| File | Rows | Simulation use |
|---|---|---|
| `energy_substations.csv` | 13 | `energy`: substations (`depends_on` targets) |
| `dairy_farms.csv` | 176 | `production`: farms; `milk_tpd` is supply |
| `external_supply.csv` | 2 | `production` with `type=import`: packaged milk from outside |
| `dairy_facilities.csv` | 5 | `processing`: the dairy (processing) and terminals (storage) |
| `retail_stores.csv` | 79 | `demand`: stores; `fresh_dairy_tpd`, `population_served`, `local_stock_days` |
| `transport_routes.csv` | 266 | `logistics`: the only links in the network (collection, trunk, backup, import, store delivery) |
| `route_roads.geojson` | one line per stretch of road | `route_geometry`: the real road path of every route, with `road_class` (motorway, national, regional, county, local) |
| `delivery_schedule.csv` | 266 | Reference: usual distribution pattern per route (vehicle, trips/week, days, departure, load) |
| `municipalities.csv` | 13 | Reference: population and demand per municipality |
| `milk_production_yearly.csv` | 10 | Reference: 2015–2024, Sweden and Östergötland |
| `milk_consumption_yearly.csv` | 6 | Reference: 2019–2024 per capita and regional totals |
| `monthly_pattern.csv` | 12 | Reference: seasonal production and consumption |

On the simulation map each route follows its roads, drawn wider for bigger
roads (E-roads widest, local roads thinnest), and shipments move along them
during playback.

Route capacities follow the delivery pattern: collection routes can carry
1.5 times the farm's daily milk, and store deliveries 1.5 times the store's daily sales.

## Built-in what-if scenarios

Shipped in `metadata.json` (`simulation.scenarios`) and offered in the
simulation window when this dataset is selected:

| Scenario | What happens |
|---|---|
| Arla Linköping dairy shut down (7 days) | Only imported milk; about 54% of demand met; store stocks run out on day 3 |
| Power cut in Linköping (5 days) | Dairy, city terminal and Linköping farms at 20% |
| E4 closed Linköping–Norrköping (10 days) | The east relies on milk from Stockholm |
| Diesel shortage (−40%, 14 days) | Every road transport cut |
| Feed crisis (−60% milk, 21 days) | Farms still produce more than the region needs |
| Winter storm (6 days) | E4 north and the Motala road (väg 1050) closed, plus −30% road capacity |

## Using it

- **Seeded automatically** with the demo data (`SEED_DEMO=true`), as a public
  dataset owned by the admin.
- **On a server without demo data:**
  `docker compose exec backend python -m app.load_package`.
- **Or upload it** in the Data Lake: `metadata.json` plus the 11 CSV files and
  `route_roads.geojson`.

Then select it in the Data Lake → Simulation. The datasets chip shows
"Dataset network only". The scenarios above appear in the scenario picker.
