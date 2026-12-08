import { useEffect, useMemo, useState } from 'react';
import AppBar from './AppBar.jsx';
import LayersPanel from './LayersPanel.jsx';
import SimulationPanel from './SimulationPanel.jsx';
import MapPanel from './MapPanel.jsx';
import ResultsPanel from './ResultsPanel.jsx';
import TimelineBar from './TimelineBar.jsx';
import ScenarioDialog from './ScenarioDialog.jsx';
import ManageScenariosDialog from './ManageScenariosDialog.jsx';
import DownloadStatus from './DownloadStatus.jsx';
import { downloadReport } from '../api/client.js';
import { useSimulation } from '../scenario/useSimulation.js';
import { usePlayback } from '../scenario/usePlayback.js';
import { frameAt } from '../scenario/playback.js';
import { LAYER_PLUGINS, initialVisibility } from '../layers/registry.js';
import { LIVE_MODEL } from '../data/workspaceMock.js';
import { useMedia } from '../lib/useMedia.js';
import { IconChart, IconLayers, IconBasemap } from './icons.jsx';

const MOBILE_VIEWS = [
  ['layers', 'Layers', IconLayers],
  ['map', 'Map', IconBasemap],
  ['results', 'Results', IconChart],
];

const DEFAULT_ORDER = [...LAYER_PLUGINS].reverse().map((p) => p.id);
const ORDER_KEY = 'ostergotland.layerOrder';

function loadOrder(datasetIds) {
  return [...datasetIds, ...loadBaseOrder()];
}

function loadBaseOrder() {
  let saved;
  try {
    saved = JSON.parse(localStorage.getItem(ORDER_KEY) || 'null');
  } catch {
    saved = null;
  }
  if (!Array.isArray(saved)) return DEFAULT_ORDER;
  const known = new Set(DEFAULT_ORDER);
  const result = saved.filter((id) => known.has(id));
  for (const id of DEFAULT_ORDER) {
    if (result.includes(id)) continue;
    const idx = DEFAULT_ORDER.indexOf(id);
    const prev = DEFAULT_ORDER.slice(0, idx)
      .reverse()
      .find((p) => result.includes(p));
    result.splice(prev ? result.indexOf(prev) + 1 : 0, 0, id);
  }
  return result;
}

/**
 * Window 4 — the scenario workspace. With a selection, the network comes from
 * the baseline merged with the selected datasets, and each dataset with
 * geometry is an extra map layer (`datasetPlugins`).
 */
export default function SimulationWorkspace({ selectionId = null, context = null, datasetPlugins = [] }) {
  const sim = useSimulation(selectionId);
  const playback = usePlayback(sim.result);
  // The whole page (map, KPIs, charts, ranking) shows the run at the playback hour.
  const frame = useMemo(
    () => frameAt(sim.result, playback.hour, sim.network),
    [sim.result, playback.hour, sim.network]
  );

  const plugins = useMemo(() => [...LAYER_PLUGINS, ...datasetPlugins], [datasetPlugins]);
  const pluginById = useMemo(() => new Map(plugins.map((p) => [p.id, p])), [plugins]);
  // With a dataset-only network, the built-in (baseline) reference layers start hidden:
  // nothing on the map should suggest the simulation uses them.
  const [activeLayers, setActiveLayers] = useState(() => {
    const vis = initialVisibility(plugins);
    if (context?.standalone) for (const p of LAYER_PLUGINS) vis[p.id] = false;
    return vis;
  });
  const [order, setOrder] = useState(() => loadOrder(datasetPlugins.map((p) => p.id)));

  const [basemap, setBasemap] = useState('light');
  const [activeModel, setActiveModel] = useState(LIVE_MODEL);
  const [montecarlo, setMontecarlo] = useState(true);
  const [shockOpts, setShockOpts] = useState({ type: 'Rail closure', reroute: 'Least cost' });
  // Severity and duration are views of the scenario itself, so loading a
  // saved scenario or a preset moves the sliders too.
  const shock = {
    ...shockOpts,
    severity: Math.round((1 - sim.scenario.production) * 100),
    durationDays: sim.scenario.durationDays,
  };

  const [showNetwork, setShowNetwork] = useState(true);
  const [showImpact, setShowImpact] = useState(true);
  const [networkOpacity, setNetworkOpacity] = useState(90);
  const [impactOpacity, setImpactOpacity] = useState(70);

  // The Simulation section (top) starts collapsed so the map has the room.
  const [collapsed, setCollapsed] = useState({ left: false, right: false, top: true, bottom: true });
  const [focus, setFocus] = useState(false);
  const [compareOpen, setCompareOpen] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const isMobile = useMedia();
  const [mobileView, setMobileView] = useState('map');
  const [unseenResult, setUnseenResult] = useState(false);
  const [reportBusy, setReportBusy] = useState(false);

  // Open the timeline when a run completes, so it can be played back.
  useEffect(() => {
    if (sim.result) setCollapsed((c) => ({ ...c, bottom: false }));
    // phones: flag the Results tab until it is opened
    if (sim.result) setUnseenResult(true);
  }, [sim.result]);
  useEffect(() => {
    if (mobileView === 'results') setUnseenResult(false);
  }, [mobileView, sim.result]);

  // Persist layer order (of the built-in layers; dataset layers are per selection).
  useEffect(() => {
    try {
      localStorage.setItem(ORDER_KEY, JSON.stringify(order.filter((id) => !id.startsWith('ds-'))));
    } catch {
      /* storage disabled */
    }
  }, [order]);

  const [notice, setNotice] = useState(null);
  useEffect(() => {
    if (!notice) return undefined;
    const t = setTimeout(() => setNotice(null), 3500);
    return () => clearTimeout(t);
  }, [notice]);

  const orderedPlugins = useMemo(
    () => order.map((id) => pluginById.get(id)).filter(Boolean),
    [order, pluginById]
  );

  const toggleLayer = (id) => setActiveLayers((p) => ({ ...p, [id]: !p[id] }));
  const moveLayer = (from, to) =>
    setOrder((prev) => {
      if (to < 0 || to >= prev.length || from === to) return prev;
      const next = [...prev];
      const [id] = next.splice(from, 1);
      next.splice(to, 0, id);
      return next;
    });

  // The live "Disruption / shock" model drives the engine's global knobs.
  const patchShock = (fields) => {
    const { severity, durationDays, ...rest } = fields;
    if (severity !== undefined) sim.setProduction(1 - severity / 100);
    if (durationDays !== undefined) sim.setDuration(durationDays);
    if (Object.keys(rest).length) setShockOpts((s) => ({ ...s, ...rest }));
  };

  const mode = sim.status === 'loading'
    ? 'running'
    : compareOpen && sim.result
      ? 'compare'
      : sim.result
        ? 'results'
        : 'idle';

  const runBadge =
    mode === 'running' ? 'run · solving' : sim.result ? 'run · committed' : 'no run';

  const canRun = sim.disruptionCount > 0;

  const doRun = () => {
    if (!canRun) return;
    setCompareOpen(false);
    sim.run();
  };

  const setPanel = (key, value) =>
    setCollapsed((c) => ({ ...c, [key]: value ?? !c[key] }));

  const toggleFocus = () => {
    setFocus((f) => {
      const next = !f;
      setCollapsed({ left: next, right: next, top: true, bottom: true });
      return next;
    });
  };

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return;
      if (manageOpen) setManageOpen(false);
      else if (dialogOpen) setDialogOpen(false);
      else if (compareOpen) setCompareOpen(false);
      else if (focus) toggleFocus();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dialogOpen, manageOpen, compareOpen, focus]);

  const onExport = () => {
    const payload = {
      exported_at: new Date().toISOString(),
      selection_id: selectionId,
      scenario: sim.scenario,
      result: sim.result ?? null,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `foodchainiq-scenario-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  // Throws on failure (e.g. the name is taken) so the dialog can show it.
  const onCreateScenario = async ({ name, description, state, run }) => {
    const created = await sim.saveAs(name, description, state);
    setDialogOpen(false);
    setActiveModel(LIVE_MODEL);
    setNotice(`Saved “${created.name}” to your scenarios`);
    if (run) {
      setCompareOpen(false);
      sim.run({ ...state, presetId: created.id }, created.name);
    }
  };

  const activeSaved = sim.saved.find((p) => p.id === sim.scenario.presetId) ?? null;
  const onSave = async () => {
    if (!activeSaved) {
      setDialogOpen(true); // a custom scenario: name it first
      return;
    }
    try {
      await sim.saveChanges();
      setNotice(`Saved changes to “${activeSaved.name}”`);
    } catch (e) {
      setNotice(`Could not save: ${e.message}`);
    }
  };
  // PDF reports: one status, shown in front of everything (DownloadStatus).
  const [download, setDownload] = useState(null);
  useEffect(() => {
    if (!download || download.state === 'busy') return undefined;
    const t = setTimeout(() => setDownload(null), download.state === 'error' ? 8000 : 3500);
    return () => clearTimeout(t);
  }, [download]);
  const reportFor = async (runId, name) => {
    if (!runId || reportBusy) return;
    setReportBusy(true);
    setDownload({ state: 'busy', text: 'Preparing the PDF report…' });
    try {
      await downloadReport(runId, name || 'scenario');
      setDownload({ state: 'done', text: 'Report downloaded' });
    } catch (e) {
      setDownload({ state: 'error', text: `Could not create the report: ${e.message}` });
    } finally {
      setReportBusy(false);
    }
  };
  const onReport = () => reportFor(sim.result?.run_id, sim.result?.scenario_name);
  const onDeleteSaved = async () => {
    if (!activeSaved) return;
    if (!window.confirm(`Delete the scenario “${activeSaved.name}”? This cannot be undone.`)) return;
    try {
      await sim.deleteSaved(activeSaved.id);
      setNotice(`Deleted “${activeSaved.name}”`);
    } catch (e) {
      setNotice(`Could not delete: ${e.message}`);
    }
  };

  const scenarioValue = sim.scenario.presetId ?? '';
  const scenarioName =
    sim.allScenarios.find((p) => p.id === sim.scenario.presetId)?.name ??
    (sim.disruptionCount ? 'Custom scenario' : 'Baseline 2026');

  // Phones show one view at a time (Layers | Map | Results), switched by a
  // tab bar at the bottom; the side panels' collapse buttons go back to the map.
  const workClass = [
    'work',
    !isMobile && collapsed.left && 'left-collapsed',
    !isMobile && collapsed.right && 'right-collapsed',
    isMobile && `m-${mobileView}`,
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <div className="app">
      <AppBar
        scenarioName={scenarioName}
        scenarioValue={scenarioValue}
        presets={sim.presets}
        saved={sim.saved}
        dirty={sim.scenario.dirty}
        onPickScenario={(id) => {
          if (id === '__manage__') {
            setManageOpen(true);
            return;
          }
          if (
            sim.scenario.dirty &&
            !window.confirm('This scenario has unsaved changes. Switch anyway and lose them?')
          )
            return;
          if (id) sim.applyPreset(id);
          else sim.clearScenario();
        }}
        onSave={onSave}
        canSave={activeSaved ? sim.scenario.dirty : sim.disruptionCount > 0}
        onDelete={activeSaved ? onDeleteSaved : null}
        onReport={sim.result?.run_id ? onReport : null}
        reportBusy={reportBusy}
        runBadge={runBadge}
        running={sim.status === 'loading'}
        canRun={canRun}
        onNewScenario={() => setDialogOpen(true)}
        onRun={doRun}
        onExport={onExport}
        selectionId={selectionId}
        context={context}
      />

      <div className={workClass}>
        <LayersPanel
          plugins={plugins}
          order={order}
          active={activeLayers}
          onToggle={toggleLayer}
          onMove={moveLayer}
          showNetwork={showNetwork}
          showImpact={showImpact}
          hasResult={!!sim.result}
          onToggleNetwork={() => setShowNetwork((v) => !v)}
          onToggleImpact={() => setShowImpact((v) => !v)}
          networkOpacity={networkOpacity}
          impactOpacity={impactOpacity}
          onNetworkOpacity={setNetworkOpacity}
          onImpactOpacity={setImpactOpacity}
          basemap={basemap}
          onBasemap={setBasemap}
          collapsed={collapsed.left}
          onCollapse={() => (isMobile ? setMobileView('map') : setPanel('left'))}
        />

        <section className="center">
          <SimulationPanel
            activeModel={activeModel}
            onModel={setActiveModel}
            collapsed={collapsed.top}
            onCollapse={() => setPanel('top')}
            status={sim.status}
            shock={shock}
            onShock={patchShock}
            disruptionCount={sim.disruptionCount}
            montecarlo={montecarlo}
            onMontecarlo={setMontecarlo}
            onRun={doRun}
            onCancel={sim.clearScenario}
            canRun={canRun}
            lastRunMeta={
              sim.result
                ? `${sim.result.duration_days}-day run · ${sim.result.nodes.length} nodes`
                : null
            }
          />

          <MapPanel
            status={sim.status}
            hasResult={!!sim.result}
            summary={sim.result?.region_summary}
            frame={frame}
            onSplitView={() => setCompareOpen(true)}
            onFocus={toggleFocus}
            simState={{
              plugins,
              activeLayers,
              layerOrder: order,
              simNetwork: sim.network,
              simScenario: sim.scenario,
              simResult: sim.result,
              frame,
              clockRef: playback.clockRef,
              playing: playback.playing,
              showNetwork,
              showImpact,
              networkOpacity,
              impactOpacity,
              basemap,
              onToggleEdge: sim.toggleEdgeClosure,
              onToggleNode: sim.toggleNodeOutage,
            }}
          />
        </section>

        <ResultsPanel
          mode={mode}
          result={sim.result}
          frame={frame}
          network={sim.network}
          error={sim.networkError || sim.error}
          onRun={doRun}
          onCompare={() => setCompareOpen(true)}
          onExitCompare={() => setCompareOpen(false)}
          onCollapse={() => (isMobile ? setMobileView('map') : setPanel('right'))}
          onExport={onExport}
          onReport={sim.result?.run_id ? onReport : null}
          onReportRun={reportFor}
        />
      </div>

      <TimelineBar
        collapsed={collapsed.bottom}
        onCollapse={() => setPanel('bottom')}
        result={sim.result}
        playback={playback}
        frame={frame}
      />

      <nav className="mobile-tabs" aria-label="Workspace views">
        {MOBILE_VIEWS.map(([id, label, Icon]) => (
          <button
            key={id}
            type="button"
            className={mobileView === id ? 'on' : ''}
            aria-current={mobileView === id ? 'page' : undefined}
            onClick={() => setMobileView(id)}
          >
            <span className="mt-icon">
              <Icon size={19} />
              {id === 'results' && unseenResult && <i className="mt-dot" aria-label="New results" />}
            </span>
            {label}
          </button>
        ))}
      </nav>

      <ScenarioDialog
        open={dialogOpen}
        onClose={() => setDialogOpen(false)}
        current={sim.scenario}
        scenarios={sim.allScenarios}
        savedNames={sim.saved.map((p) => p.name)}
        onCreate={onCreateScenario}
      />

      <ManageScenariosDialog
        open={manageOpen}
        onClose={() => setManageOpen(false)}
        saved={sim.saved}
        activeId={sim.scenario.presetId}
        onLoad={(id) => {
          if (
            sim.scenario.dirty &&
            id !== sim.scenario.presetId &&
            !window.confirm('This scenario has unsaved changes. Switch anyway and lose them?')
          )
            return;
          sim.applyPreset(id);
          setManageOpen(false);
        }}
        onDelete={async (id, name) => {
          await sim.deleteSaved(id);
          setNotice(`Deleted “${name}”`);
        }}
      />

      <DownloadStatus status={download} onClose={() => setDownload(null)} />

      {notice && (
        <div className="toast" role="status">
          {notice}
        </div>
      )}
    </div>
  );
}
