"""The Östergötland milk package: a standalone network that replaces the baseline."""

import csv
import json
from pathlib import Path

import pytest

from app.metadata import validate_metadata
from app.network import load_network

PKG = Path(__file__).resolve().parents[1] / "app" / "data" / "ostergotland_milk"
META = json.loads((PKG / "metadata.json").read_text(encoding="utf-8"))


def _rows(name):
    with open(PKG / name, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_package_is_valid_and_consistent():
    assert validate_metadata(META) == []
    assert {f["name"] for f in META["files"]} == {p.name for p in PKG.glob("*.csv")} | {"route_roads.geojson"}
    ids = set()
    for f in ("dairy_farms.csv", "dairy_facilities.csv", "external_supply.csv", "retail_stores.csv",
              "energy_substations.csv"):
        rows = _rows(f)
        key = next(k for k in rows[0] if k.endswith("_id"))
        ids |= {r[key] for r in rows}
    routes = _rows("transport_routes.csv")
    assert all(r["source"] in ids and r["target"] in ids for r in routes)
    # every store is delivered to; every farm is collected from
    assert {r["store_id"] for r in _rows("retail_stores.csv")} <= {r["target"] for r in routes}
    assert {r["farm_id"] for r in _rows("dairy_farms.csv")} <= {r["source"] for r in routes}
    # the region produces more raw milk than it drinks
    supply = sum(float(r["milk_tpd"]) for r in _rows("dairy_farms.csv"))
    demand = sum(float(r["fresh_dairy_tpd"]) for r in _rows("retail_stores.csv"))
    assert 450 < supply < 700 and 90 < demand < 140


@pytest.fixture(scope="module")
def milk(client, planner):
    items = client.get("/api/datasets?q=milk&page_size=100", headers=planner).json()["items"]
    ds = next(d for d in items if d["title"] == META["title"])
    assert ds["status"] == "ready" and ds["visibility"] == "public"
    r = client.post("/api/selections", headers=planner, json={"dataset_ids": [ds["id"]]})
    assert r.status_code == 201, r.text
    return ds, r.json()["id"]


def test_network_comes_only_from_the_dataset(client, planner, milk):
    _, sel = milk
    ctx = client.get(f"/api/simulation/context?selection_id={sel}", headers=planner).json()
    assert ctx["standalone"] is True
    assert ctx["warnings"] == []
    assert ctx["inputs"]["production"]["nodes_added"] == 176 + 2
    assert ctx["inputs"]["processing"]["nodes_added"] == 5
    assert ctx["inputs"]["population"]["nodes_added"] == 79
    assert ctx["inputs"]["logistics"]["edges_added"] == 266
    assert ctx["inputs"]["energy"]["nodes_added"] == 13

    viz = client.get(f"/api/visualizations/summary?selection_id={sel}", headers=planner).json()
    assert viz["simulation_standalone"] is True
    assert set(viz["simulation_readiness"].values()) == {f"dataset:{milk[0]['id']}"}

    net = client.get(f"/api/network?selection_id={sel}", headers=planner).json()
    baseline_ids = {n.id for n in load_network().nodes} | {e.id for e in load_network().edges}
    ids = {n["id"] for n in net["nodes"]} | {e["id"] for e in net["edges"]}
    assert not ids & baseline_ids, "no baseline node or route may leak in"
    assert all(n["source"] != "baseline" for n in net["nodes"])
    assert all(e["origin"] != "baseline" for e in net["edges"])
    assert len(net["edges"]) == 266  # no guessed links
    types = {n["type"] for n in net["nodes"]}
    assert types == {"farm", "import", "processing", "storage", "demand", "energy"}
    assert "built only from the selected" in net["disclaimer"]


def test_routes_follow_real_roads(client, planner, milk):
    _, sel = milk
    ctx = client.get(f"/api/simulation/context?selection_id={sel}", headers=planner).json()
    assert ctx["road_paths"] == 266
    net = client.get(f"/api/network?selection_id={sel}", headers=planner).json()
    nodes = {n["id"]: n["coords"] for n in net["nodes"]}
    classes = set()
    for e in net["edges"]:
        segs = e["segments"]
        assert segs and all(len(sg["coords"]) >= 2 for sg in segs)
        classes |= {sg["road_class"] for sg in segs}
        # the path starts at the route's source and ends at its target
        assert segs[0]["coords"][0] == pytest.approx(nodes[e["source"]], abs=1e-4)
        assert segs[-1]["coords"][-1] == pytest.approx(nodes[e["target"]], abs=1e-4)
        # consecutive stretches join up
        for a, b in zip(segs, segs[1:]):
            assert a["coords"][-1] == b["coords"][0]
    assert {"motorway", "local"} <= classes
    # the dataset's map layer shows the sites, not the road paths
    ds, _ = milk
    geo = client.get(f"/api/datasets/{ds['id']}/geometry", headers=planner).json()
    assert {f["geometry"]["type"] for f in geo["features"]} == {"Point"}
    e4 = next(e for e in net["edges"] if e["id"] == "r-dairy-tnkp-e4")
    assert any(sg["road_class"] == "motorway" and "E4" in sg["road"] for sg in e4["segments"])


def test_dataset_scenarios_replace_builtin_presets(client, planner, milk):
    _, sel = milk
    presets = client.get(f"/api/presets?selection_id={sel}", headers=planner).json()
    assert [p["id"] for p in presets] == [s["id"] for s in META["simulation"]["scenarios"]]
    # without a selection, the built-in presets are unchanged
    assert "milk-dairy-shutdown" not in {p["id"] for p in client.get("/api/presets").json()}


def _run(client, headers, sel, scenario):
    r = client.post("/api/simulate", headers=headers, json={**scenario, "selection_id": sel})
    assert r.status_code == 200, r.text
    return r.json()


def test_scenarios_behave_plausibly(client, planner, milk):
    _, sel = milk
    by_id = {s["id"]: s["scenario"] for s in META["simulation"]["scenarios"]}
    normal = _run(client, planner, sel, {"duration_days": 7, "disruptions": []})
    assert normal["region_summary"]["pct_demand_met"] >= 99.5
    assert normal["region_summary"]["people_affected"] == 0
    assert len([n for n in normal["nodes"] if n["type"] == "demand"]) == 79

    shutdown = _run(client, planner, sel, by_id["milk-dairy-shutdown"])
    s = shutdown["region_summary"]
    assert s["pct_demand_met"] < 80  # imports alone can't cover the region
    assert s["people_affected"] > 0 and s["first_buffer_failure_day"] is not None
    # milk still arrives through the import routes
    flows = {e["id"]: e["flow_tpd"] for e in shutdown["edges"]}
    assert flows["r-sthlm-tnkp-e4"] > 0 and flows["r-jkp-tmjo-e4"] > 0

    e4 = _run(client, planner, sel, by_id["milk-e4-closed"])
    assert e4["region_summary"]["pct_demand_met"] < 100
    hit = {n["name"].split()[0] for n in e4["nodes"] if n["type"] == "demand" and n["unmet_fraction"] > 0}
    assert hit and hit <= {"Norrköping", "Söderköping", "Valdemarsvik", "Finspång"}  # east of the closure

    feed = _run(client, planner, sel, by_id["milk-feed-crisis"])
    assert feed["region_summary"]["pct_demand_met"] >= 99.5  # farms have a large surplus

    diesel = _run(client, planner, sel, by_id["milk-diesel-shortage"])
    assert diesel["region_summary"]["pct_demand_met"] < normal["region_summary"]["pct_demand_met"]


def test_standalone_needs_demand(client, planner):
    """A baseline-free dataset without any demand can't be simulated."""
    import io

    meta = {**META, "title": "Milk farms only (test)",
            "files": [f for f in META["files"] if f["name"] == "dairy_farms.csv"],
            "simulation": {"role": "network", "baseline": "none",
                           "components": [c for c in META["simulation"]["components"]
                                          if c["file"] == "dairy_farms.csv"]}}
    files = [("metadata", ("metadata.json", json.dumps(meta), "application/json")),
             ("files", ("dairy_farms.csv", io.BytesIO((PKG / "dairy_farms.csv").read_bytes()), "text/csv"))]
    ds = client.post("/api/datasets", headers=planner, files=files, data={"visibility": "private"})
    assert ds.status_code == 202, ds.text
    sel = client.post("/api/selections", headers=planner, json={"dataset_ids": [ds.json()["id"]]}).json()["id"]
    r = client.get(f"/api/simulation/context?selection_id={sel}", headers=planner)
    assert r.status_code == 422 and "no demand" in r.json()["error"]["message"]


def test_changed_package_becomes_a_new_version(client, tmp_path):
    """Servers seeded before a package changed pick the change up on start."""
    import shutil

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.orm import Dataset, User
    from app.seed import load_package

    folder = tmp_path / "pkg"
    shutil.copytree(PKG, folder)
    meta = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    meta["title"] = "Milk package copy (test)"
    (folder / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    db = SessionLocal()
    try:
        owner = db.scalar(select(User).where(User.role == "admin"))
        ds = load_package(db, folder, owner, "private")
        assert ds is not None and ds.version == 1
        assert load_package(db, folder, owner, "private") is None  # unchanged: nothing to do

        (folder / "retail_stores.csv").write_text(
            (folder / "retail_stores.csv").read_text(encoding="utf-8").replace("supermarket 1,", "supermarket A,"), encoding="utf-8")
        assert load_package(db, folder, owner, "private").version == 2
        db.expire_all()
        assert db.get(Dataset, ds.id).status == "ready"
        assert load_package(db, folder, owner, "private") is None
    finally:
        db.close()
