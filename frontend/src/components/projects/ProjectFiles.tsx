import React, { useCallback, useEffect, useId, useRef, useState } from 'react';
import { FilePlus2, FileText, Loader2, Pencil, RefreshCw, Save } from 'lucide-react';
import {
  getProjectFile,
  projectErrorMessage,
  putProjectFile,
  stripFrontMatter,
  validateFilePath,
  withExitConfirm,
  type ProjectFile,
  type ProjectFileContent,
} from '../../api/projects';
import { errorCode } from '../../api/http';
import { useConfirm } from '../../hooks/useConfirm';
import { ConfirmDialog } from '../ConfirmDialog';
import { MarkdownRenderer } from '../MarkdownRenderer';
import { saveButtonClass, secondaryButtonClass } from '../settings/channels/channelStyles';
import { inputClass, labelClass } from '../settings/providers/providerStyles';

interface Props {
  slug: string;
  /** `null`: il runner non ha risposto, `filesError` dice perché. */
  files: ProjectFile[] | null;
  filesError: string | null;
  /** Un file è stato salvato: il progetto si rilegge (elenco dei file, eventi). */
  onSaved: () => void;
  /** Un file solo, già aperto e senza elenco: la scheda del progetto. */
  only?: { path: string; title: string; template: () => string };
}

const formatSize = (bytes: number) => (bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1).replace('.', ',')} KB`);

/** Il testo di un file che non è Markdown, e quello della versione del runner dopo un conflitto. */
const PlainText: React.FC<{ text: string }> = ({ text }) => (
  <pre className="p-2 rounded-lg bg-bg/60 border border-border font-mono text-[11px] text-fg whitespace-pre-wrap [overflow-wrap:anywhere]">{text}</pre>
);

/** I file del progetto: elenco piatto, lettura in Markdown, modifica con `etag` e creazione di un file nuovo. */
export const ProjectFiles: React.FC<Props> = ({ slug, files, filesError, onSaved, only }) => {
  const id = useId();
  const { confirm, dialog } = useConfirm();
  // `isNew`: il file non esiste ancora, si crea al primo "Salva" con `etag: null`
  const [selected, setSelected] = useState<{ path: string; isNew: boolean } | null>(null);
  const [loaded, setLoaded] = useState<ProjectFileContent | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  // L'etag con cui si salva: quello letto aprendo il file, o quello riletto dopo un conflitto
  const [baseEtag, setBaseEtag] = useState<string | null>(null);
  const [remote, setRemote] = useState<ProjectFileContent | null>(null);
  const [conflict, setConflict] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [pushFailed, setPushFailed] = useState<string | null>(null);
  const [newOpen, setNewOpen] = useState(false);
  const [newPath, setNewPath] = useState('');
  const [newError, setNewError] = useState<string | null>(null);
  // Chi apre un file mentre un altro si sta caricando ha la precedenza: la risposta vecchia si scarta
  const openSeq = useRef(0);

  const dirty = editing && loaded !== null && draft !== loaded.content;

  const resetEditing = () => {
    setEditing(false);
    setConflict(false);
    setRemote(null);
    setSaveError(null);
  };

  const leave = async (): Promise<boolean> => !dirty || (await confirm({ message: 'Hai modifiche non salvate: le scarto?', confirmLabel: 'Scarta' }));

  const open = useCallback(
    async (path: string) => {
      const seq = ++openSeq.current;
      setSelected({ path, isNew: false });
      setLoaded(null);
      setLoadError(null);
      setLoading(true);
      setPushFailed(null);
      resetEditing();
      try {
        const file = await getProjectFile(slug, path);
        if (seq === openSeq.current) setLoaded(file);
      } catch (err) {
        if (seq === openSeq.current) setLoadError(projectErrorMessage(err, 'File non caricato'));
      } finally {
        if (seq === openSeq.current) setLoading(false);
      }
    },
    [slug],
  );

  // Il file solo si apre da sé, e si rilegge quando cambia sul runner (a fine lavoro la scheda cambia); mai mentre si scrive
  const onlyPath = only?.path;
  const present = files?.find((f) => f.path === onlyPath);
  const presentEtag = present?.etag;
  const loadedEtag = loaded?.etag;
  const seenEtag = useRef<string | null>(null);
  useEffect(() => {
    if (!onlyPath || !presentEtag || editing || seenEtag.current === presentEtag) return;
    seenEtag.current = presentEtag;
    if (loadedEtag !== presentEtag) void open(onlyPath);
  }, [onlyPath, presentEtag, loadedEtag, editing, open]);

  const [creating, setCreating] = useState(false);
  const create = async () => {
    if (!only) return;
    setCreating(true);
    setSaveError(null);
    try {
      const content = only.template();
      const done = await withExitConfirm(
        (allowExit) => putProjectFile(slug, only.path, { content, etag: null, ...(allowExit ? { allow_exit: true } : {}) }),
        (message) => confirm({ message, confirmLabel: 'Salva lo stesso' }),
      );
      if (!done) return;
      seenEtag.current = done.etag;
      setSelected({ path: only.path, isNew: false });
      setLoaded({ path: only.path, content, size: content.length, etag: done.etag });
      setPushFailed(done.pushed ? null : done.push_error || '');
      onSaved();
    } catch (err) {
      setSaveError(errorCode(err) === 'conflict' ? 'La scheda esiste già.' : projectErrorMessage(err, 'Scheda non creata'));
      if (errorCode(err) === 'conflict') onSaved();
    } finally {
      setCreating(false);
    }
  };

  const edit = () => {
    if (!loaded) return;
    setDraft(loaded.content);
    setBaseEtag(loaded.etag);
    setSaveError(null);
    setEditing(true);
  };

  const cancelEdit = () => {
    resetEditing();
    if (selected?.isNew) {
      setSelected(null);
      setLoaded(null);
    }
  };

  const save = async () => {
    if (!selected) return;
    setSaving(true);
    setSaveError(null);
    const etag = selected.isNew ? null : baseEtag;
    try {
      const done = await withExitConfirm(
        (allowExit) => putProjectFile(slug, selected.path, { content: draft, etag, ...(allowExit ? { allow_exit: true } : {}) }),
        (message) => confirm({ message, confirmLabel: 'Salva lo stesso' }),
      );
      if (!done) return;
      setLoaded({ path: selected.path, content: draft, size: new TextEncoder().encode(draft).length, etag: done.etag });
      setSelected({ path: selected.path, isNew: false });
      setPushFailed(done.pushed ? null : done.push_error || '');
      resetEditing();
      onSaved();
    } catch (err) {
      if (errorCode(err) === 'conflict') {
        setConflict(true);
        setSaveError(selected.isNew ? 'Esiste già un file con questo percorso: aprilo dall\'elenco.' : projectErrorMessage(err));
      } else {
        setSaveError(projectErrorMessage(err, 'File non salvato'));
      }
    } finally {
      setSaving(false);
    }
  };

  // Dopo un conflitto: rilegge il file del runner e prende il suo etag, senza toccare il testo scritto
  const reload = async () => {
    if (!selected) return;
    setSaving(true);
    try {
      const fresh = await getProjectFile(slug, selected.path);
      setRemote(fresh);
      setBaseEtag(fresh.etag);
      setConflict(false);
      setSaveError(null);
    } catch (err) {
      setSaveError(projectErrorMessage(err, 'File non ricaricato'));
    } finally {
      setSaving(false);
    }
  };

  const startNew = async () => {
    const path = newPath.trim();
    const problem = validateFilePath(path) ?? (files?.some((f) => f.path === path) ? 'Esiste già un file con questo percorso.' : null);
    setNewError(problem);
    if (problem || !(await leave())) return;
    openSeq.current++;
    setSelected({ path, isNew: true });
    setLoaded({ path, content: '', size: 0, etag: '' });
    setLoadError(null);
    setLoading(false);
    setPushFailed(null);
    setConflict(false);
    setRemote(null);
    setSaveError(null);
    setDraft('');
    setBaseEtag(null);
    setEditing(true);
    setNewOpen(false);
    setNewPath('');
  };

  const isMarkdown = selected?.path.endsWith('.md');

  const pushNotice = pushFailed !== null && (
    <p role="status" title={pushFailed || undefined} className="text-xs text-fg-muted">
      Salvato, push non riuscito: riprovo alla prossima scrittura
    </p>
  );

  if (only) {
    return (
      <section aria-label={only.title} className="stack-y-2">
        <ConfirmDialog {...dialog} />
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">{only.title}</h3>
        {!files && <p className="text-xs text-fg-muted">La scheda non è raggiungibile finché il runner non risponde.</p>}
        {selected ? (
          viewer()
        ) : (
          files &&
          !present && (
            <div className="stack-y-2">
              <p className="text-xs text-fg-muted">Il progetto non ha ancora una scheda: serve a passare il lavoro fra te e gli agenti.</p>
              <button type="button" onClick={() => void create()} disabled={creating} className={secondaryButtonClass}>
                {creating ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <FilePlus2 size={12} aria-hidden="true" />} Crea la scheda
              </button>
              {saveError && (
                <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
                  {saveError}
                </p>
              )}
            </div>
          )
        )}
        {pushNotice}
      </section>
    );
  }

  return (
    <section aria-label="File del progetto" className="stack-y-2">
      <ConfirmDialog {...dialog} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-semibold text-fg-muted uppercase tracking-wide">File</h3>
        {files && !newOpen && (
          <button type="button" onClick={() => setNewOpen(true)} className={secondaryButtonClass}>
            <FilePlus2 size={12} aria-hidden="true" /> Nuovo file
          </button>
        )}
      </div>

      {newOpen && (
        <form
          aria-label="Nuovo file"
          onSubmit={(e) => {
            e.preventDefault();
            void startNew();
          }}
          className="rounded-xl border border-border bg-bg/40 p-3 stack-y-2"
        >
          <label htmlFor={`${id}-path`} className={labelClass}>
            Percorso del file
          </label>
          <input
            id={`${id}-path`}
            type="text"
            value={newPath}
            autoCapitalize="none"
            spellCheck={false}
            placeholder="ricerca/fonti.md"
            aria-invalid={newError !== null}
            aria-describedby={newError ? `${id}-path-error` : undefined}
            onChange={(e) => {
              setNewPath(e.target.value);
              setNewError(null);
            }}
            className={`${inputClass} font-mono`}
          />
          {newError && (
            <p id={`${id}-path-error`} role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
              {newError}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button type="submit" className={saveButtonClass}>
              Crea il file
            </button>
            <button
              type="button"
              onClick={() => {
                setNewOpen(false);
                setNewPath('');
                setNewError(null);
              }}
              className={secondaryButtonClass}
            >
              Annulla
            </button>
          </div>
        </form>
      )}

      {filesError && (
        <p role="alert" className="text-xs text-amber-300 [overflow-wrap:anywhere]">
          I file non sono raggiungibili: {filesError}
        </p>
      )}
      {files && files.length === 0 && <p className="text-xs text-fg-muted">Nessun file.</p>}

      {files && files.length > 0 && (
        <div className="flex flex-col md:flex-row gap-3 min-w-0">
          <ul aria-label="Elenco dei file" className="md:w-60 md:shrink-0 stack-y-1 min-w-0">
            {files.map((f) => (
              <li key={f.path}>
                <button
                  type="button"
                  onClick={async () => {
                    if (selected?.path === f.path && !selected.isNew) return;
                    if (await leave()) void open(f.path);
                  }}
                  aria-current={selected?.path === f.path ? 'true' : undefined}
                  className={`w-full text-left px-2 py-1.5 rounded-lg border text-xs flex items-start gap-1.5 cursor-pointer ${
                    selected?.path === f.path ? 'border-accent bg-accent/10 text-fg' : 'border-border text-fg-muted hover:text-fg hover:bg-panel-hover'
                  }`}
                >
                  <FileText size={12} className="shrink-0 mt-0.5" aria-hidden="true" />
                  <span className="min-w-0 [overflow-wrap:anywhere]">
                    {f.path} <span className="text-fg-muted">({formatSize(f.size)})</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <div className="flex-1 min-w-0 stack-y-2">{viewer()}</div>
        </div>
      )}
      {/* Un file nuovo in un progetto ancora senza file (o col runner spento) si scrive comunque qui */}
      {(!files || files.length === 0) && selected?.isNew && <div className="stack-y-2">{viewer()}</div>}
      {pushNotice}
    </section>
  );

  function viewer() {
    if (!selected) return <p className="text-xs text-fg-muted">Scegli un file da leggere.</p>;
    return (
      <div className="stack-y-2 min-w-0">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="text-xs font-mono text-fg [overflow-wrap:anywhere]">{selected.path}</h4>
          {!editing && loaded && (
            <button type="button" onClick={edit} className={secondaryButtonClass}>
              <Pencil size={12} aria-hidden="true" /> Modifica
            </button>
          )}
        </div>
        {loading && (
          <p className="flex items-center gap-1.5 text-xs text-fg-muted">
            <Loader2 size={12} className="animate-spin" aria-hidden="true" /> Carico il file...
          </p>
        )}
        {loadError && (
          <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
            {loadError}
          </p>
        )}
        {!editing && loaded && (
          <div className="min-w-0 overflow-x-auto rounded-lg border border-border bg-panel/40 p-2 sm:p-3">
            {loaded.content === '' ? (
              <p className="text-xs text-fg-muted">Il file è vuoto.</p>
            ) : isMarkdown ? (
              <MarkdownRenderer content={only ? stripFrontMatter(loaded.content) : loaded.content} />
            ) : (
              <PlainText text={loaded.content} />
            )}
          </div>
        )}
        {editing && (
          <div className="stack-y-2">
            <label htmlFor={`${id}-content`} className={labelClass}>
              Contenuto
            </label>
            <textarea
              id={`${id}-content`}
              value={draft}
              rows={14}
              disabled={saving}
              spellCheck={false}
              onChange={(e) => setDraft(e.target.value)}
              className={`${inputClass} font-mono resize-y`}
            />
            {saveError && (
              <p role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
                {saveError}
              </p>
            )}
            {remote && (
              <details className="text-xs">
                <summary className="cursor-pointer text-fg-muted hover:text-fg">Versione attuale sul runner</summary>
                <div className="mt-1">
                  <PlainText text={remote.content} />
                </div>
              </details>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => void save()} disabled={saving} className={saveButtonClass}>
                {saving ? <Loader2 size={12} className="animate-spin" aria-hidden="true" /> : <Save size={12} aria-hidden="true" />} Salva
              </button>
              {conflict && !selected.isNew && (
                <button type="button" onClick={() => void reload()} disabled={saving} className={secondaryButtonClass}>
                  <RefreshCw size={12} aria-hidden="true" /> Ricarica
                </button>
              )}
              <button type="button" onClick={cancelEdit} disabled={saving} className={secondaryButtonClass}>
                Annulla
              </button>
            </div>
          </div>
        )}
      </div>
    );
  }
};
