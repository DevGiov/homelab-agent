import React, { useEffect, useState } from 'react';
import { Braces, Download, Eye, ExternalLink, File, FileCode, FileText, Image, Table, type LucideIcon } from 'lucide-react';
import { getArtifactDetails, type AutomationArtifact } from '../../../api/artifacts';
import { navigate } from '../../../hooks/useRoute';
import {
  artifactKind,
  downloadArtifact,
  formatSize,
  KIND_LABELS,
  savedArtifacts,
  type ArtifactKind,
  type SavedArtifactRef,
} from '../../../utils/artifactFiles';
import { formatRoute, isPlainClick, type Route } from '../../../utils/route';
import { ArtifactPreviewModal } from './ArtifactPreviewModal';

const KIND_ICONS: Record<ArtifactKind, LucideIcon> = {
  html: FileCode,
  markdown: FileText,
  json: Braces,
  csv: Table,
  svg: Image,
  text: File,
};

const button =
  'inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-border/80 bg-panel hover:bg-panel-header text-xs text-fg font-medium transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed';

/**
 * La scheda di un artefatto salvato dal turno: tipo, titolo e dimensione, con anteprima, download e il link
 * all'artefatto nell'archivio. I dati vengono dal backend (senza il testo); se l'artefatto non c'è più la scheda lo dice.
 */
export const ArtifactCard: React.FC<{ reference: SavedArtifactRef }> = ({ reference }) => {
  const [artifact, setArtifact] = useState<AutomationArtifact | null>(null);
  const [gone, setGone] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const id = reference.artifact_id;

  useEffect(() => {
    let active = true;
    getArtifactDetails(id, { content: false })
      .then((detail) => active && setArtifact(detail))
      .catch(() => active && setGone(true));
    return () => {
      active = false;
    };
  }, [id]);

  const title = artifact?.title || artifact?.name || reference.title || 'Artefatto';
  // Finché la scheda non è arrivata il tipo si legge dal risultato del tool
  const kind = artifactKind(artifact ?? { name: title, storage_uri: '', mime_type: reference.mime_type });
  const Icon = KIND_ICONS[kind];
  const size = formatSize(artifact?.size ?? reference.size);
  const archiveRoute: Route = { view: 'automations', artifactId: id };

  const download = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const full = await getArtifactDetails(id);
      setMessage(`Scaricato ${downloadArtifact(full)}`);
    } catch {
      setMessage('Download non riuscito.');
    } finally {
      setBusy(false);
    }
  };

  if (gone) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-border/60 bg-panel/40 p-2.5 text-xs text-fg-muted" data-testid="artifact-card" data-artifact-id={id}>
        <File size={16} aria-hidden="true" className="shrink-0" />
        <span className="min-w-0 [overflow-wrap:anywhere]">«{title}» non è più disponibile: è stato eliminato dall&apos;archivio.</span>
      </div>
    );
  }

  return (
    <div className="rounded-xl border border-border bg-panel/70 p-2.5 sm:p-3 stack-y-2 min-w-0" data-testid="artifact-card" data-artifact-id={id}>
      <div className="flex items-start gap-2.5 min-w-0">
        <div className="w-8 h-8 rounded-lg bg-accent/15 border border-accent/30 text-accent-text flex items-center justify-center shrink-0">
          <Icon size={16} aria-hidden="true" />
        </div>
        <div className="min-w-0">
          <p className="text-xs sm:text-sm font-semibold text-fg [overflow-wrap:anywhere] leading-snug">{title}</p>
          <p className="text-[11px] text-fg-muted">{[KIND_LABELS[kind], size].filter(Boolean).join(' · ')}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5">
        <button type="button" className={button} onClick={() => setPreviewing(true)} disabled={!artifact}>
          <Eye size={12} aria-hidden="true" /> Anteprima
        </button>
        <button type="button" className={button} onClick={() => void download()} disabled={!artifact || busy}>
          <Download size={12} aria-hidden="true" /> Scarica
        </button>
        <a
          href={formatRoute(archiveRoute)}
          onClick={(e) => {
            if (!isPlainClick(e)) return;
            e.preventDefault();
            navigate(archiveRoute);
          }}
          className={button}
        >
          <ExternalLink size={12} aria-hidden="true" /> Apri in Artefatti
        </a>
      </div>
      {message && (
        <p role="status" className="text-xs text-fg-muted">
          {message}
        </p>
      )}
      {previewing && <ArtifactPreviewModal artifactId={id} title={title} onClose={() => setPreviewing(false)} />}
    </div>
  );
};

/** Le schede degli artefatti che i passi `save_artifact` della trace di un messaggio hanno salvato; niente se non ce ne sono. */
export const MessageArtifacts: React.FC<{ trace: Parameters<typeof savedArtifacts>[0] }> = ({ trace }) => {
  const refs = savedArtifacts(trace);
  if (refs.length === 0) return null;
  return (
    <div className="mt-3 stack-y-2" data-testid="message-artifacts" aria-label="Artefatti salvati">
      {refs.map((ref) => (
        <ArtifactCard key={ref.artifact_id} reference={ref} />
      ))}
    </div>
  );
};
