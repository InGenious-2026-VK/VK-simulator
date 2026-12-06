import { useEffect, useMemo, useState } from 'react';
import { Button } from './ui.jsx';
import { EMPTY_SCENARIO, fromPreset } from '../scenario/useSimulation.js';

/** "2 closed routes · 1 facility offline · production 60%" */
export function describeScenario(s) {
  const parts = [];
  if (s.closedEdges.length) parts.push(`${s.closedEdges.length} closed route${s.closedEdges.length > 1 ? 's' : ''}`);
  if (s.offlineNodes.length)
    parts.push(`${s.offlineNodes.length} site${s.offlineNodes.length > 1 ? 's' : ''} offline`);
  if (s.production < 1) parts.push(`production ${Math.round(s.production * 100)}%`);
  if (s.fuel < 1) parts.push(`road transport ${Math.round(s.fuel * 100)}%`);
  return parts.length ? parts.join(' · ') : 'no disruptions yet';
}

/**
 * New scenario: name it, start from the current map settings, a blank slate or
 * an existing scenario, set the region-wide knobs, and save it to the account.
 * Routes and sites are then picked on the map and stored with "Save changes".
 */
export default function ScenarioDialog({ open, onClose, current, scenarios, savedNames, onCreate }) {
  const hasCurrent =
    current.closedEdges.length + current.offlineNodes.length > 0 || current.production < 1 || current.fuel < 1;
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [base, setBase] = useState('current');
  const [durationDays, setDurationDays] = useState(14);
  const [production, setProduction] = useState(100);
  const [fuel, setFuel] = useState(100);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const baseState = useMemo(() => {
    if (base === 'current') return { ...current, presetId: null, dirty: false };
    const p = scenarios.find((x) => x.id === base);
    return p ? { ...fromPreset(p), presetId: null } : { ...EMPTY_SCENARIO };
  }, [base, current, scenarios]);

  // Reset when opened.
  useEffect(() => {
    if (!open) return;
    setName('');
    setDescription('');
    setBase(hasCurrent ? 'current' : 'blank');
    setError(null);
    setBusy(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // The knobs follow the scenario it starts from.
  useEffect(() => {
    setDurationDays(baseState.durationDays);
    setProduction(Math.round(baseState.production * 100));
    setFuel(Math.round(baseState.fuel * 100));
  }, [baseState]);

  if (!open) return null;

  const trimmed = name.trim();
  const taken = savedNames.some((n) => n.toLowerCase() === trimmed.toLowerCase());
  const state = {
    ...baseState,
    durationDays,
    production: production / 100,
    fuel: fuel / 100,
  };
  const runnable =
    state.closedEdges.length + state.offlineNodes.length > 0 || state.production < 1 || state.fuel < 1;

  const submit = async (run) => {
    if (!trimmed || taken) return;
    setBusy(true);
    setError(null);
    try {
      await onCreate({ name: trimmed, description: description.trim(), state, run });
    } catch (e) {
      setError(e.message || 'Could not save the scenario.');
      setBusy(false);
    }
  };

  return (
    <div className="overlay" onClick={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="scn-title">
        <div className="dlg-head">
          <h2 id="scn-title">New scenario</h2>
          <p>
            Give the what-if a name and it is saved to your account: it is in the Scenario list
            whenever you sign in again, on this network.
          </p>
        </div>

        <div className="dlg-body">
          <div className="paramgrid" style={{ margin: '0 0 14px' }}>
            <div className="field">
              <label htmlFor="scn-name">Scenario name</label>
              <input
                id="scn-name"
                className="input"
                value={name}
                maxLength={200}
                autoFocus
                placeholder="e.g. E4 closed + diesel shortage"
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && submit(false)}
              />
              {taken && <div className="hint" style={{ color: 'var(--destructive)' }}>You already have a scenario with this name.</div>}
            </div>
            <div className="field">
              <label htmlFor="scn-base">Start from</label>
              <select id="scn-base" className="input" value={base} onChange={(e) => setBase(e.target.value)}>
                <option value="current">Current settings on the map</option>
                <option value="blank">Blank (no disruptions)</option>
                {scenarios.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.saved ? 'Copy of ' : ''}
                    {p.name}
                  </option>
                ))}
              </select>
              <div className="hint">{describeScenario(baseState)}</div>
            </div>
          </div>

          <div className="field" style={{ marginBottom: 14 }}>
            <label htmlFor="scn-desc">Description (optional)</label>
            <textarea
              id="scn-desc"
              className="input"
              rows={2}
              maxLength={2000}
              value={description}
              placeholder="What happens, and why it is worth testing"
              onChange={(e) => setDescription(e.target.value)}
              style={{ height: 'auto', padding: '8px 10px', resize: 'vertical' }}
            />
          </div>

          <div className="paramgrid">
            <div className="field">
              <label>Duration</label>
              <div className="slider-row">
                <input
                  type="range"
                  min="1"
                  max="120"
                  value={durationDays}
                  onChange={(e) => setDurationDays(Number(e.target.value))}
                />
                <span className="slider-val mono">{durationDays} d</span>
              </div>
            </div>
            <div className="field">
              <label>Production remaining</label>
              <div className="slider-row">
                <input
                  type="range"
                  min="0"
                  max="100"
                  step="5"
                  value={production}
                  onChange={(e) => setProduction(Number(e.target.value))}
                />
                <span className="slider-val mono">{production}%</span>
              </div>
            </div>
            <div className="field">
              <label>Road transport remaining</label>
              <div className="slider-row">
                <input
                  type="range"
                  min="0"
                  max="100"
                  step="5"
                  value={fuel}
                  onChange={(e) => setFuel(Number(e.target.value))}
                />
                <span className="slider-val mono">{fuel}%</span>
              </div>
            </div>
          </div>

          <p className="hint" style={{ marginTop: 14 }}>
            After creating it, click roads on the map to close them and sites to take them offline,
            then press <b>Save changes</b>.
          </p>
          {error && (
            <p className="hint" role="alert" style={{ color: 'var(--destructive)', marginTop: 8 }}>
              {error}
            </p>
          )}
        </div>

        <div className="dlg-foot">
          <span style={{ fontSize: 11, color: 'var(--muted-foreground)' }}>{describeScenario(state)}</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button size="sm" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button variant="outline" size="sm" onClick={() => submit(false)} disabled={!trimmed || taken || busy}>
              Save
            </Button>
            <Button
              variant="primary"
              size="sm"
              onClick={() => submit(true)}
              disabled={!trimmed || taken || busy || !runnable}
              title={runnable ? undefined : 'Add a disruption first'}
            >
              {busy ? 'Saving…' : 'Save & run'}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
