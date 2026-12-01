import { useState } from 'react';
import { Button } from './ui.jsx';
import { IconTrash } from './icons.jsx';
import { fromPreset } from '../scenario/useSimulation.js';
import { describeScenario } from './ScenarioDialog.jsx';

function when(iso) {
  try {
    return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  } catch {
    return '';
  }
}

/** The user's own saved scenarios: load one, or delete it (with confirmation). */
export default function ManageScenariosDialog({ open, onClose, saved, activeId, onLoad, onDelete }) {
  const [confirming, setConfirming] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);

  if (!open) return null;

  const remove = async (s) => {
    setBusy(s.id);
    setError(null);
    try {
      await onDelete(s.id, s.name);
      setConfirming(null);
    } catch (e) {
      setError(`Could not delete “${s.name}”: ${e.message}`);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="mng-title">
        <div className="dlg-head">
          <h2 id="mng-title">My scenarios</h2>
          <p>Scenarios you saved for this network. Load one to run or edit it, or delete the ones you no longer need.</p>
        </div>
        <div className="dlg-body">
          {saved.length === 0 && <p className="hint">You have no saved scenarios for this network.</p>}
          <ul className="scn-list">
            {saved.map((s) => (
              <li key={s.id} className={s.id === activeId ? 'on' : ''}>
                <div className="scn-main">
                  <b>{s.name}</b>
                  {s.id === activeId && <span className="scn-tag">loaded</span>}
                  {s.description && <p>{s.description}</p>}
                  <span className="hint">
                    {describeScenario(fromPreset(s))} · {s.scenario?.duration_days ?? '–'} days · saved{' '}
                    {when(s.updated_at)}
                  </span>
                </div>
                {confirming === s.id ? (
                  <div className="scn-actions">
                    <span className="hint" style={{ color: 'var(--destructive)' }}>
                      Delete permanently?
                    </span>
                    <Button size="sm" onClick={() => setConfirming(null)} disabled={busy === s.id}>
                      Keep
                    </Button>
                    <Button size="sm" variant="destructive" onClick={() => remove(s)} disabled={busy === s.id}>
                      {busy === s.id ? 'Deleting…' : 'Delete'}
                    </Button>
                  </div>
                ) : (
                  <div className="scn-actions">
                    <Button size="sm" variant="outline" onClick={() => onLoad(s.id)}>
                      Load
                    </Button>
                    <Button
                      size="sm"
                      onClick={() => setConfirming(s.id)}
                      aria-label={`Delete ${s.name}`}
                      title="Delete this scenario"
                    >
                      <IconTrash size={14} />
                      Delete
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
          {error && (
            <p className="hint" role="alert" style={{ color: 'var(--destructive)' }}>
              {error}
            </p>
          )}
        </div>
        <div className="dlg-foot">
          <span className="hint">
            {saved.length} saved scenario{saved.length === 1 ? '' : 's'}
          </span>
          <Button size="sm" variant="primary" onClick={onClose}>
            Done
          </Button>
        </div>
      </div>
    </div>
  );
}
