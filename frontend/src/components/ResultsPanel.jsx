import { useEffect, useMemo, useState } from 'react';
import { Badge, Button, Progress } from './ui.jsx';
import {
  IconChevronsRight,
  IconChart,
  IconGrid,
  IconFlow,
  IconCompare,
  IconDownload,
} from './icons.jsx';
import {
  LineChart,
  StackedBars,
  Sankey,
  Radar,
  Histogram,
} from './charts.jsx';
import { COMMODITY_LEGEND } from '../data/workspaceMock.js';
import { downloadReport, getRun, listRuns, rateRun } from '../api/client.js';
import { SEVERITY_COLOR, SEVERITY_LABEL } from '../scenario/severity.js';
import { formatClock, townAt } from '../scenario/playback.js';

function Kpi({ k, v, unit, delta, dir }) {
  return (
    <div className="kpi">
      <div className="k">{k}</div>
      <div className="v">
        {v}
        {unit && <small>{unit}</small>}
      </div>
      {delta && <div className={`d ${dir || ''}`}>{delta}</div>}
    </div>
  );
}

function ChartBox({ title, meta, children, legend }) {
  return (
    <div className="chartbox">
      <div className="ct">
        <b>{title}</b>
        {meta && <span className="mono">{meta}</span>}
      </div>
      {children}
      {legend && (
        <div className="legend-inline">
          {legend.map(([label, color]) => (
            <div key={label}>
              <i style={{ background: color }} />
              {label}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Sample() {
  return <Badge variant="warn" style={{ marginLeft: 'auto' }}>sample</Badge>;
}

/* ---------------- rating a run (dataset feedback score, #33) ---------------- */
const RATINGS = [
  ['up', '😊', 'Good result (+2 for each dataset used)'],
  ['meh', '🤨', 'So-so result (−0.5 for each dataset used)'],
  ['down', '😞', 'Poor result (−2 for each dataset used)'],
];

/** Three toggle buttons. Clicking the active one removes the rating. */
function RateRun({ runId, initial = null, small = false }) {
  const [rating, setRating] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  useEffect(() => setRating(initial), [runId, initial]);

  const choose = async (value) => {
    const next = rating === value ? null : value;
    setBusy(true);
    setError(null);
    try {
      const r = await rateRun(runId, next);
      setRating(r.feedback);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className={`rate-run${small ? ' small' : ''}`} role="group" aria-label="Rate this result">
      {RATINGS.map(([value, glyph, title]) => (
        <button
          key={value}
          type="button"
          className={`rate-btn${rating === value ? ' on' : ''}`}
          title={title}
          aria-pressed={rating === value}
          disabled={busy}
          onClick={() => choose(value)}
        >
          {glyph}
        </button>
      ))}
      {error && <span className="rate-error" title={error}>!</span>}
    </span>
  );
}

/* ---------------- results (a completed run) ---------------- */
function Results({ result, frame }) {
  const s = result.region_summary;
  const now = frame?.region;
  const demand = useMemo(
    () =>
      (result.nodes ?? [])
        .filter((n) => n.type === 'demand')
        .map((n) => {
          const t = townAt(frame, n);
          return {
            name: n.name,
            population: n.population,
            people: t.people_affected,
            buffer: t.buffer_days,
            severity: t.severity,
            suff: 1 - (n.unmet_fraction ?? 0),
          };
        })
        .sort((a, b) => b.people - a.people || a.buffer - b.buffer || a.suff - b.suff),
    [result, frame]
  );

  // Daily series with a day-0 point, so the chart x-axis is "days since the shock".
  const supply = [s.total_demand_tpd - (result.timeline[0]?.unmet_tpd ?? 0), ...result.timeline.map((t) => Math.max(0, s.total_demand_tpd - t.unmet_tpd))];
  const demandLine = supply.map(() => s.total_demand_tpd);
  const people = [0, ...result.timeline.map((t) => t.people_affected)];
  const buffer = [100, ...result.timeline.map((t) => t.buffer_reserve_pct)];
  const cursor = frame ? frame.t : null;
  const when = frame ? formatClock(frame.hour, frame.end).label : `day ${result.duration_days}`;

  return (
    <>
      <div className="rsection">
        <div className="rhead">
          <h4>Scenario impact</h4>
          <div className="spacer" />
          <span className="meta mono">{frame && !frame.atEnd ? `at ${when}` : 'end of run'}</span>
        </div>
        <div className="kpis">
          <Kpi
            k="Demand met"
            v={(now?.pct_demand_met ?? s.pct_demand_met).toFixed(1)}
            unit="%"
            delta={`▼ ${(100 - (now?.pct_demand_met ?? s.pct_demand_met)).toFixed(1)} pp from supply`}
            dir="down"
          />
          <Kpi
            k="Without food now"
            v={(now?.people_affected ?? 0).toLocaleString('sv-SE')}
            delta={frame?.worst ? `worst: ${frame.worst.name}` : `end: ${s.people_affected.toLocaleString('sv-SE')} at risk`}
            dir={now?.people_affected ? 'down' : 'up'}
          />
          <Kpi
            k="Buffers left"
            v={Math.round(now?.buffer_reserve_pct ?? 100)}
            unit="%"
            delta={s.first_buffer_failure_day ? `towns run out from d${s.first_buffer_failure_day}` : 'buffers hold'}
            dir={s.first_buffer_failure_day ? 'down' : 'up'}
          />
          <Kpi
            k="Shortfall"
            v={(now?.unmet_tpd ?? s.total_unmet_tpd).toFixed(1)}
            unit="t/day"
            delta={`of ${s.total_demand_tpd} t/day`}
            dir="down"
          />
        </div>
        {result.run_id && result.inputs?.datasets?.length > 0 && (
          <div className="rate-row">
            <span>
              How useful was this result?
              <small>Your rating counts for the {result.inputs.datasets.length} dataset(s) used.</small>
            </span>
            <RateRun runId={result.run_id} />
          </div>
        )}
      </div>

      <div className="rsection">
        <ChartBox
          title="Supply vs demand"
          meta="t / day"
          legend={[
            ['Scenario supply', '#1e4e6e'],
            ['Demand', '#a1a1aa'],
          ]}
        >
          <LineChart
            shock={null}
            cursor={cursor}
            series={[
              { d: supply, c: '#1e4e6e', band: true },
              { d: demandLine, c: '#a1a1aa', w: 1.4, dash: '4 3' },
            ]}
          />
        </ChartBox>
      </div>

      <div className="rsection">
        <ChartBox
          title="People affected over time"
          meta={frame ? `${(now?.people_affected ?? 0).toLocaleString('sv-SE')} now · ${when}` : `${result.duration_days} days`}
          legend={[
            ['People without food', '#e7000b'],
            ['Regional buffer left', '#a1a1aa'],
          ]}
        >
          <LineChart
            shock={null}
            cursor={cursor}
            series={[
              { d: people, c: '#e7000b', band: true },
              { d: buffer, c: '#a1a1aa', w: 1.4, dash: '4 3' },
            ]}
          />
        </ChartBox>
      </div>

      <div className="rsection">
        <ChartBox title="Throughput by commodity" meta="monthly · sample" legend={COMMODITY_LEGEND}>
          <StackedBars />
        </ChartBox>
      </div>

      <div className="rsection">
        <ChartBox
          title="Regional food flow"
          meta="annual · sample"
          legend={[['Farms → Processing → DC → Retail · width = volume', 'transparent']]}
        >
          <Sankey />
        </ChartBox>
      </div>

      <div className="rsection">
        <div className="rhead">
          <h4>Uncertainty</h4>
          <div className="spacer" />
          <Badge variant="warn">sample · 200 draws</Badge>
        </div>
        <ChartBox
          title="Unmet demand distribution"
          meta="P5 4.1 · P50 8.4 · P95 15.2"
          legend={[['Draws breaching 12% threshold', '#e7000b']]}
        >
          <Histogram />
        </ChartBox>
      </div>

      <div className="rsection">
        <div className="rhead">
          <h4>Network resilience</h4>
          <div className="spacer" />
          <Badge variant="warn">sample</Badge>
        </div>
        <ChartBox
          title="Structural metrics"
          meta="scenario vs baseline"
          legend={[
            ['Scenario', '#1e4e6e'],
            ['Baseline', '#a1a1aa'],
          ]}
        >
          <Radar />
        </ChartBox>
      </div>

      <div className="rsection">
        <div className="rhead">
          <h4>Most affected</h4>
          <div className="spacer" />
          <span className="meta mono">{frame && !frame.atEnd ? `at ${when}` : 'end of run'}</span>
        </div>
        <table className="rank">
          <thead>
            <tr>
              <th>Demand point</th>
              <th className="num">Without food</th>
              <th className="num">Buffer left</th>
            </tr>
          </thead>
          <tbody>
            {demand.slice(0, 8).map((d) => (
              <tr key={d.name}>
                <td>
                  <span
                    className="sev-dot"
                    title={SEVERITY_LABEL[d.severity]}
                    style={{ background: SEVERITY_COLOR[d.severity] }}
                  />
                  {d.name}
                </td>
                <td className="num mono" style={{ color: d.people > 0 ? '#b91c1c' : 'inherit' }}>
                  {d.people.toLocaleString('sv-SE')}
                </td>
                <td className="num" style={{ width: 90 }}>
                  <span className="mono">{d.buffer.toFixed(1)} d</span>
                  <div className="minibar">
                    <i
                      style={{
                        width: `${Math.min(100, (d.buffer / 7) * 100)}%`,
                        background: d.buffer < 1 ? '#e7000b' : d.buffer < 3 ? '#f59e0b' : '#1e4e6e',
                      }}
                    />
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

/* ---------------- compare A/B ---------------- */
const sameData = (a, b) =>
  JSON.stringify((a?.datasets ?? []).map((d) => d.id).sort()) ===
  JSON.stringify((b?.datasets ?? []).map((d) => d.id).sort());

function runFigures(r) {
  const s = r?.region_summary ?? {};
  const tl = r?.timeline ?? [];
  return {
    met: s.pct_demand_met ?? null,
    unmet: s.total_unmet_tpd ?? null,
    areas: s.people_affected ?? null,
    peak: tl.length ? Math.max(...tl.map((p) => p.people_affected)) : null,
    buffers: tl.length ? tl[tl.length - 1].buffer_reserve_pct : null,
    fail: s.first_buffer_failure_day ?? null,
    worst: s.worst_area ?? '–',
  };
}

const fmtN = (v, d = 0) => (v == null ? '–' : Number(v).toLocaleString('sv-SE', { maximumFractionDigits: d }));

// [label, key, digits, unit, higher is better]
const COMPARE_ROWS = [
  ['Demand met', 'met', 1, '%', true],
  ['Shortfall', 'unmet', 1, ' t/d', false],
  ['People in under-supplied areas', 'areas', 0, '', false],
  ['Peak people without food', 'peak', 0, '', false],
  ['Buffers left at end', 'buffers', 0, '%', true],
];

/** The current run (A) against another stored run on the same data (B). */
function Compare({ onExit, result }) {
  const [runs, setRuns] = useState(null);
  const [bId, setBId] = useState('');
  const [b, setB] = useState(null);

  useEffect(() => {
    listRuns()
      .then((d) => {
        const other = d.items.filter((r) => r.run_id !== result?.run_id && sameData(r.inputs, result?.inputs));
        setRuns(other);
        if (other.length) setBId(other[0].run_id);
      })
      .catch(() => setRuns([]));
  }, [result]);

  useEffect(() => {
    if (!bId) return undefined;
    let alive = true;
    getRun(bId)
      .then((r) => alive && setB(r.result))
      .catch(() => alive && setB(null));
    return () => {
      alive = false;
    };
  }, [bId]);

  const A = runFigures(result);
  const B = b ? runFigures(b) : null;
  const n = Math.max(result?.timeline?.length ?? 0, b?.timeline?.length ?? 0);
  const pad = (tl) => {
    const v = (tl ?? []).map((p) => p.people_affected);
    while (v.length < n) v.push(v.length ? v[v.length - 1] : 0);
    return v;
  };
  const towns = useMemo(() => {
    if (!b) return [];
    const bBy = new Map((b.nodes ?? []).map((x) => [x.id, x]));
    return (result?.nodes ?? [])
      .filter((x) => x.type === 'demand' && bBy.has(x.id))
      .map((x) => ({ name: x.name, a: 1 - (x.unmet_fraction ?? 0), b: 1 - (bBy.get(x.id).unmet_fraction ?? 0) }))
      .filter((r) => Math.abs(r.a - r.b) > 0.005)
      .sort((p, q) => Math.abs(q.a - q.b) - Math.abs(p.a - p.b))
      .slice(0, 6);
  }, [b, result]);

  return (
    <>
      <div className="rsection">
        <div className="rhead">
          <h4>Scenario comparison</h4>
          <div className="spacer" />
          <Button size="sm" onClick={onExit}>
            Exit
          </Button>
        </div>
        <div className="cmp-pick">
          <div className="cmp-run">
            <span className="cmp-tag a">A</span>
            <span className="cmp-name">{result?.scenario_name || 'Current run'}</span>
          </div>
          <div className="cmp-run">
            <span className="cmp-tag b">B</span>
            {runs && runs.length > 0 ? (
              <select
                className="cmp-select"
                value={bId}
                onChange={(e) => setBId(e.target.value)}
                aria-label="Run to compare with"
              >
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {(r.scenario?.name || 'Custom scenario') + ' · ' + ago(r.created_at)}
                  </option>
                ))}
              </select>
            ) : (
              <span className="cmp-name muted">{runs ? 'No other run on this data yet' : 'Loading…'}</span>
            )}
          </div>
        </div>
      </div>

      {B && (
        <>
          <div className="rsection">
            <table className="rank">
              <thead>
                <tr>
                  <th>Indicator</th>
                  <th className="num" style={{ color: '#1e4e6e' }}>A</th>
                  <th className="num" style={{ color: '#f97316' }}>B</th>
                  <th className="num">B − A</th>
                </tr>
              </thead>
              <tbody>
                {COMPARE_ROWS.map(([label, key, digits, unit, higherBetter]) => {
                  const d = A[key] != null && B[key] != null ? B[key] - A[key] : null;
                  const better = d == null || Math.abs(d) < 1e-9 ? null : higherBetter ? d > 0 : d < 0;
                  return (
                    <tr key={key}>
                      <td>{label}</td>
                      <td className="num mono">{fmtN(A[key], digits)}{A[key] != null ? unit : ''}</td>
                      <td className="num mono">{fmtN(B[key], digits)}{B[key] != null ? unit : ''}</td>
                      <td className={`num mono ${better === null ? '' : better ? 'up' : 'down'}`}>
                        {d == null ? '–' : `${d > 0 ? '+' : ''}${fmtN(d, digits)}`}
                      </td>
                    </tr>
                  );
                })}
                <tr>
                  <td>First buffer runs out</td>
                  <td className="num mono">{A.fail ? `day ${A.fail}` : 'never'}</td>
                  <td className="num mono">{B.fail ? `day ${B.fail}` : 'never'}</td>
                  <td />
                </tr>
              </tbody>
            </table>
          </div>

          {n > 0 && (
            <div className="rsection">
              <ChartBox
                title="People without food, day by day"
                meta="after local buffers"
                legend={[
                  ['A', '#1e4e6e'],
                  ['B', '#f97316'],
                ]}
              >
                <LineChart
                  shock={null}
                  series={[
                    { d: pad(result?.timeline), c: '#1e4e6e', band: true },
                    { d: pad(b?.timeline), c: '#f97316', w: 1.8 },
                  ]}
                />
              </ChartBox>
            </div>
          )}

          {towns.length > 0 && (
            <div className="rsection">
              <div className="rhead">
                <h4>Where they differ most</h4>
              </div>
              <table className="rank">
                <thead>
                  <tr>
                    <th>Demand point</th>
                    <th className="num">A met</th>
                    <th className="num">B met</th>
                  </tr>
                </thead>
                <tbody>
                  {towns.map((r) => (
                    <tr key={r.name}>
                      <td>{r.name}</td>
                      <td className="num mono">{Math.round(r.a * 100)}%</td>
                      <td className={`num mono ${r.b > r.a ? 'up' : 'down'}`}>{Math.round(r.b * 100)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
      {runs && runs.length === 0 && (
        <div className="rsection">
          <p style={{ fontSize: 12, color: 'var(--muted-foreground)', margin: 0 }}>
            Run another scenario on the same data, then compare the two here.
          </p>
        </div>
      )}
    </>
  );
}

/* ---------------- running ---------------- */
function Running() {
  const stages = [
    ['Load baseline & network', 'done'],
    ['Apply shock set', 'done'],
    ['Routing & allocation', 'now'],
    ['Draw down reserves day-by-day', 'wait'],
    ['Aggregate indicators', 'wait'],
  ];
  return (
    <>
      <div className="rsection">
        <div className="rhead">
          <h4>Run in progress</h4>
          <div className="spacer" />
          <Badge variant="warn" dot>
            solving
          </Badge>
        </div>
        <div style={{ marginBottom: 12 }}>
          <Progress value={45} />
        </div>
        {stages.map(([label, st]) => (
          <div
            key={label}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              padding: '4.5px 0',
              fontSize: 11.5,
              color: st === 'wait' ? 'var(--muted-foreground)' : 'inherit',
            }}
          >
            <span
              style={{
                width: 14,
                height: 14,
                borderRadius: '50%',
                display: 'grid',
                placeItems: 'center',
                flex: 'none',
                background: st === 'done' ? '#1e4e6e' : st === 'now' ? '#f97316' : 'var(--secondary)',
                color: '#fff',
                fontSize: 8,
              }}
            >
              {st === 'done' ? '✓' : st === 'now' ? '·' : ''}
            </span>
            {label}
          </div>
        ))}
      </div>
      <div className="rsection">
        <div className="rhead">
          <h4>Charts</h4>
          <div className="spacer" />
          <span className="meta">available when the run finishes</span>
        </div>
        <div className="skel" style={{ height: 104, marginBottom: 10 }} />
        <div className="skel" style={{ height: 104, marginBottom: 10 }} />
        <div className="skel" style={{ height: 132 }} />
      </div>
    </>
  );
}

/* ---------------- idle ---------------- */
function Idle({ onRun, network, error, onReportRun = null }) {
  return (
    <>
      <div className="empty">
        <div className="ico">
          <IconChart size={18} />
        </div>
        <h4>No results yet</h4>
        <p>
          Configure a shock in the Simulation panel — or click corridors and facilities on the map —
          then run it to see indicators, flows and municipality rankings here.
        </p>
        <Button variant="primary" size="sm" onClick={onRun}>
          Run simulation
        </Button>
        {error && (
          <p className="notice notice-error" style={{ marginTop: 12, textAlign: 'left' }}>
            {error}
          </p>
        )}
      </div>
      <div className="rsection" style={{ borderTop: '1px solid var(--border)' }}>
        <div className="rhead">
          <h4>Baseline 2026</h4>
          <div className="spacer" />
          <span className="meta mono">{network ? 'from engine' : 'backend offline'}</span>
        </div>
        <div className="kpis">
          <Kpi k="Nodes" v={network ? network.nodes.length : '—'} />
          <Kpi k="Corridors" v={network ? network.edges.length : '—'} />
          <Kpi
            k="Region demand"
            v={network ? Math.round(network.nodes.filter((n) => n.type === 'demand').reduce((a, n) => a + (n.demand_tpd || 0), 0)) : '—'}
            unit="t/d"
          />
          <Kpi k="Demand points" v={network ? network.nodes.filter((n) => n.type === 'demand').length : '—'} />
        </div>
      </div>
      <RecentRuns onReportRun={onReportRun} />
    </>
  );
}

function ago(iso) {
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return 'just now';
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} d ago`;
}

/** The signed-in user's stored runs (GET /api/simulations). */
function RecentRuns({ onReportRun = null }) {
  const [runs, setRuns] = useState(null);
  useEffect(() => {
    listRuns()
      .then((d) => setRuns(d.items))
      .catch(() => setRuns([]));
  }, []);
  return (
    <div className="rsection">
      <div className="rhead">
        <h4>Recent runs</h4>
      </div>
      {runs && runs.length === 0 && (
        <p style={{ fontSize: 11.5, color: 'var(--muted-foreground)', margin: 0 }}>No runs yet.</p>
      )}
      <table className="rank">
        <tbody>
          {(runs ?? []).slice(0, 5).map((r) => (
            <tr key={r.run_id}>
              <td>
                {r.scenario?.name || 'Custom scenario'}
                <div style={{ fontSize: 10, color: 'var(--muted-foreground)' }}>
                  {ago(r.created_at)} · {r.inputs?.datasets?.length ? `${r.inputs.datasets.length} datasets` : 'baseline'}
                </div>
              </td>
              <td className="num mono" style={{ color: 'var(--muted-foreground)' }}>
                {r.summary?.pct_demand_met != null ? `${r.summary.pct_demand_met}%` : ''}
              </td>
              <td className="num">
                <div className="run-actions">
                  {r.inputs?.datasets?.length > 0 && <RateRun runId={r.run_id} initial={r.feedback ?? null} small />}
                  <button
                    className="btn btn-ghost btn-sm"
                    title="Download the PDF report of this run"
                    aria-label={`PDF report of ${r.scenario?.name || 'this run'}`}
                    onClick={() =>
                      onReportRun
                        ? onReportRun(r.run_id, r.scenario?.name)
                        : downloadReport(r.run_id, r.scenario?.name || 'scenario').catch(() => {})
                    }
                  >
                    PDF
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ResultsPanel({
  mode, // 'idle' | 'running' | 'results' | 'compare'
  result,
  frame,
  network,
  error,
  onRun,
  onCompare,
  onExitCompare,
  onCollapse,
  onExport,
  onReport = null,
  onReportRun = null,
}) {
  return (
    <aside className="panel panel-right">
      <div className="rail">
        <button className="rail-btn on" title="Results" onClick={onCollapse}>
          <IconChart size={16} />
        </button>
        <div className="divider-h" />
        <button className="rail-btn" title="KPIs">
          <IconGrid size={16} />
        </button>
        <button className="rail-btn" title="Flows">
          <IconFlow size={16} />
        </button>
        <button className="rail-btn" title="Compare" onClick={onCompare}>
          <IconCompare size={16} />
        </button>
        <button className="rail-btn" title="Export" onClick={onExport}>
          <IconDownload size={16} />
        </button>
      </div>

      <div className="expanded">
        <div className="phead">
          <h3>Results</h3>
          <div className="spacer" />
          {mode === 'results' && onReport && (
            <Button size="sm" variant="outline" onClick={onReport} title="Download a full PDF report of this run">
              PDF report
            </Button>
          )}
          {mode === 'results' && (
            <Button size="sm" onClick={onCompare}>
              Compare
            </Button>
          )}
          <button className="btn btn-ghost btn-icon" title="Collapse panel" onClick={onCollapse}>
            <IconChevronsRight size={14} />
          </button>
        </div>
        <div className="pbody">
          {mode === 'compare' && <Compare onExit={onExitCompare} result={result} />}
          {mode === 'running' && <Running />}
          {mode === 'results' && result && <Results result={result} frame={frame} />}
          {mode === 'idle' && <Idle onRun={onRun} network={network} error={error} onReportRun={onReportRun} />}
        </div>
      </div>
    </aside>
  );
}
