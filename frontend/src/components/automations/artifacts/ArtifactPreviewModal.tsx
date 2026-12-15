import React, { useEffect, useRef, useState } from 'react';
import { Download, Maximize2, Minimize2, RefreshCw, X } from 'lucide-react';
import { getArtifactDetails, type AutomationArtifact } from '../../../api/artifacts';
import { useModalFocus } from '../../../hooks/useModalFocus';
import { artifactKind, downloadArtifact, KIND_LABELS } from '../../../utils/artifactFiles';
import { formatApiError } from '../../../utils/error';
import { ArtifactPreview } from './ArtifactPreview';

interface ArtifactPreviewModalProps {
  artifactId: string;
  /** Il titolo da mostrare mentre il contenuto si carica. */
  title?: string;
  onClose: () => void;
}

/** L'anteprima di un artefatto in una finestra, anche a schermo intero: su 390 px occupa tutto lo schermo. */
export const ArtifactPreviewModal: React.FC<ArtifactPreviewModalProps> = ({ artifactId, title, onClose }) => {
  const [artifact, setArtifact] = useState<AutomationArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const [downloaded, setDownloaded] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(dialogRef, { onClose });

  useEffect(() => {
    let active = true;
    getArtifactDetails(artifactId)
      .then((detail) => active && setArtifact(detail))
      .catch((err) => active && setError(formatApiError(err, "Impossibile caricare l'artefatto.")));
    return () => {
      active = false;
    };
  }, [artifactId]);

  const heading = artifact?.title || artifact?.name || title || 'Artefatto';
  const iconButton =
    'p-1.5 rounded-xl border border-border/80 bg-panel hover:bg-panel-header text-fg-muted hover:text-fg transition cursor-pointer';

  return (
    <div
      className={`fixed inset-0 z-50 bg-black/70 backdrop-blur-xs flex items-stretch sm:items-center justify-center animate-in fade-in duration-200 ${
        fullscreen ? 'p-0' : 'p-0 sm:p-4'
      }`}
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={`Anteprima: ${heading}`}
        data-fullscreen={fullscreen}
        onClick={(e) => e.stopPropagation()}
        className={`flex flex-col bg-panel border border-border shadow-2xl w-full min-h-0 overflow-hidden ${
          fullscreen ? 'h-full rounded-none' : 'h-full sm:h-[85vh] sm:max-w-4xl sm:rounded-2xl'
        }`}
      >
        <div className="flex items-center gap-2 p-2.5 sm:p-3 border-b border-border bg-panel-header/60 shrink-0">
          <div className="min-w-0 flex-1">
            <h3 className="text-sm font-semibold text-fg truncate">{heading}</h3>
            {artifact && <p className="text-[11px] text-fg-muted truncate">{KIND_LABELS[artifactKind(artifact)]}</p>}
          </div>
          {downloaded && (
            <span role="status" className="hidden sm:inline text-xs text-fg-muted truncate max-w-[10rem]">
              Scaricato {downloaded}
            </span>
          )}
          <button
            type="button"
            className={iconButton}
            disabled={!artifact}
            onClick={() => artifact && setDownloaded(downloadArtifact(artifact))}
            title="Scarica il file"
            aria-label="Scarica il file"
          >
            <Download size={14} aria-hidden="true" />
          </button>
          <button
            type="button"
            className={iconButton}
            onClick={() => setFullscreen((v) => !v)}
            aria-pressed={fullscreen}
            title={fullscreen ? 'Riduci' : 'Schermo intero'}
            aria-label={fullscreen ? 'Riduci' : 'Schermo intero'}
          >
            {fullscreen ? <Minimize2 size={14} aria-hidden="true" /> : <Maximize2 size={14} aria-hidden="true" />}
          </button>
          <button type="button" className={iconButton} onClick={onClose} title="Chiudi" aria-label="Chiudi l'anteprima">
            <X size={14} aria-hidden="true" />
          </button>
        </div>

        <div className="flex-1 min-h-0 overflow-auto p-2.5 sm:p-4 flex flex-col">
          {error ? (
            <p role="alert" className="text-xs text-rose-300">
              {error}
            </p>
          ) : !artifact ? (
            <p role="status" className="flex items-center gap-2 text-xs text-fg-muted">
              <RefreshCw size={14} className="animate-spin text-accent-text" aria-hidden="true" /> Carico l&apos;artefatto…
            </p>
          ) : (
            <ArtifactPreview artifact={artifact} className="flex-1" />
          )}
        </div>
      </div>
    </div>
  );
};
