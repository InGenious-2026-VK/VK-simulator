"""PDF report of a stored simulation run."""

from tests.conftest import login


def _run(client, headers, name="Report test", disruptions=None):
    body = {"name": name, "duration_days": 5,
            "disruptions": disruptions or [{"kind": "fuel_shortage", "factor": 0.5}]}
    r = client.post("/api/simulate", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return r.json()["run_id"]


def test_report_is_a_pdf_with_cover_and_sections(client, planner):
    run_id = _run(client, planner)
    _run(client, planner, "Second run for comparison", [{"kind": "production_shock", "factor": 0.7}])
    r = client.get(f"/api/simulations/{run_id}/report", headers=planner)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/pdf"
    assert 'filename="foodchainiq-report-report-test-' in r.headers["content-disposition"]
    pdf = r.content
    assert pdf.startswith(b"%PDF") and len(pdf) > 50_000
    assert pdf.count(b"/Type /Page") - pdf.count(b"/Type /Pages") >= 8


def test_report_on_a_dataset_selection(client, planner):
    items = client.get("/api/datasets?q=milk&page_size=100", headers=planner).json()["items"]
    ds = next(d for d in items if d["title"] == "Östergötland milk supply chain (synthetic)")
    sel = client.post("/api/selections", headers=planner, json={"dataset_ids": [ds["id"]]}).json()["id"]
    r = client.post("/api/simulate", headers=planner, json={
        "name": "Dairy shut", "duration_days": 4, "selection_id": sel,
        "disruptions": [{"kind": "node_outage", "node_id": "arla-lkp-dairy", "capacity_factor": 0}]})
    assert r.status_code == 200, r.text
    rep = client.get(f"/api/simulations/{r.json()['run_id']}/report", headers=planner)
    assert rep.status_code == 200 and rep.content.startswith(b"%PDF")


def test_report_is_private(client, planner, producer):
    run_id = _run(client, planner, "Private run")
    assert client.get(f"/api/simulations/{run_id}/report", headers=producer).status_code == 404
    assert client.get(f"/api/simulations/{run_id}/report").status_code == 401
