"""PDF report of a simulation run.

One document that gives the whole picture: the data the run was built on (with
the dataset charts shown in the Visualization window), the scenario, the
network and impact maps, the day-by-day results, and comparisons with an
undisrupted baseline and the user's other runs on the same data.

Charts are drawn with matplotlib and the document is laid out with reportlab.
Fonts are the DejaVu family bundled with matplotlib (full Unicode: å, ä, ö, →).
"""

from __future__ import annotations

import io
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "fciq-matplotlib"))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402,F401
from matplotlib.lines import Line2D  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.enums import TA_LEFT  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.lib.utils import ImageReader  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402
from reportlab.pdfgen import canvas as rl_canvas  # noqa: E402
from reportlab.platypus import (  # noqa: E402
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    Image,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from . import merge  # noqa: E402
from .access import can_see, group_ids  # noqa: E402
from .errors import ApiError  # noqa: E402
from .models import Scenario  # noqa: E402
from .network import Network, load_network  # noqa: E402
from .orm import Dataset, SavedScenario, SimulationRun, User  # noqa: E402
from .simulation import simulate  # noqa: E402

ASSETS = Path(__file__).parent / "report_assets"
LOGO = ASSETS / "logo.png"
BOUNDARY = ASSETS / "ostergotland-boundary.json"

# Brand
INK = "#0b1b33"
TEXT = "#33435a"
MUTED = "#5b6b80"
LINE = "#e3ebf5"
BLUE = "#0a5aa6"
PALE = "#f3f7fc"
GREEN = "#16a34a"
RED = "#dc2626"

SEVERITY_COLOR = {"none": "#cbd5e1", "minor": "#facc15", "moderate": "#fb923c",
                  "severe": "#ef4444", "critical": "#b91c1c"}
SEVERITY_LABEL = {"none": "Supplied", "minor": "At risk", "moderate": "Moderate shortfall",
                  "severe": "Severe shortfall", "critical": "Critical shortfall"}
NODE_COLOR = {"farm": "#0ea5e9", "import": "#0d9488", "processing": "#f59e0b", "storage": "#8b5cf6",
              "demand": "#a855f7", "energy": "#ef4444"}
NODE_LABEL = {"farm": "Farms / production", "import": "Supply from outside", "processing": "Processing",
              "storage": "Storage / distribution", "demand": "Demand points", "energy": "Energy"}
ROAD_WIDTH = {"motorway": 1.5, "national": 1.15, "regional": 0.85, "county": 0.65, "local": 0.45}

PAGE_W, PAGE_H = A4
MARGIN = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN


# ---------------------------------------------------------------- fonts & styles

def _fonts() -> None:
    if "Body" in pdfmetrics.getRegisteredFontNames():
        return
    ttf = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    pdfmetrics.registerFont(TTFont("Body", str(ttf / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("Body-Bold", str(ttf / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFont(TTFont("Body-Italic", str(ttf / "DejaVuSans-Oblique.ttf")))
    from reportlab.pdfbase.pdfmetrics import registerFontFamily
    registerFontFamily("Body", normal="Body", bold="Body-Bold", italic="Body-Italic", boldItalic="Body-Bold")


def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("body", fontName="Body", fontSize=9.2, leading=13.4, textColor=colors.HexColor(TEXT),
                          alignment=TA_LEFT, spaceAfter=5)
    return {
        "body": base,
        "small": ParagraphStyle("small", parent=base, fontSize=7.8, leading=10.5, textColor=colors.HexColor(MUTED)),
        "cell": ParagraphStyle("cell", parent=base, fontSize=7.9, leading=10.2, spaceAfter=0),
        "cellb": ParagraphStyle("cellb", parent=base, fontName="Body-Bold", fontSize=7.9, leading=10.2,
                                spaceAfter=0, textColor=colors.HexColor(INK)),
        "h1": ParagraphStyle("h1", parent=base, fontName="Body-Bold", fontSize=17, leading=21,
                             textColor=colors.HexColor(INK), spaceBefore=2, spaceAfter=4),
        "h2": ParagraphStyle("h2", parent=base, fontName="Body-Bold", fontSize=11.5, leading=15,
                             textColor=colors.HexColor(INK), spaceBefore=10, spaceAfter=4),
        "h3": ParagraphStyle("h3", parent=base, fontName="Body-Bold", fontSize=9.6, leading=13,
                             textColor=colors.HexColor(BLUE), spaceBefore=6, spaceAfter=3),
        "kicker": ParagraphStyle("kicker", parent=base, fontName="Body-Bold", fontSize=7.6, leading=10,
                                 textColor=colors.HexColor(BLUE), spaceAfter=1),
        "caption": ParagraphStyle("caption", parent=base, fontName="Body-Italic", fontSize=7.6, leading=10,
                                  textColor=colors.HexColor(MUTED), spaceBefore=2, spaceAfter=8),
        "bullet": ParagraphStyle("bullet", parent=base, leftIndent=11, bulletIndent=2, spaceAfter=3),
    }


def _esc(s: Any) -> str:
    return (str(s if s is not None else "")
            .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _n(v: float | None, digits: int = 0) -> str:
    if v is None:
        return "–"
    if digits == 0:
        return f"{round(v):,}".replace(",", " ")
    return f"{v:,.{digits}f}".replace(",", " ")


def _pct(v: float | None, digits: int = 1) -> str:
    return "–" if v is None else f"{v:.{digits}f}%"


# ---------------------------------------------------------------- data

class _Data:
    """Everything the report shows, gathered once."""

    def __init__(self, db: Session, user: User, run: SimulationRun):
        self.user = user
        self.run = run
        self.result: dict = run.result or {}
        self.scenario: dict = run.scenario or {}
        self.name = self.result.get("scenario_name") or self.scenario.get("name") or "Custom scenario"
        self.days = int(self.result.get("duration_days") or self.scenario.get("duration_days") or 1)
        self.summary: dict = self.result.get("region_summary") or {}
        self.timeline: list[dict] = self.result.get("timeline") or []
        self.generated = datetime.now(timezone.utc)

        items = (run.inputs or {}).get("datasets") or []
        groups = group_ids(db, user)
        self.datasets: list[tuple[Dataset, int, Any]] = []
        self.missing: list[str] = []
        for it in items:
            ds = db.get(Dataset, it["id"])
            if ds is None or not can_see(db, user, ds, groups) or ds.version_row(it["version"]) is None:
                self.missing.append(it.get("title") or it["id"])
                continue
            self.datasets.append((ds, it["version"], ds.version_row(it["version"])))

        self.net: Network | None = None
        self.ctx: dict = {}
        if items:
            if self.datasets:
                try:
                    self.net, self.ctx = merge.build(db, [{"id": d.id, "version": v} for d, v, _ in self.datasets])
                except ApiError:
                    self.net = None
        else:
            self.net = load_network()
        self.standalone = bool(self.ctx.get("standalone"))

        # Same network, no disruption: the reference for every comparison.
        self.baseline: dict | None = None
        if self.net is not None:
            base = simulate(Scenario(name="No disruption", duration_days=self.days, disruptions=[]), self.net)
            self.baseline = base.model_dump()

        # The user's other runs on the same data.
        key = sorted(d["id"] for d in items)
        self.others: list[SimulationRun] = []
        q = (select(SimulationRun).where(SimulationRun.user_id == run.user_id, SimulationRun.id != run.id)
             .order_by(SimulationRun.created_at.desc()).limit(60))
        for r in db.scalars(q):
            if sorted(d["id"] for d in (r.inputs or {}).get("datasets") or []) == key and r.result:
                self.others.append(r)
            if len(self.others) >= 6:
                break

        # A description for the scenario: the user's saved scenario or a dataset scenario with the same name.
        self.description = ""
        saved = db.scalar(select(SavedScenario).where(SavedScenario.user_id == run.user_id,
                                                      SavedScenario.name == self.name))
        if saved is not None:
            self.description = saved.description or ""
        else:
            for sc in self.ctx.get("scenarios", []):
                if sc.get("name") == self.name:
                    self.description = sc.get("description", "")

        self.node_name = {n["id"]: n["name"] for n in self.result.get("nodes", [])}
        if self.net is not None:
            self.node_name.update({n.id: n.name for n in self.net.nodes})

    # -- derived numbers
    @property
    def peak_people(self) -> int:
        return max((p.get("people_affected", 0) for p in self.timeline), default=0)

    @property
    def end_buffer(self) -> float | None:
        return self.timeline[-1].get("buffer_reserve_pct") if self.timeline else None

    def edge_label(self, edge_id: str) -> str:
        e = self.net.edge(edge_id) if self.net is not None and self.net.has_edge(edge_id) else None
        if e is None:
            return edge_id
        roads = []
        for sg in e.segments or []:
            if sg.get("road_class") in ("motorway", "national", "regional") and sg.get("road"):
                for r in str(sg["road"]).split(", "):
                    if r and r not in roads:
                        roads.append(r)
        via = f" (via {', '.join(roads[:2])})" if roads else ""
        return f"{self.node_name.get(e.source, e.source)} → {self.node_name.get(e.target, e.target)}{via}"


def _disruption_rows(d: _Data) -> list[tuple[str, str, str]]:
    rows = []
    for x in d.scenario.get("disruptions", []):
        kind = x.get("kind")
        if kind == "edge_closure":
            rows.append(("Route closed", d.edge_label(x.get("edge_id", "")),
                         f"{_pct(100 * (x.get('capacity_factor') or 0), 0)} capacity left"))
        elif kind == "node_outage":
            rows.append(("Site offline", d.node_name.get(x.get("node_id"), x.get("node_id")),
                         f"{_pct(100 * (x.get('capacity_factor') or 0), 0)} capacity left"))
        elif kind == "energy_outage":
            nid = x.get("node_id")
            deps = sum(1 for n in (d.net.nodes if d.net else []) if nid in n.depends_on)
            rows.append(("Power outage", f"{d.node_name.get(nid, nid)} ({deps} dependent sites)",
                         f"backup power {_pct(100 * (x.get('backup_factor') or 0), 0)}"))
        elif kind == "production_shock":
            rows.append(("Production shock", "All production in the region",
                         f"output at {_pct(100 * x.get('factor', 1), 0)} of normal"))
        elif kind == "fuel_shortage":
            rows.append(("Fuel shortage", "All road transport",
                         f"capacity at {_pct(100 * x.get('factor', 1), 0)} of normal"))
        else:
            rows.append((str(kind), json.dumps(x), ""))
    return rows


# ---------------------------------------------------------------- charts

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 8, "axes.edgecolor": "#cbd5e1", "axes.labelcolor": TEXT,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.titlesize": 9, "axes.titleweight": "bold",
    "axes.titlecolor": INK, "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True,
    "grid.color": "#e8eef6", "grid.linewidth": 0.6, "legend.frameon": False, "legend.fontsize": 7.2,
})


def _png(fig, width_mm: float) -> Image:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    w, h = ImageReader(buf).getSize()
    buf.seek(0)
    width = width_mm * mm
    return Image(buf, width=width, height=width * h / w)


def _boundary() -> list[list[float]] | None:
    try:
        return json.loads(BOUNDARY.read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"][0]
    except (OSError, KeyError, IndexError, ValueError):
        return None


def _map(d: _Data, mode: str, width_mm: float) -> Image | None:
    """mode 'network' (sites by type) or 'impact' (demand points by severity)."""
    if d.net is None:
        return None
    fig, ax = plt.subplots(figsize=(7.2, 5.6))
    ring = _boundary()
    if ring:
        xs, ys = zip(*ring)
        ax.fill(xs, ys, color="#f1f5fa", zorder=0)
        ax.plot(xs, ys, color="#94a3b8", lw=0.8, zorder=1)
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    else:
        pts = [n.coords for n in d.net.nodes]
        x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
        y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    pad_x, pad_y = (x1 - x0) * 0.04, (y1 - y0) * 0.04

    closed = {e["id"] for e in d.result.get("edges", []) if e.get("closed")}
    saturated = {e["id"] for e in d.result.get("edges", []) if e.get("saturated") and not e.get("closed")}
    for e in d.net.edges:
        segs = e.segments or [{"road_class": "local",
                               "coords": [d.net.node(e.source).coords, d.net.node(e.target).coords]}]
        for sg in segs:
            xs, ys = zip(*sg["coords"])
            lw = ROAD_WIDTH.get(sg.get("road_class"), 0.6)
            if mode == "impact" and e.id in closed:
                ax.plot(xs, ys, color=RED, lw=lw + 1.6, zorder=3, solid_capstyle="round")
            elif mode == "impact" and e.id in saturated:
                ax.plot(xs, ys, color="#f97316", lw=lw + 0.8, zorder=2.5, solid_capstyle="round")
            else:
                ax.plot(xs, ys, color="#8a9bb3", lw=lw, zorder=2, alpha=0.75, solid_capstyle="round")

    handles = []
    if mode == "network":
        for t in ("farm", "import", "processing", "storage", "demand", "energy"):
            pts = [n.coords for n in d.net.nodes if n.type == t]
            if not pts:
                continue
            size = {"farm": 7, "demand": 14, "energy": 12, "processing": 46, "storage": 30, "import": 34}[t]
            ax.scatter([p[0] for p in pts], [p[1] for p in pts], s=size, c=NODE_COLOR[t], edgecolors="white",
                       linewidths=0.4, zorder=4 if t != "processing" else 5)
            handles.append(Line2D([], [], marker="o", ls="", color=NODE_COLOR[t], markersize=5,
                                  label=f"{NODE_LABEL[t]} ({len(pts)})"))
        handles.append(Line2D([], [], color="#8a9bb3", lw=1.4, label="Routes (wider = bigger road)"))
    else:
        others = [n.coords for n in d.net.nodes if n.type != "demand"]
        if others:
            ax.scatter([p[0] for p in others], [p[1] for p in others], s=4, c="#94a3b8", zorder=4)
        offline = {x.get("node_id") for x in d.scenario.get("disruptions", [])
                   if x.get("kind") in ("node_outage", "energy_outage")}
        for n in d.result.get("nodes", []):
            if n["type"] != "demand":
                continue
            size = 10 + math.sqrt(max(n.get("population", 0), 0)) / 2.2
            ax.scatter([n["coords"][0]], [n["coords"][1]], s=size, c=SEVERITY_COLOR.get(n["severity"], "#cbd5e1"),
                       edgecolors="#334155", linewidths=0.35, zorder=5, alpha=0.92)
        for nid in offline:
            if d.net.has_node(nid):
                c = d.net.node(nid).coords
                ax.scatter([c[0]], [c[1]], s=80, marker="X", c=RED, edgecolors="white", linewidths=0.8, zorder=6)
        for sev in ("none", "minor", "moderate", "severe", "critical"):
            handles.append(Line2D([], [], marker="o", ls="", color=SEVERITY_COLOR[sev], markeredgecolor="#334155",
                                  markeredgewidth=0.4, markersize=6, label=SEVERITY_LABEL[sev]))
        handles += [Line2D([], [], color=RED, lw=2.4, label="Closed route"),
                    Line2D([], [], color="#f97316", lw=1.8, label="Route at full capacity")]
        if offline:
            handles.append(Line2D([], [], marker="X", ls="", color=RED, markersize=7, label="Site / power offline"))

    ax.set_xlim(x0 - pad_x, x1 + pad_x)
    ax.set_ylim(y0 - pad_y, y1 + pad_y)
    ax.set_aspect(1 / math.cos(math.radians((y0 + y1) / 2)))
    ax.set_xticks([])
    ax.set_yticks([])
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(True)
        s.set_color("#cbd5e1")
    ax.legend(handles=handles, loc="lower left", fontsize=6.8, framealpha=0.92, frameon=True,
              facecolor="white", edgecolor="#e2e8f0")
    return _png(fig, width_mm)


def _timeline_charts(d: _Data, width_mm: float) -> Image | None:
    if not d.timeline:
        return None
    days = [p["day"] for p in d.timeline]
    demand = d.summary.get("total_demand_tpd", 0)
    supply = [max(0.0, demand - p["unmet_tpd"]) for p in d.timeline]
    base_tl = (d.baseline or {}).get("timeline") or []
    base_supply = [max(0.0, demand - p["unmet_tpd"]) for p in base_tl]

    fig, axes = plt.subplots(1, 3, figsize=(10.5, 2.9))
    ax = axes[0]
    ax.plot(days, [demand] * len(days), color=MUTED, lw=1, ls="--", label="Demand")
    if base_supply:
        ax.plot(days, base_supply, color="#94a3b8", lw=1.2, label="Supply, no disruption")
    ax.fill_between(days, supply, color=BLUE, alpha=0.12)
    ax.plot(days, supply, color=BLUE, lw=1.8, marker="o", ms=2.5, label="Supply, scenario")
    ax.set_title("Supply vs demand (t/day)")
    ax.set_ylim(0, max([demand, *supply, *base_supply, 1]) * 1.15)
    ax.legend(loc="lower left")

    ax = axes[1]
    people = [p["people_affected"] for p in d.timeline]
    ax.fill_between(days, people, color=RED, alpha=0.15)
    ax.plot(days, people, color=RED, lw=1.8, marker="o", ms=2.5)
    ax.set_title("People without food (after buffers)")
    if max(people, default=0) <= 0:
        ax.set_ylim(0, 1)
        ax.set_yticks([0])
        ax.text(0.5, 0.55, "Nobody runs out of food", transform=ax.transAxes, ha="center", fontsize=8,
                color=GREEN, fontweight="bold")
    else:
        ax.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True, nbins=5))
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}".replace(",", " ")))
        ax.set_ylim(bottom=0)

    ax = axes[2]
    buf = [p["buffer_reserve_pct"] for p in d.timeline]
    ax.plot(days, buf, color=GREEN, lw=1.8, marker="o", ms=2.5)
    ax.fill_between(days, buf, color=GREEN, alpha=0.12)
    ax.set_ylim(0, 105)
    ax.set_title("Local buffers left (% of start)")
    fail = d.summary.get("first_buffer_failure_day")
    if fail:
        for a in axes:
            a.axvline(fail, color=RED, lw=0.8, ls=":")
        axes[2].annotate(f"first buffer runs out: day {fail}", (fail, 8), fontsize=6.8, color=RED,
                         xytext=(4, 0), textcoords="offset points")
    for a in axes:
        a.set_xlabel("Day")
        a.set_xlim(min(days) - 0.3, max(days) + 0.3)
    fig.tight_layout(w_pad=2.2)
    return _png(fig, width_mm)


def _hbar(labels: list[str], values: list[float], title: str, color: str, width_mm: float,
          fmt=lambda v: f"{v:,.0f}".replace(",", " "), xlim: float | None = None) -> Image:
    labels = [lab if len(lab) <= 44 else lab[:42] + "…" for lab in labels]
    fig, ax = plt.subplots(figsize=(7.2, 0.32 * len(labels) + 0.8))
    y = range(len(labels))[::-1]
    ax.barh(list(y), values, color=color, height=0.62)
    ax.set_yticks(list(y), labels)
    ax.set_title(title, loc="left")
    ax.grid(axis="y", visible=False)
    top = xlim or (max(values) if values else 1) or 1
    ax.set_xlim(0, top * 1.18)
    for yi, v in zip(y, values):
        ax.text(v + top * 0.01, yi, fmt(v), va="center", fontsize=6.8, color=TEXT)
    return _png(fig, width_mm)


def _comparison_chart(rows: list[tuple[str, float, float]], width_mm: float) -> Image:
    fig, axes = plt.subplots(1, len(rows), figsize=(2.5 * len(rows), 2.3))
    for ax, (label, base, scen) in zip(axes, rows):
        bars = ax.bar(["No disruption", "Scenario"], [base, scen], color=["#94a3b8", BLUE], width=0.6)
        ax.set_title(label, fontsize=8)
        ax.grid(axis="x", visible=False)
        top = max(base, scen, 1e-9)
        ax.set_ylim(0, top * 1.25)
        for b, v in zip(bars, (base, scen)):
            ax.text(b.get_x() + b.get_width() / 2, v + top * 0.03, f"{v:,.1f}".replace(",", " ")
                    if v < 1000 else f"{v:,.0f}".replace(",", " "), ha="center", fontsize=7, color=INK)
        ax.tick_params(axis="x", labelsize=6.8)
    fig.tight_layout(w_pad=1.6)
    return _png(fig, width_mm)


def _dataset_chart(ch: dict, width_mm: float) -> Image | None:
    kind, data = ch.get("kind"), ch.get("data")
    if kind not in ("timeseries", "bar", "histogram") or not data:
        return None
    fig, ax = plt.subplots(figsize=(3.7, 2.35))
    unit = f" ({ch['unit']})" if ch.get("unit") else ""
    title = (ch.get("title") or "").replace("_", " ")
    if kind == "timeseries":
        xs = [str(x[0]) for x in data]
        ys = [x[1] for x in data]
        ax.plot(range(len(xs)), ys, color=BLUE, lw=1.6, marker="o", ms=2.4)
        ax.fill_between(range(len(xs)), ys, color=BLUE, alpha=0.1)
        step = max(1, len(xs) // 6)
        ax.set_xticks(range(0, len(xs), step), [xs[i] for i in range(0, len(xs), step)], rotation=0)
    elif kind == "bar":
        labs = [str(x[0]) if len(str(x[0])) <= 18 else str(x[0])[:16] + "…" for x in data][:10]
        vals = [x[1] for x in data][:10]
        y = list(range(len(labs)))[::-1]
        ax.barh(y, vals, color=BLUE, height=0.65)
        ax.set_yticks(y, labs, fontsize=6.4)
        ax.grid(axis="y", visible=False)
    else:
        bins, counts = data.get("bins", []), data.get("counts", [])
        if len(bins) < 2 or not counts:
            plt.close(fig)
            return None
        widths = [bins[i + 1] - bins[i] for i in range(len(counts))]
        ax.bar(bins[:-1], counts, width=widths, align="edge", color=BLUE, edgecolor="white", lw=0.6)
        ax.set_ylabel("records", fontsize=6.8)
    ax.set_title(title + unit, loc="left", fontsize=7.8)
    ax.tick_params(labelsize=6.4)
    return _png(fig, width_mm)


# ---------------------------------------------------------------- page furniture

class _NumberedCanvas(rl_canvas.Canvas):
    """Adds "Page x of y" once the page count is known."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self):  # noqa: N802 (reportlab API)
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            if self._pageNumber > 1:
                self.setFont("Body", 7.4)
                self.setFillColor(colors.HexColor(MUTED))
                self.drawRightString(PAGE_W - MARGIN, 10 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _header_footer(d: _Data):
    stamp = d.generated.strftime("%Y-%m-%d %H:%M UTC")

    def draw(c: rl_canvas.Canvas, _doc) -> None:
        c.saveState()
        # header: logo, report title, scenario
        logo_h = 6.2 * mm
        c.drawImage(str(LOGO), MARGIN, PAGE_H - 13 * mm, height=logo_h, width=logo_h * 757 / 120, mask="auto")
        c.setFont("Body-Bold", 7.6)
        c.setFillColor(colors.HexColor(INK))
        c.drawRightString(PAGE_W - MARGIN, PAGE_H - 9.6 * mm, "Scenario impact report")
        c.setFont("Body", 7.2)
        c.setFillColor(colors.HexColor(MUTED))
        name = d.name if len(d.name) <= 70 else d.name[:68] + "…"
        c.drawRightString(PAGE_W - MARGIN, PAGE_H - 13 * mm, name)
        c.setStrokeColor(colors.HexColor(BLUE))
        c.setLineWidth(1.2)
        c.line(MARGIN, PAGE_H - 15.5 * mm, PAGE_W - MARGIN, PAGE_H - 15.5 * mm)
        # footer
        c.setStrokeColor(colors.HexColor(LINE))
        c.setLineWidth(0.6)
        c.line(MARGIN, 14 * mm, PAGE_W - MARGIN, 14 * mm)
        c.setFont("Body", 7.2)
        c.setFillColor(colors.HexColor(MUTED))
        c.drawString(MARGIN, 10 * mm, f"FoodChainIQ · Generated {stamp} · Run {d.run.id}")
        c.restoreState()

    return draw


def _cover_page(d: _Data):
    def draw(c: rl_canvas.Canvas, _doc) -> None:
        c.saveState()
        # deep-blue band at the bottom of the cover
        c.setFillColor(colors.HexColor(INK))
        c.rect(0, 0, PAGE_W, 62 * mm, stroke=0, fill=1)
        c.setFillColor(colors.HexColor(BLUE))
        c.rect(0, 62 * mm, PAGE_W, 2.2 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Body-Bold", 11)
        c.drawString(MARGIN, 44 * mm, "FoodChainIQ")
        c.setFont("Body", 8.6)
        c.drawString(MARGIN, 38 * mm, "Data, visualisation and disruption simulation for regional food supply chains")
        c.setFillColor(colors.HexColor("#b9c8dc"))
        c.setFont("Body", 7.4)
        lines = [
            "This report was generated automatically from a simulation run. Figures depend on the data selected;",
            "datasets marked synthetic do not describe real infrastructure, companies or capacities.",
            "foodchainiq.se",
        ]
        for i, line in enumerate(lines):
            c.drawString(MARGIN, (26 - 5 * i) * mm, line)
        # logo
        logo_w = 92 * mm
        c.drawImage(str(LOGO), MARGIN, PAGE_H - 46 * mm, width=logo_w, height=logo_w * 120 / 757, mask="auto")
        c.restoreState()

    return draw


# ---------------------------------------------------------------- document

def _table(rows: list[list], widths: list[float], st: dict, header: bool = True, zebra: bool = True,
           align_right: tuple[int, ...] = ()) -> Table:
    data = []
    for i, r in enumerate(rows):
        style = st["cellb"] if header and i == 0 else st["cell"]
        data.append([c if isinstance(c, (Paragraph, Image, Table)) else Paragraph(_esc(c), style) for c in r])
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    cmds = [
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor(LINE)),
    ]
    if header:
        cmds += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9f1fa")),
                 ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(BLUE))]
    if zebra:
        for i in range(1 if header else 0, len(rows)):
            if i % 2 == 0:
                cmds.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f8fafd")))
    t.setStyle(TableStyle(cmds))
    for col in align_right:
        for row in t._cellvalues[1 if header else 0:]:
            if isinstance(row[col], Paragraph):
                row[col].style = ParagraphStyle("r", parent=row[col].style, alignment=2)
    return t


def _kpis(items: list[tuple[str, str, str, str]], st: dict, width: float) -> Table:
    """[(label, value, note, color)] as a row of cards."""
    cells = []
    for label, value, note, color in items:
        cells.append([
            Paragraph(_esc(label).upper(), ParagraphStyle("kl", parent=st["small"], fontName="Body-Bold",
                                                         fontSize=6.6, leading=8.6)),
            Paragraph(f'<font color="{color}">{_esc(value)}</font>',
                      ParagraphStyle("kv", parent=st["body"], fontName="Body-Bold", fontSize=17, leading=21,
                                     spaceAfter=0)),
            Paragraph(_esc(note), ParagraphStyle("kn", parent=st["small"], fontSize=7, leading=9)),
        ])
    w = width / len(items)
    inner = [Table([[c[0]], [c[1]], [c[2]]], colWidths=[w - 8], style=TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 1), ("BOTTOMPADDING", (0, 0), (-1, -1), 1)])) for c in cells]
    t = Table([inner], colWidths=[w] * len(items))
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(PALE)),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor(LINE)),
        ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.white),
        ("LINEABOVE", (0, 0), (-1, 0), 2, colors.HexColor(BLUE)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    return t


def _bullets(lines: list[str], st: dict) -> list[Paragraph]:
    return [Paragraph(line, st["bullet"], bulletText="•") for line in lines]


def _section(story: list, number: int, title: str, kicker: str, st: dict, new_page: bool = True) -> None:
    if new_page:
        story.append(PageBreak())
    story.append(Paragraph(f"SECTION {number}" + (f" · {kicker.upper()}" if kicker else ""), st["kicker"]))
    story.append(Paragraph(_esc(title), st["h1"]))
    story.append(Spacer(1, 3))


def build_report(db: Session, user: User, run: SimulationRun) -> bytes:
    _fonts()
    st = _styles()
    d = _Data(db, user, run)
    s = d.summary
    demand = s.get("total_demand_tpd", 0) or 0
    base_s = (d.baseline or {}).get("region_summary") or {}

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN, topMargin=22 * mm,
                          bottomMargin=20 * mm, title=f"FoodChainIQ scenario report: {d.name}",
                          author="FoodChainIQ", subject="Supply chain disruption simulation",
                          creator="FoodChainIQ")
    body_frame = Frame(MARGIN, 18 * mm, CONTENT_W, PAGE_H - 18 * mm - 21 * mm, id="body",
                       leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    cover_frame = Frame(MARGIN, 70 * mm, CONTENT_W, PAGE_H - 70 * mm - 52 * mm, id="cover",
                        leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([
        PageTemplate(id="cover", frames=[cover_frame], onPage=_cover_page(d)),
        PageTemplate(id="body", frames=[body_frame], onPage=_header_footer(d)),
    ])

    story: list = []
    ds_titles = [ds.title for ds, _, _ in d.datasets] + d.missing
    data_label = ", ".join(ds_titles) if ds_titles else "Built-in synthetic baseline network"

    # ---------------------------------------------------------------- cover
    story.append(Paragraph("SIMULATION REPORT", ParagraphStyle("ck", parent=st["kicker"], fontSize=9)))
    story.append(Paragraph("Scenario impact report", ParagraphStyle(
        "ct", parent=st["h1"], fontSize=30, leading=36, spaceAfter=6)))
    story.append(Paragraph(_esc(d.name), ParagraphStyle(
        "cs", parent=st["h1"], fontName="Body", fontSize=17, leading=22, textColor=colors.HexColor(BLUE),
        spaceAfter=14)))
    meta_rows = [
        ["Generated", d.generated.strftime("%d %B %Y, %H:%M UTC")],
        ["Prepared for", f"{user.display_name}" + (f" · {user.organization}" if user.organization else "")],
        ["Data", data_label],
        ["Simulated period", f"{d.days} days from the onset of the disruption"],
        ["Run", f"{run.id} · run on {run.created_at.strftime('%d %B %Y, %H:%M UTC')}"],
    ]
    if d.net is not None:
        meta_rows.append(["Network", f"{len(d.net.nodes)} sites · {len(d.net.edges)} routes · "
                                     f"{_n(demand, 1)} t/day demand"])
    story.append(_table(meta_rows, [36 * mm, CONTENT_W - 36 * mm], st, header=False, zebra=False))
    story.append(Spacer(1, 14))
    story.append(_kpis([
        ("Demand met", _pct(s.get("pct_demand_met")), "at the end of the period",
         GREEN if (s.get("pct_demand_met") or 0) >= 99 else RED),
        ("Peak people without food", _n(d.peak_people), "after local buffers", RED if d.peak_people else GREEN),
        ("Shortfall", f"{_n(s.get('total_unmet_tpd'), 1)} t", f"per day, of {_n(demand, 1)} t", INK),
        ("Buffers run out", f"day {s['first_buffer_failure_day']}" if s.get("first_buffer_failure_day") else "never",
         "first demand point", RED if s.get("first_buffer_failure_day") else GREEN),
    ], st, CONTENT_W))
    story.append(NextPageTemplate("body"))

    # ---------------------------------------------------------------- contents
    story.append(PageBreak())
    story.append(Paragraph("Contents", st["h1"]))
    toc = [("1", "Executive summary", "Key results and findings"),
           ("2", "Scenario", "What was disrupted, and for how long"),
           ("3", "Data basis", "Datasets, the network built from them, and their charts"),
           ("4", "Network map", "Sites and routes on the real road network"),
           ("5", "Results", "Impact map, day-by-day development, most affected places and routes"),
           ("6", "Comparisons", "Against an undisrupted baseline and other runs on the same data"),
           ("7", "Method and assumptions", "How the simulation works and how to read the numbers")]
    story.append(_table([["", "Section", "Contents"]] + [list(r) for r in toc],
                        [10 * mm, 52 * mm, CONTENT_W - 62 * mm], st))
    story.append(Spacer(1, 10))
    story.append(Paragraph(
        "All quantities are tonnes of food per day (t/day) unless stated otherwise. \"Demand met\" is the share of "
        "daily demand the network can deliver at the end of the simulated period. \"People without food\" counts "
        "people in places whose local buffers (shop stock and household supplies) have run out.", st["small"]))

    # ---------------------------------------------------------------- 1 executive summary
    _section(story, 1, "Executive summary", "", st, new_page=True)
    pct = s.get("pct_demand_met") or 0
    unmet = s.get("total_unmet_tpd") or 0
    fail = s.get("first_buffer_failure_day")
    paras = [
        f"The scenario <b>{_esc(d.name)}</b> was simulated over <b>{d.days} days</b> on "
        f"{'a network built only from the selected data' if d.standalone else 'the network'} of "
        f"{len(d.net.nodes) if d.net else '–'} sites and {len(d.net.edges) if d.net else '–'} routes, "
        f"with a total demand of <b>{_n(demand, 1)} t/day</b>.",
    ]
    if unmet <= 0.05:
        paras.append("The network absorbs the disruption: <b>all demand is met</b> throughout the period by "
                     "rerouting and drawing on stock.")
    else:
        paras.append(
            f"At the end of the period the network delivers <b>{_pct(pct)}</b> of demand, a shortfall of "
            f"<b>{_n(unmet, 1)} t/day</b>. " + (
                f"Local buffers bridge the gap at first, but the first demand point runs out on <b>day {fail}</b>, "
                f"and at the peak <b>{_n(d.peak_people)} people</b> are without sufficient food."
                if fail else "Local buffers (shop stock and household supplies) cover the shortfall for the whole "
                             "period, so nobody runs out within it, but the buffers are being drawn down."))
    if s.get("worst_area"):
        paras.append(f"The worst affected place is <b>{_esc(s['worst_area'])}</b>.")
    if base_s:
        paras.append(f"For comparison, the same network without disruption meets "
                     f"<b>{_pct(base_s.get('pct_demand_met'))}</b> of demand.")
    for p in paras:
        story.append(Paragraph(p, st["body"]))
    story.append(Spacer(1, 6))
    story.append(_kpis([
        ("Demand met", _pct(pct), f"no disruption: {_pct(base_s.get('pct_demand_met'))}" if base_s else "",
         GREEN if pct >= 99 else RED),
        ("Shortfall", f"{_n(unmet, 1)} t/d", f"of {_n(demand, 1)} t/day", INK),
        ("In under-supplied areas", _n(s.get("people_affected")), "people", INK),
        ("Peak without food", _n(d.peak_people), "people, after buffers", RED if d.peak_people else GREEN),
        ("Buffers left at end", _pct(d.end_buffer, 0), "regional local stock", INK),
    ], st, CONTENT_W))
    story.append(Paragraph("Key findings", st["h2"]))
    findings = []
    nodes = [n for n in d.result.get("nodes", []) if n["type"] == "demand"]
    by_sev: dict[str, int] = {}
    for n in nodes:
        by_sev[n["severity"]] = by_sev.get(n["severity"], 0) + 1
    hit = sum(v for k, v in by_sev.items() if k != "none")
    findings.append(f"{hit} of {len(nodes)} demand points have a shortfall at the end of the period"
                    + (f" ({', '.join(f'{v} {SEVERITY_LABEL[k].lower()}' for k, v in by_sev.items() if k != 'none')})."
                       if hit else "."))
    closed = [e for e in d.result.get("edges", []) if e.get("closed")]
    sat = [e for e in d.result.get("edges", []) if e.get("saturated") and not e.get("closed")]
    findings.append(f"{len(closed)} route(s) closed; {len(sat)} other route(s) run at full capacity as traffic "
                    "is rerouted.")
    if s.get("first_shortfall_day"):
        findings.append(f"Supply first falls short of demand on day {s['first_shortfall_day']}.")
    if fail:
        findings.append(f"Local buffers run out first on day {fail}: that is the time available to restore "
                        "supply before people are affected.")
    else:
        findings.append(f"No demand point runs out of buffer stock within the {d.days} days; regional buffers end "
                        f"at {_pct(d.end_buffer, 0)} of their starting level.")
    if d.others:
        best = max(d.others, key=lambda r: (r.result.get("region_summary") or {}).get("pct_demand_met", 0))
        findings.append(f"Compared with your {len(d.others)} other run(s) on the same data, see section 6 "
                        f"(highest demand met there: {_pct((best.result.get('region_summary') or {}).get('pct_demand_met'))}).")
    story += _bullets([_esc(f) for f in findings], st)

    # ---------------------------------------------------------------- 2 scenario
    _section(story, 2, "Scenario", "what was disrupted", st)
    story.append(Paragraph(f"<b>{_esc(d.name)}</b> · {d.days} days", st["body"]))
    if d.description:
        story.append(Paragraph(_esc(d.description), st["body"]))
    rows = _disruption_rows(d)
    if rows:
        story.append(_table([["Disruption", "Affects", "Severity"]] + [list(r) for r in rows],
                            [32 * mm, CONTENT_W - 32 * mm - 42 * mm, 42 * mm], st))
    else:
        story.append(Paragraph("No disruptions: this run shows the network's normal operation.", st["body"]))
    story.append(Paragraph(
        "Capacity values are what remains during the disruption (0% = completely out of service). Disruptions "
        "last for the whole simulated period.", st["caption"]))

    # ---------------------------------------------------------------- 3 data basis
    _section(story, 3, "Data basis", "datasets and network", st)
    if not d.datasets and not d.missing:
        story.append(Paragraph("The run used the platform's built-in synthetic baseline network for Östergötland. "
                               "It is invented for demonstration and does not describe real infrastructure.",
                               st["body"]))
    if d.missing:
        story.append(Paragraph(f"Not available to you any more and left out of this section: "
                               f"{_esc(', '.join(d.missing))}.", st["small"]))
    for ds, version, vrow in d.datasets:
        meta = vrow.meta or {}
        summ = vrow.summary or {}
        story.append(Paragraph(_esc(ds.title), st["h2"]))
        story.append(Paragraph(_esc(meta.get("description", "")), st["body"]))
        temporal = meta.get("temporal") or {}
        span = " – ".join(x for x in (temporal.get("start"), temporal.get("end")) if x) or "–"
        src = meta.get("source") or {}
        info = [
            ["Category", ds.category, "Version", str(version)],
            ["Records", _n(summ.get("record_count")), "With location", _n(summ.get("features_with_geometry"))],
            ["Period", span, "Licence", meta.get("license", "–")],
            ["Owner", ds.owner.display_name if ds.owner else "–", "Source",
             (src.get("organization") or src.get("name") or "–") if isinstance(src, dict) else str(src)],
        ]
        t = _table(info, [26 * mm, CONTENT_W / 2 - 26 * mm, 26 * mm, CONTENT_W / 2 - 26 * mm], st,
                   header=False)
        story.append(t)
        files = meta.get("files") or []
        if files:
            story.append(Paragraph("Files", st["h3"]))
            story.append(_table([["File", "Format", "Contents"]] +
                                [[f["name"], f.get("format", ""), f.get("description", "")] for f in files],
                                [52 * mm, 16 * mm, CONTENT_W - 68 * mm], st))

    if d.net is not None:
        story.append(CondPageBreak(70 * mm))
        story.append(Paragraph("The simulated network", st["h2"]))
        rows = [["Site type", "Count", "Supply / capacity (t/day)", "Demand (t/day)", "Population"]]
        for t in ("farm", "import", "processing", "storage", "demand", "energy"):
            ns = d.net.of_type(t)
            if not ns:
                continue
            sup = sum(n.base_supply for n in ns) if t in ("farm", "import") else sum(n.capacity_tpd for n in ns)
            rows.append([NODE_LABEL[t], len(ns), _n(sup, 1) if sup else "–",
                         _n(sum(n.demand_tpd for n in ns), 1) if t == "demand" else "–",
                         _n(sum(n.population for n in ns)) if t == "demand" else "–"])
        rows.append(["Routes", len(d.net.edges), _n(sum(e.capacity_tpd for e in d.net.edges), 1), "–", "–"])
        story.append(_table(rows, [46 * mm, 18 * mm, 42 * mm, 32 * mm, CONTENT_W - 138 * mm], st,
                            align_right=(1, 2, 3, 4)))
        if d.ctx.get("inputs"):
            inputs_block = [Paragraph("Where the simulation inputs come from", st["h3"])]
            title = {ds.id: ds.title for ds, _, _ in d.datasets}
            irows = [["Input", "Source", "Added / replaced"]]
            for role, info in d.ctx["inputs"].items():
                if info.get("source") == "dataset":
                    irows.append([role.capitalize(), title.get(info.get("dataset_id"), info.get("dataset_id")),
                                  f"{info.get('nodes_added', 0) + info.get('edges_added', 0)} added, "
                                  f"{info.get('nodes_replaced', 0) + info.get('edges_replaced', 0)} replaced"])
                else:
                    irows.append([role.capitalize(), "not provided" if info.get("source") == "none"
                                  else "built-in baseline", "–"])
            inputs_block.append(_table(irows, [30 * mm, CONTENT_W - 75 * mm, 45 * mm], st))
            if d.ctx.get("road_paths"):
                inputs_block.append(Paragraph(f"{d.ctx['road_paths']} routes follow the real road network "
                                              "(road paths supplied with the data).", st["small"]))
            story.append(KeepTogether(inputs_block))

    # dataset charts (as in the Visualization window)
    charts = []
    for ds, _, vrow in d.datasets:
        for ch in (vrow.summary or {}).get("charts", []):
            img = _dataset_chart(ch, (CONTENT_W / mm - 6) / 2)
            if img is not None:
                charts.append((ds.title, ch, img))
    if charts:
        story.append(PageBreak())
        story.append(Paragraph("Data visualisations", st["h2"]))
        story.append(Paragraph("The charts profiled from each data file, as shown in the Visualization window.",
                               st["small"]))
        cell_w = CONTENT_W / 2
        for i in range(0, len(charts), 2):
            pair = charts[i:i + 2]
            cells = []
            for title, ch, img in pair:
                cells.append([img, Paragraph(f"{_esc(ch.get('file', ''))} · {_esc(title)}", st["caption"])])
            while len(cells) < 2:
                cells.append(["", ""])
            row = Table([[c[0] for c in cells], [c[1] for c in cells]], colWidths=[cell_w, cell_w])
            row.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                     ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                                     ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
            story.append(KeepTogether(row))

    # ---------------------------------------------------------------- 4 network map
    _section(story, 4, "Network map", "sites and routes", st)
    m = _map(d, "network", CONTENT_W / mm)
    if m is not None:
        story.append(m)
        outside = [n for n in d.net.nodes if not (14.1 <= n.coords[0] <= 17.9 and 57.6 <= n.coords[1] <= 59.0)]
        story.append(Paragraph(
            "Sites in the county with every route the simulation can use. Routes with a real road path are drawn "
            "along the roads, wider for bigger roads (E-roads widest)." +
            (f" {len(outside)} site(s) outside the county (e.g. {_esc(outside[0].name)}) are off the map but "
             "included in the simulation." if outside else ""), st["caption"]))
    else:
        story.append(Paragraph("The network could not be rebuilt for this run (its data is no longer available).",
                               st["body"]))

    # ---------------------------------------------------------------- 5 results
    _section(story, 5, "Results", "impact of the scenario", st)
    m = _map(d, "impact", CONTENT_W / mm)
    if m is not None:
        story.append(m)
        story.append(Paragraph("Demand points coloured by their shortfall at the end of the period; circle size "
                               "follows the population served.", st["caption"]))
    tl = _timeline_charts(d, CONTENT_W / mm)
    if tl is not None:
        story.append(KeepTogether([Paragraph("Day by day", st["h2"]), tl, Paragraph(
            "Left: deliverable supply against demand, with the undisrupted network for reference. Middle: people "
            "in places whose local buffers have run out. Right: local buffer stock left in the region.",
            st["caption"])]))
        trows = [["Day", "Supply (t/day)", "Shortfall (t/day)", "People without food", "Buffers left"]]
        for p in d.timeline:
            trows.append([p["day"], _n(max(0, demand - p["unmet_tpd"]), 1), _n(p["unmet_tpd"], 1),
                          _n(p["people_affected"]), _pct(p["buffer_reserve_pct"], 0)])
        story.append(_table(trows, [16 * mm, 38 * mm, 38 * mm, 40 * mm, CONTENT_W - 132 * mm], st,
                            align_right=(0, 1, 2, 3, 4)))

    affected = sorted(nodes, key=lambda n: (-n.get("people_affected", 0), -n.get("unmet_fraction", 0)))
    affected = [n for n in affected if n.get("unmet_fraction", 0) > 0.001 or n.get("people_affected", 0) > 0]
    story.append(CondPageBreak(80 * mm))
    story.append(Paragraph("Most affected places", st["h2"]))
    if affected:
        top = affected[:15]
        story.append(_hbar([n["name"] for n in top], [100 * n["unmet_fraction"] for n in top],
                           "Share of demand not met (%)", RED, CONTENT_W / mm, fmt=lambda v: f"{v:.0f}%",
                           xlim=100))
        rows = [["Place", "Population", "Demand (t/day)", "Met", "People in shortfall", "Buffer left (days)",
                 "Status"]]
        for n in affected[:25]:
            rows.append([n["name"], _n(n.get("population")), _n(n.get("demand_tpd"), 2),
                         _pct(100 * (1 - n.get("unmet_fraction", 0)), 0), _n(n.get("people_affected")),
                         _n(n.get("buffer_days_remaining"), 1), SEVERITY_LABEL.get(n["severity"], n["severity"])])
        story.append(_table(rows, [44 * mm, 20 * mm, 22 * mm, 13 * mm, 22 * mm, 24 * mm, CONTENT_W - 145 * mm],
                            st, align_right=(1, 2, 3, 4, 5)))
        if len(affected) > 25:
            story.append(Paragraph(f"…and {len(affected) - 25} more places with a smaller shortfall.", st["small"]))
    else:
        story.append(Paragraph("No place has a shortfall at the end of the period.", st["body"]))

    edges = d.result.get("edges", [])
    busy = sorted((e for e in edges if not e.get("closed") and e.get("utilization", 0) >= 0.9),
                  key=lambda e: -e.get("utilization", 0))[:15]
    story.append(CondPageBreak(60 * mm))
    story.append(Paragraph("Routes under pressure", st["h2"]))
    story.append(Paragraph("Closed routes, and open routes using 90% or more of their capacity at the end of "
                           "the period (where rerouted traffic piles up).", st["small"]))
    rows = [["Route", "Flow (t/day)", "Capacity (t/day)", "Use", "Status"]]
    for e in closed:
        rows.append([d.edge_label(e["id"]), "0", _n(e.get("capacity_tpd"), 1), "–", "Closed"])
    for e in busy:
        rows.append([d.edge_label(e["id"]), _n(e.get("flow_tpd"), 1), _n(e.get("capacity_tpd"), 1),
                     _pct(100 * e.get("utilization", 0), 0), "At capacity" if e.get("saturated") else "Open"])
    if len(rows) > 1:
        story.append(_table(rows, [CONTENT_W - 92 * mm, 22 * mm, 26 * mm, 16 * mm, 28 * mm], st,
                            align_right=(1, 2, 3)))
    else:
        story.append(Paragraph("No route is closed or close to its capacity.", st["body"]))

    # ---------------------------------------------------------------- 6 comparisons
    _section(story, 6, "Comparisons", "baseline and other runs", st)
    if base_s:
        story.append(Paragraph("Against the undisrupted network", st["h2"]))
        story.append(Paragraph("The same network and period simulated without any disruption.", st["body"]))
        base_tl = d.baseline.get("timeline") or []
        base_peak = max((p["people_affected"] for p in base_tl), default=0)
        base_end = base_tl[-1]["buffer_reserve_pct"] if base_tl else None

        def diff(a, b, digits=1, suffix=""):
            if a is None or b is None:
                return "–"
            v = b - a
            return ("+" if v > 0 else "") + (f"{v:,.{digits}f}".replace(",", " ") if digits else
                                             f"{round(v):,}".replace(",", " ")) + suffix

        rows = [["Indicator", "No disruption", "This scenario", "Difference"],
                ["Demand met", _pct(base_s.get("pct_demand_met")), _pct(pct),
                 diff(base_s.get("pct_demand_met"), pct, 1, " pp")],
                ["Shortfall (t/day)", _n(base_s.get("total_unmet_tpd"), 1), _n(unmet, 1),
                 diff(base_s.get("total_unmet_tpd"), unmet)],
                ["People in under-supplied areas", _n(base_s.get("people_affected")), _n(s.get("people_affected")),
                 diff(base_s.get("people_affected"), s.get("people_affected"), 0)],
                ["Peak people without food", _n(base_peak), _n(d.peak_people), diff(base_peak, d.peak_people, 0)],
                ["Buffers left at end", _pct(base_end, 0), _pct(d.end_buffer, 0),
                 diff(base_end, d.end_buffer, 0, " pp")],
                ["First buffer runs out", f"day {base_s['first_buffer_failure_day']}"
                 if base_s.get("first_buffer_failure_day") else "never",
                 f"day {fail}" if fail else "never", ""]]
        story.append(_table(rows, [62 * mm, 36 * mm, 36 * mm, CONTENT_W - 134 * mm], st, align_right=(1, 2, 3)))
        story.append(Spacer(1, 6))
        story.append(_comparison_chart([
            ("Demand met (%)", base_s.get("pct_demand_met") or 0, pct),
            ("Shortfall (t/day)", base_s.get("total_unmet_tpd") or 0, unmet),
            ("Peak people without food", base_peak, d.peak_people),
            ("Buffers left at end (%)", base_end or 0, d.end_buffer or 0),
        ], CONTENT_W / mm))

    story.append(CondPageBreak(70 * mm))
    story.append(Paragraph("Against your other runs on the same data", st["h2"]))
    if d.others:
        runs = [(d.name + " (this report)", d.result)] + [
            ((r.scenario or {}).get("name") or (r.result or {}).get("scenario_name") or r.id, r.result)
            for r in d.others]
        rows = [["Scenario", "Days", "Demand met", "Shortfall (t/day)", "Peak without food", "Worst place"]]
        for nm, res in runs:
            rs = res.get("region_summary") or {}
            peak = max((p.get("people_affected", 0) for p in res.get("timeline") or []), default=0)
            rows.append([nm, res.get("duration_days"), _pct(rs.get("pct_demand_met")),
                         _n(rs.get("total_unmet_tpd"), 1), _n(peak), rs.get("worst_area") or "–"])
        story.append(_table(rows, [56 * mm, 12 * mm, 22 * mm, 26 * mm, 26 * mm, CONTENT_W - 142 * mm], st,
                            align_right=(1, 2, 3, 4)))
        story.append(Spacer(1, 6))
        story.append(_hbar([nm for nm, _ in runs],
                           [(res.get("region_summary") or {}).get("pct_demand_met", 0) for _, res in runs],
                           "Demand met at the end of the period (%)", BLUE, CONTENT_W / mm,
                           fmt=lambda v: f"{v:.1f}%", xlim=100))
    else:
        story.append(Paragraph("You have no other runs on the same data yet. Run more scenarios on this selection "
                               "and they appear here side by side.", st["body"]))

    # ---------------------------------------------------------------- 7 method
    _section(story, 7, "Method and assumptions", "how to read this report", st)
    story += _bullets([
        "The network is a graph of sites (production, processing, storage, demand points, energy) and routes "
        "with daily capacities. Each simulated day, a minimum-cost flow moves food from supply to demand within "
        "those capacities, preferring shorter routes.",
        "Disruptions reduce capacities for the whole period: a closed route or site carries nothing (or what its "
        "remaining capacity allows), a power outage limits every site that depends on that substation to its "
        "backup level, and production or fuel shocks scale all production or road transport.",
        "Processing and storage sites release their stock when supply falls short. Demand points then draw on "
        "local buffers (shop stock and household supplies, in days of demand). People count as without food "
        "once their place's buffer is empty.",
        "Severity bands by share of demand not met: below 2% supplied, up to 15% at risk, up to 40% moderate, "
        "up to 70% severe, above that critical.",
        "The model is deliberately simple: no price effects, no changes in behaviour beyond rerouting, and no "
        "recovery within the period. Treat results as a comparison between scenarios, not a forecast.",
        "Data quality limits every result. Datasets marked synthetic are invented for demonstration; check "
        "each dataset's description and licence in section 3 before relying on figures.",
    ], st)
    story.append(Spacer(1, 8))
    story.append(Paragraph(_esc((d.net.meta.get("_disclaimer") if d.net else None) or
                                ("Network built only from the selected dataset(s)." if d.standalone else "")),
                           st["small"]))
    story.append(Paragraph(f"Report generated by FoodChainIQ on {d.generated.strftime('%d %B %Y at %H:%M UTC')} "
                           f"for {_esc(user.display_name)}. Run {run.id}.", st["small"]))

    doc.build(story, canvasmaker=_NumberedCanvas)
    return buf.getvalue()


def report_filename(run: SimulationRun) -> str:
    name = ((run.result or {}).get("scenario_name") or "scenario").lower()
    slug = "".join(ch if ch.isascii() and ch.isalnum() else "-" for ch in name)
    slug = "-".join(p for p in slug.split("-") if p)[:50] or "scenario"
    return f"foodchainiq-report-{slug}-{datetime.now(timezone.utc).strftime('%Y%m%d')}.pdf"
