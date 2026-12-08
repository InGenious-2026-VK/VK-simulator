import { createPortal } from 'react-dom';
import { IconSpinner, IconX } from './icons.jsx';

/**
 * Status of a file being prepared for download (the PDF report), shown in
 * front of everything: rendered at the end of <body> with the highest layer.
 * Phones: a centred card while preparing (the slow part), so it never hides
 * behind panels or the browser's own download bar. Desktop: a bottom notice.
 *
 * status: null | { state: 'busy' | 'done' | 'error', text }
 */
export default function DownloadStatus({ status, onClose }) {
  if (!status) return null;
  const { state, text } = status;
  return createPortal(
    <div className={`dl-status dl-${state}`} role={state === 'error' ? 'alert' : 'status'} aria-live="polite">
      <div className="dl-card">
        {state === 'busy' && <IconSpinner size={18} />}
        {state === 'done' && <span className="dl-icon" aria-hidden="true">✓</span>}
        {state === 'error' && <span className="dl-icon" aria-hidden="true">!</span>}
        <span className="dl-text">{text}</span>
        {state !== 'busy' && (
          <button type="button" className="dl-close" aria-label="Close" onClick={onClose}>
            <IconX size={14} />
          </button>
        )}
      </div>
    </div>,
    document.body
  );
}
