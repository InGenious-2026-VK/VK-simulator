"""Users' own named scenarios: saved with the account, listed per network."""

from tests.conftest import login


def _body(name, **extra):
    return {"name": name, "description": "test",
            "scenario": {"duration_days": 9, "disruptions": [{"kind": "fuel_shortage", "factor": 0.5}]},
            **extra}


def test_save_list_update_delete(client, planner):
    r = client.post("/api/scenarios", headers=planner, json=_body("Diesel half"))
    assert r.status_code == 201, r.text
    s = r.json()
    assert s["id"].startswith("scn_") and s["saved"] is True
    assert s["scenario"]["duration_days"] == 9 and s["scenario"]["name"] == "Diesel half"

    listed = client.get("/api/scenarios", headers=planner).json()
    assert [x["id"] for x in listed if x["name"] == "Diesel half"] == [s["id"]]

    # names are unique per user (case-insensitive)
    r = client.post("/api/scenarios", headers=planner, json=_body("diesel HALF"))
    assert r.status_code == 409

    body = _body("Diesel half, E4 closed")
    body["scenario"]["disruptions"].append({"kind": "edge_closure", "edge_id": "imp-port-to-nkpg-cold"})
    r = client.put(f"/api/scenarios/{s['id']}", headers=planner, json=body)
    assert r.status_code == 200, r.text
    assert len(r.json()["scenario"]["disruptions"]) == 2

    # and it survives a new sign-in (stored with the account, not the session)
    again = login(client, "planner@foodchainiq.local", "planner1234")
    names = [x["name"] for x in client.get("/api/scenarios", headers=again).json()]
    assert "Diesel half, E4 closed" in names

    assert client.delete(f"/api/scenarios/{s['id']}", headers=planner).status_code == 204
    assert client.delete(f"/api/scenarios/{s['id']}", headers=planner).status_code == 404


def test_scenarios_are_private_and_need_sign_in(client, planner, admin):
    s = client.post("/api/scenarios", headers=planner, json=_body("Mine only")).json()
    assert client.get("/api/scenarios").status_code == 401
    assert "Mine only" not in [x["name"] for x in client.get("/api/scenarios", headers=admin).json()]
    assert client.put(f"/api/scenarios/{s['id']}", headers=admin, json=_body("x")).status_code == 404
    assert client.delete(f"/api/scenarios/{s['id']}", headers=admin).status_code == 404
    client.delete(f"/api/scenarios/{s['id']}", headers=planner)


def test_unknown_routes_are_rejected(client, planner):
    body = _body("Ghost road")
    body["scenario"]["disruptions"] = [{"kind": "edge_closure", "edge_id": "no-such-road"}]
    assert client.post("/api/scenarios", headers=planner, json=body).status_code == 422
