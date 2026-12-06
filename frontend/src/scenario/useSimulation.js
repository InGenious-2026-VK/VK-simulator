import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  createSavedScenario,
  deleteSavedScenario,
  getNetwork,
  getPresets,
  listSavedScenarios,
  runSimulation,
  updateSavedScenario,
} from '../api/client.js';

export const EMPTY_SCENARIO = {
  presetId: null, // a built-in / dataset preset, or a saved scenario (id "scn_…")
  dirty: false, // a saved scenario edited since it was loaded or saved
  closedEdges: [],
  offlineNodes: [],
  // Remaining capacity of a closed route / offline site (or backup power of a
  // substation), when a scenario keeps some; absent = fully out (0).
  remaining: {},
  production: 1, // remaining fraction of harvest
  fuel: 1, // remaining fraction of road haulage capacity
  durationDays: 14,
};

function without(obj, id) {
  if (!obj || !(id in obj)) return obj ?? {};
  const { [id]: _, ...rest } = obj;
  return rest;
}

function toggle(list, id) {
  return list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
}

export const isSaved = (id) => typeof id === 'string' && id.startsWith('scn_');

// Editing a built-in preset makes it a custom scenario; editing a saved one
// keeps it selected with unsaved changes.
function edited(s, fields) {
  return isSaved(s.presetId)
    ? { ...s, ...fields, dirty: true }
    : { ...s, ...fields, presetId: null, dirty: false };
}

/** Turn UI scenario state into the backend's Scenario payload. */
export function toPayload(scenario, nodeTypeById, name, selectionId) {
  const disruptions = [];
  const left = (id) => scenario.remaining?.[id] ?? 0;
  for (const edgeId of scenario.closedEdges) {
    disruptions.push({ kind: 'edge_closure', edge_id: edgeId, capacity_factor: left(edgeId) });
  }
  for (const nodeId of scenario.offlineNodes) {
    if (nodeTypeById.get(nodeId) === 'energy') {
      disruptions.push({ kind: 'energy_outage', node_id: nodeId, backup_factor: left(nodeId) });
    } else {
      disruptions.push({ kind: 'node_outage', node_id: nodeId, capacity_factor: left(nodeId) });
    }
  }
  if (scenario.production < 1) {
    disruptions.push({ kind: 'production_shock', factor: Number(scenario.production.toFixed(2)) });
  }
  if (scenario.fuel < 1) {
    disruptions.push({ kind: 'fuel_shortage', factor: Number(scenario.fuel.toFixed(2)) });
  }
  const payload = { name, duration_days: scenario.durationDays, disruptions };
  if (selectionId) payload.selection_id = selectionId;
  return payload;
}

/** Parse a preset's disruption list back into UI scenario state. */
export function fromPreset(preset) {
  const s = { ...EMPTY_SCENARIO, presetId: preset.id, closedEdges: [], offlineNodes: [], remaining: {} };
  s.durationDays = preset.scenario.duration_days ?? 14;
  for (const d of preset.scenario.disruptions ?? []) {
    if (d.kind === 'edge_closure') {
      s.closedEdges = [...s.closedEdges, d.edge_id];
      if (d.capacity_factor > 0) s.remaining[d.edge_id] = d.capacity_factor;
    } else if (d.kind === 'energy_outage' || d.kind === 'node_outage') {
      s.offlineNodes = [...s.offlineNodes, d.node_id];
      const f = d.kind === 'energy_outage' ? d.backup_factor : d.capacity_factor;
      if (f > 0) s.remaining[d.node_id] = f;
    }
    else if (d.kind === 'production_shock') s.production = d.factor;
    else if (d.kind === 'fuel_shortage') s.fuel = d.factor;
  }
  return s;
}

/** @param {string|null} selectionId  Data Lake selection to simulate on (null = synthetic baseline). */
export function useSimulation(selectionId = null) {
  const [network, setNetwork] = useState(null);
  const [networkError, setNetworkError] = useState(null);
  const [presets, setPresets] = useState([]);
  const [saved, setSaved] = useState([]); // the user's own scenarios
  const [scenario, setScenario] = useState(EMPTY_SCENARIO);
  const [result, setResult] = useState(null);
  const [status, setStatus] = useState('idle'); // idle | loading | ready | error
  const [error, setError] = useState(null);

  useEffect(() => {
    let alive = true;
    getNetwork(selectionId)
      .then((n) => alive && setNetwork(n))
      .catch((e) => alive && setNetworkError(e.message));
    getPresets(selectionId)
      .then((p) => alive && setPresets(p))
      .catch(() => {});
    listSavedScenarios(selectionId)
      .then((p) => alive && setSaved(p))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [selectionId]);

  const nodeTypeById = useMemo(() => {
    const m = new Map();
    for (const n of network?.nodes ?? []) m.set(n.id, n.type);
    return m;
  }, [network]);

  const patch = useCallback((fields) => {
    setScenario((s) => {
      if (Object.entries(fields).every(([k, v]) => s[k] === v)) return s;
      return edited(s, fields);
    });
  }, []);

  const allScenarios = useMemo(() => [...saved, ...presets], [saved, presets]);

  const actions = useMemo(
    () => ({
      toggleEdgeClosure: (id) =>
        setScenario((s) => edited(s, { closedEdges: toggle(s.closedEdges, id), remaining: without(s.remaining, id) })),
      toggleNodeOutage: (id) =>
        setScenario((s) => edited(s, { offlineNodes: toggle(s.offlineNodes, id), remaining: without(s.remaining, id) })),
      setProduction: (v) => patch({ production: v }),
      setFuel: (v) => patch({ fuel: v }),
      setDuration: (v) => patch({ durationDays: v }),
      applyPreset: (id) => {
        const preset = allScenarios.find((p) => p.id === id);
        if (preset) setScenario(fromPreset(preset));
      },
      /** Apply UI scenario state directly (e.g. from the New scenario dialog). */
      setScenarioState: (s) => setScenario({ ...EMPTY_SCENARIO, ...s }),
      /** Save scenario state `s` (default: the current one) under a new name. */
      saveAs: async (name, description = '', s = scenario) => {
        const body = {
          name,
          description,
          scenario: toPayload(s, nodeTypeById, name, null),
          selection_id: selectionId ?? undefined,
        };
        delete body.scenario.selection_id;
        const created = await createSavedScenario(body);
        setSaved((list) => [...list, created].sort((a, b) => a.name.localeCompare(b.name)));
        setScenario({ ...s, presetId: created.id, dirty: false });
        return created;
      },
      /** Store the current changes to the selected saved scenario. */
      saveChanges: async () => {
        const current = saved.find((p) => p.id === scenario.presetId);
        if (!current) return null;
        const body = {
          name: current.name,
          description: current.description,
          scenario: toPayload(scenario, nodeTypeById, current.name, null),
          selection_id: selectionId ?? undefined,
        };
        delete body.scenario.selection_id;
        const updated = await updateSavedScenario(current.id, body);
        setSaved((list) => list.map((p) => (p.id === updated.id ? updated : p)));
        setScenario((s) => ({ ...s, dirty: false }));
        return updated;
      },
      deleteSaved: async (id) => {
        await deleteSavedScenario(id);
        setSaved((list) => list.filter((p) => p.id !== id));
        setScenario((s) => (s.presetId === id ? { ...s, presetId: null, dirty: false } : s));
      },
      clearScenario: () => {
        setScenario(EMPTY_SCENARIO);
        setResult(null);
        setStatus('idle');
        setError(null);
      },
      /** Run the current scenario, or `override` (state just set, not yet rendered). */
      run: async (override = null, name = null) => {
        setStatus('loading');
        setError(null);
        const s = override ?? scenario;
        const preset = allScenarios.find((p) => p.id === s.presetId);
        try {
          const res = await runSimulation(
            toPayload(s, nodeTypeById, name ?? preset?.name ?? 'Custom scenario', selectionId)
          );
          setResult(res);
          setStatus('ready');
        } catch (e) {
          setError(e.message);
          setStatus('error');
        }
      },
    }),
    [patch, allScenarios, saved, scenario, nodeTypeById, selectionId]
  );

  const disruptionCount =
    scenario.closedEdges.length +
    scenario.offlineNodes.length +
    (scenario.production < 1 ? 1 : 0) +
    (scenario.fuel < 1 ? 1 : 0);

  return {
    network,
    networkError,
    presets,
    saved,
    allScenarios,
    scenario,
    result,
    status,
    error,
    disruptionCount,
    ...actions,
  };
}
