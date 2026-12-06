"""Window 4 — Simulation: network, presets, selection context, runs."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import merge
from ..access import audit
from ..db import get_db
from ..errors import ApiError, not_found
from ..models import Preset, Scenario, SimulationResult
from ..network import Network, load_network
from ..observability import REPORTS, SIM_SECONDS, SIMULATIONS
from ..orm import SavedScenario, SimulationRun, User, now
from ..presets import PRESETS
from ..scores import record_usage
from ..security import current_user, optional_user
from ..simulation import simulate
from .common import page_params, paginate
from .selections import load_selection, resolve

router = APIRouter(tags=["Simulation"])

DISCLAIMER = (
    "Synthetic baseline data. Facility locations, capacities and populations are "
    "invented for prototyping and do not represent real infrastructure."
)


STANDALONE_NOTE = (
    "Network built only from the selected dataset(s); the platform's built-in baseline is not used."
)


def serialize_network(net: Network) -> dict:
    return {
        "meta": net.meta,
        "disclaimer": STANDALONE_NOTE if net.meta.get("standalone") else DISCLAIMER,
        "nodes": [
            {
                "id": n.id,
                "type": n.type,
                "name": n.name,
                "coords": n.coords,
                "production_tpd": n.production_tpd or None,
                "supply_tpd": n.supply_tpd or None,
                "capacity_tpd": n.capacity_tpd or None,
                "stock_tonnes": n.stock_tonnes or None,
                "population": n.population or None,
                "demand_tpd": n.demand_tpd or None,
                "local_stock_days": n.local_stock_days or None,
                "depends_on": n.depends_on,
                "source": net.meta.get("sources", {}).get(n.id, "baseline"),
            }
            for n in net.nodes
        ],
        "edges": [
            {
                "id": e.id,
                "source": e.source,
                "target": e.target,
                "mode": e.mode,
                "capacity_tpd": e.capacity_tpd,
                "distance_km": e.distance_km,
                "coords": [net.node(e.source).coords, net.node(e.target).coords],
                "origin": net.meta.get("sources", {}).get(e.id, "baseline"),
                **({"segments": e.segments} if e.segments else {}),
            }
            for e in net.edges
        ],
    }


def _selection_network(db: Session, user: User | None, selection_id: str) -> tuple[Network, dict]:
    if user is None:
        raise ApiError(401, "unauthenticated", "Sign in to use a dataset selection.")
    sel = load_selection(db, user, selection_id)
    ok, gone = resolve(db, user, sel)
    net, ctx = merge.build(db, [{"id": ds.id, "version": v} for ds, v in ok])
    ctx["unavailable"] = gone
    return net, ctx


@router.get("/health")
def health() -> dict:
    net = load_network()
    return {
        "status": "ok",
        "nodes": len(net.nodes),
        "edges": len(net.edges),
        "total_demand_tpd": round(net.total_demand_tpd, 1),
    }


@router.get("/network")
def network(selection_id: Optional[str] = None, user: User | None = Depends(optional_user),
            db: Session = Depends(get_db)) -> dict:
    if not selection_id:
        return serialize_network(load_network())
    net, _ = _selection_network(db, user, selection_id)
    return serialize_network(net)


def _uses(preset: Preset, net: Network) -> bool:
    """True when every node / edge the preset disrupts exists in the network."""
    for d in preset.scenario.disruptions:
        if d.edge_id and not net.has_edge(d.edge_id):
            return False
        if d.node_id and not net.has_node(d.node_id):
            return False
    return True


def dataset_presets(net: Network, ctx: dict) -> tuple[list[Preset], list[str]]:
    """Scenarios shipped in the selected datasets' metadata that fit the network."""
    out, warnings = [], []
    for raw in ctx.get("scenarios", []):
        try:
            p = Preset(id=raw["id"], name=raw["name"], description=raw.get("description", ""),
                       scenario=Scenario(**raw["scenario"]))
        except (KeyError, TypeError, ValidationError):
            warnings.append(f"Scenario {raw.get('id', '?')!r} is malformed and was skipped.")
            continue
        if _uses(p, net):
            out.append(p)
        else:
            warnings.append(f"Scenario {p.name!r} refers to nodes or routes that are not in the network.")
    return out, warnings


@router.get("/presets")
def presets(selection_id: Optional[str] = None, user: User | None = Depends(optional_user),
            db: Session = Depends(get_db)) -> list[dict]:
    """Example scenarios. With a selection: the datasets' own scenarios plus any
    built-in ones whose nodes and routes exist in that selection's network."""
    if not selection_id:
        return [p.model_dump() for p in PRESETS]
    net, ctx = _selection_network(db, user, selection_id)
    own, _ = dataset_presets(net, ctx)
    builtin = [] if ctx["standalone"] else [p for p in PRESETS if _uses(p, net)]
    return [p.model_dump() for p in own + builtin]


@router.get("/simulation/context")
def simulation_context(selection_id: str, user: User = Depends(current_user),
                       db: Session = Depends(get_db)) -> dict:
    net, ctx = _selection_network(db, user, selection_id)
    _, scenario_warnings = dataset_presets(net, ctx)
    return {
        "selection_id": selection_id,
        "standalone": ctx["standalone"],
        "inputs": ctx["inputs"],
        "map_layers": ctx["map_layers"],
        "warnings": ctx["warnings"] + scenario_warnings,
        "unavailable": ctx["unavailable"],
        "road_paths": ctx.get("road_paths", 0),
        "network_size": {"nodes": len(net.nodes), "edges": len(net.edges),
                         "total_demand_tpd": round(net.total_demand_tpd, 1)},
    }


@router.post("/simulate", response_model=SimulationResult)
def run_simulation(scenario: Scenario, user: User | None = Depends(optional_user),
                   db: Session = Depends(get_db)) -> SimulationResult:
    inputs = {"selection_id": None, "datasets": []}
    if scenario.selection_id:
        net, ctx = _selection_network(db, user, scenario.selection_id)
        inputs = {"selection_id": scenario.selection_id, "datasets": ctx["datasets"]}
    else:
        net = load_network()
    with SIM_SECONDS.time():
        result = simulate(scenario, net)
    SIMULATIONS.labels("selection" if scenario.selection_id else "baseline").inc()
    result.inputs = inputs
    if user is not None:
        run = SimulationRun(user_id=user.id, selection_id=scenario.selection_id,
                            scenario=scenario.model_dump(), inputs=inputs, result={})
        db.add(run)
        db.flush()
        result.run_id = run.id
        run.result = result.model_dump(mode="json")
        record_usage(db, user, run, inputs["datasets"])
        audit(db, user, "simulation.run", run_id=run.id, selection_id=scenario.selection_id)
        db.commit()
    return result


def _run_summary(r: SimulationRun) -> dict:
    rs = (r.result or {}).get("region_summary", {})
    return {
        "run_id": r.id,
        "created_at": r.created_at,
        "scenario": r.scenario,
        "inputs": r.inputs,
        "feedback": r.feedback,
        "summary": {k: rs.get(k) for k in ("pct_demand_met", "people_affected", "worst_area",
                                           "total_unmet_tpd")},
    }


@router.get("/simulations")
def list_runs(paging=Depends(page_params), user: User = Depends(current_user),
              db: Session = Depends(get_db)) -> dict:
    q = select(SimulationRun).where(SimulationRun.user_id == user.id).order_by(
        SimulationRun.created_at.desc())
    return paginate(db, q, paging, _run_summary)


@router.get("/simulations/{run_id}/report", tags=["Simulation"])
def run_report(run_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    """The run as a PDF report: data basis, scenario, maps, results and comparisons."""
    from ..report import build_report, report_filename

    r = db.get(SimulationRun, run_id)
    if r is None or (r.user_id != user.id and user.role != "admin") or not r.result:
        raise not_found("run", run_id)
    pdf = build_report(db, user, r)
    REPORTS.inc()
    audit(db, user, "simulation.report", run_id=r.id)
    db.commit()
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{report_filename(r)}"'})


@router.get("/simulations/{run_id}")
def get_run(run_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    r = db.get(SimulationRun, run_id)
    if r is None or (r.user_id != user.id and user.role != "admin"):
        raise not_found("run", run_id)
    return {**_run_summary(r), "result": r.result}


# ---------------------------------------------------------------- saved scenarios
#
# A user's own named what-if scenarios. They are stored with the account, so
# they are there again after the next sign-in. Listing with a selection returns
# only those that fit its network (every route / node they disrupt exists).


class ScenarioBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    scenario: Scenario
    selection_id: Optional[str] = None


def _serialize_saved(s: SavedScenario) -> dict:
    return {
        "id": s.id,
        "name": s.name,
        "description": s.description or "",
        "scenario": s.scenario,
        "datasets": s.datasets or [],
        "saved": True,
        "created_at": s.created_at,
        "updated_at": s.updated_at,
    }


def _clean_scenario(sc: Scenario, name: str) -> dict:
    return {"name": name, "duration_days": sc.duration_days,
            "disruptions": [d.model_dump(exclude_none=True) for d in sc.disruptions]}


def _network_for(db: Session, user: User, selection_id: Optional[str]) -> tuple[Network, list[dict]]:
    if not selection_id:
        return load_network(), []
    net, ctx = _selection_network(db, user, selection_id)
    return net, [{"id": d["id"], "title": d.get("title")} for d in ctx["datasets"]]


def _own(db: Session, user: User, scenario_id: str) -> SavedScenario:
    s = db.get(SavedScenario, scenario_id)
    if s is None or s.user_id != user.id:
        raise not_found("scenario", scenario_id)
    return s


def _name_taken(db: Session, user: User, name: str, except_id: Optional[str] = None) -> None:
    q = select(SavedScenario.id).where(SavedScenario.user_id == user.id,
                                       func.lower(SavedScenario.name) == name.lower())
    if except_id:
        q = q.where(SavedScenario.id != except_id)
    if db.scalar(q):
        raise ApiError(409, "scenario_name_taken", f"You already have a scenario named {name!r}.")


@router.get("/scenarios")
def list_saved(selection_id: Optional[str] = None, user: User = Depends(current_user),
               db: Session = Depends(get_db)) -> list[dict]:
    """The signed-in user's saved scenarios that fit the selected network."""
    net, _ = _network_for(db, user, selection_id)
    rows = db.scalars(select(SavedScenario).where(SavedScenario.user_id == user.id)
                      .order_by(SavedScenario.name)).all()
    out = []
    for r in rows:
        try:
            sc = Scenario(**r.scenario)
        except (TypeError, ValidationError):
            continue
        if _uses(Preset(id=r.id, name=r.name, description="", scenario=sc), net):
            out.append(_serialize_saved(r))
    return out


@router.post("/scenarios", status_code=201)
def create_saved(body: ScenarioBody, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    name = body.name.strip()
    if not name:
        raise ApiError(400, "validation_error", "Give the scenario a name.")
    _name_taken(db, user, name)
    net, datasets = _network_for(db, user, body.selection_id)
    if not _uses(Preset(id="new", name=name, description="", scenario=body.scenario), net):
        raise ApiError(422, "scenario_invalid", "The scenario refers to routes or nodes that are not in the network.")
    s = SavedScenario(user_id=user.id, name=name, description=body.description.strip(),
                      scenario=_clean_scenario(body.scenario, name), datasets=datasets)
    db.add(s)
    db.flush()
    audit(db, user, "scenario.create", scenario_id=s.id, name=name)
    db.commit()
    return _serialize_saved(s)


@router.put("/scenarios/{scenario_id}")
def update_saved(scenario_id: str, body: ScenarioBody, user: User = Depends(current_user),
                 db: Session = Depends(get_db)) -> dict:
    s = _own(db, user, scenario_id)
    name = body.name.strip()
    if not name:
        raise ApiError(400, "validation_error", "Give the scenario a name.")
    _name_taken(db, user, name, except_id=s.id)
    net, datasets = _network_for(db, user, body.selection_id)
    if not _uses(Preset(id=s.id, name=name, description="", scenario=body.scenario), net):
        raise ApiError(422, "scenario_invalid", "The scenario refers to routes or nodes that are not in the network.")
    s.name, s.description = name, body.description.strip()
    s.scenario = _clean_scenario(body.scenario, name)
    s.datasets = datasets
    s.updated_at = now()
    audit(db, user, "scenario.update", scenario_id=s.id)
    db.commit()
    return _serialize_saved(s)


@router.delete("/scenarios/{scenario_id}", status_code=204)
def delete_saved(scenario_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    s = _own(db, user, scenario_id)
    db.delete(s)
    audit(db, user, "scenario.delete", scenario_id=scenario_id)
    db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- run feedback


class FeedbackBody(BaseModel):
    rating: Optional[Literal["up", "meh", "down"]] = None


@router.put("/simulations/{run_id}/feedback")
def rate_run(run_id: str, body: FeedbackBody, user: User = Depends(current_user),
             db: Session = Depends(get_db)) -> dict:
    """Rate a run's result. The rating counts toward the feedback score of every
    dataset the run used; `null` removes it. Only the latest rating counts."""
    r = db.get(SimulationRun, run_id)
    if r is None or r.user_id != user.id:
        raise not_found("run", run_id)
    if not (r.inputs or {}).get("datasets"):
        raise ApiError(422, "nothing_to_rate",
                       "This run used only the baseline network, so there are no datasets to rate.")
    r.feedback = body.rating
    r.feedback_at = now() if body.rating else None
    audit(db, user, "simulation.feedback", run_id=r.id, rating=body.rating)
    db.commit()
    return {"run_id": r.id, "feedback": r.feedback, "feedback_at": r.feedback_at}
