import React, { useCallback, useEffect, useRef, useState } from 'react';
import { BookOpen, FileText, Loader2, RefreshCw, Search, Trash2, Upload } from 'lucide-react';
import { deleteKbDocument, listKbDocuments, readKbDocumentAgain, searchKb, setKbDocumentSensitivity, uploadKbDocument, type KbDocument, type KbSearchResult } from '../api/kb';
import { SensitivitySelect } from './sensitivity/SensitivitySelect';
import type { SensitivityLevel } from '../utils/sensitivity';
import { formatApiError } from '../utils/error';

type Tab = 'docs' | 'search';

const PHOTOS = ['.jpg', '.jpeg', '.png', '.webp', '.heic', '.heif'];
const SUPPORTED = ['.md', '.txt', '.pdf', ...PHOTOS];
// Ogni quanto si riguarda l'elenco mentre il modello legge delle pagine
const READING_POLL_MS = 4000;

const pages = (n: number) => (n === 1 ? '1 pagina' : `${n} pagine`);

/** Knowledge base: documenti caricati e ricerca per significato nei loro passaggi. I fatti stanno nella vista Memoria. */
export const KnowledgePanel: React.FC = () => {
  const [tab, setTab] = useState<Tab>('docs');
  const [docs, setDocs] = useState<KbDocument[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<KbSearchResult[]>([]);
  const [searched, setSearched] = useState('');
  const [isSearching, setIsSearching] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // Etichetta dei documenti caricati da qui: decide dove possono andare i loro passaggi quando la ricerca li trova
  const [uploadLevel, setUploadLevel] = useState<SensitivityLevel>('internal');

  const refresh = useCallback(async () => {
    setIsLoading(true);
    try {
      setDocs(await listKbDocuments());
    } catch {
      setDocs([]);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const isReading = docs.some((d) => d.reading?.pending);
  useEffect(() => {
    if (!isReading) return;
    // Un aggiornamento non riuscito lascia l'elenco com'è: si riprova al giro dopo
    const timer = setInterval(() => listKbDocuments().then(setDocs, () => undefined), READING_POLL_MS);
    return () => clearInterval(timer);
  }, [isReading]);

  const handleFileUpload = async (file: File) => {
    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase();
    if (!SUPPORTED.includes(ext)) {
      setUploadMsg('Formato non supportato. Usa file .md, .txt, .pdf o una foto.');
      return;
    }
    setIsUploading(true);
    setUploadMsg(null);
    try {
      const res = await uploadKbDocument(file, uploadLevel);
      const saved = res.filename === file.name ? 'Documento caricato' : `Caricato come «${res.filename}»`;
      setUploadMsg(
        res.pages_to_read
          ? `${saved}: ${pages(res.pages_to_read)} da leggere come immagini. Lo fa il modello di casa, puoi chiudere.`
          : `${saved}: ${res.chunks_indexed} chunk indicizzati.`
      );
      await refresh();
    } catch (e) {
      setUploadMsg(`Errore: ${formatApiError(e)}`);
    } finally {
      setIsUploading(false);
      setTimeout(() => setUploadMsg(null), 8000);
    }
  };

  const handleReadAgain = async (filename: string) => {
    try {
      await readKbDocumentAgain(filename);
      await refresh();
    } catch (e) {
      setUploadMsg(`Errore: ${formatApiError(e)}`);
    }
  };

  const handleSetLevel = async (filename: string, level: SensitivityLevel) => {
    try {
      await setKbDocumentSensitivity(filename, level);
      await refresh();
    } catch (e) {
      setUploadMsg(`Errore: ${formatApiError(e)}`);
    }
  };

  const handleDeleteDoc = async (filename: string) => {
    try {
      await deleteKbDocument(filename);
      await refresh();
    } catch (e) {
      setUploadMsg(`Errore: ${formatApiError(e)}`);
    }
  };

  const handleSearch = async () => {
    const text = query.trim();
    if (!text) return;
    setIsSearching(true);
    try {
      setResults(await searchKb(text, 8));
    } catch {
      setResults([]);
    } finally {
      setSearched(text);
      setIsSearching(false);
    }
  };

  const tabClass = (active: boolean) =>
    `flex-1 px-1.5 py-1 rounded-md text-xs font-semibold transition flex items-center justify-center gap-1 cursor-pointer ${
      active ? 'bg-accent/20 text-accent-text border border-accent/30 shadow-xs' : 'text-fg-muted hover:text-fg'
    }`;

  return (
    <div className="glass-card border border-border rounded-xl p-3.5 stack-y-3">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2 text-fg-muted text-xs">
          <BookOpen size={14} className="text-accent-text" />
          <span className="font-medium text-fg">Knowledge base</span>
        </div>
        <button onClick={refresh} className="p-1 text-fg-muted hover:text-fg transition rounded-sm cursor-pointer" title="Aggiorna">
          <RefreshCw size={12} className={isLoading ? 'animate-spin' : ''} />
        </button>
      </div>

      <div className="flex gap-1 bg-panel rounded-lg p-0.5 border border-border/60">
        <button onClick={() => setTab('docs')} className={tabClass(tab === 'docs')}>
          <FileText size={10} />
          Documenti ({docs.length})
        </button>
        <button onClick={() => setTab('search')} className={tabClass(tab === 'search')}>
          <Search size={10} />
          Cerca
        </button>
      </div>

      {tab === 'docs' && (
        <div className="stack-y-2">
          <input
            ref={fileInputRef}
            type="file"
            accept={[...SUPPORTED, 'image/*'].join(',')}
            aria-label="Carica un documento"
            className="hidden"
            onChange={(e) => {
              if (e.target.files?.[0]) handleFileUpload(e.target.files[0]);
              e.target.value = '';
            }}
          />
          <button
            onClick={() => fileInputRef.current?.click()}
            disabled={isUploading}
            className="w-full flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg border border-dashed border-border text-xs text-fg-muted hover:border-accent hover:text-accent-text transition disabled:opacity-50 cursor-pointer"
          >
            {isUploading ? <Loader2 size={11} className="animate-spin" /> : <Upload size={11} />}
            Carica .md / .txt / .pdf / foto
          </button>
          <div className="flex items-center justify-between gap-2 text-xs text-fg-muted">
            <span>Etichetta dei nuovi documenti</span>
            <SensitivitySelect value={uploadLevel} onChange={setUploadLevel} label="Etichetta dei nuovi documenti" />
          </div>
          {uploadMsg && (
            <p role="status" className="text-xs text-fg-muted italic">
              {uploadMsg}
            </p>
          )}

          <div className="max-h-60 overflow-y-auto stack-y-1.5 pr-0.5 custom-scrollbar">
            {docs.length === 0 && !isLoading && <p className="text-xs text-fg-muted italic py-2 text-center">Nessun documento indicizzato.</p>}
            {docs.map((doc) => (
              <div key={doc.filename} className="flex flex-wrap items-center justify-between gap-2 bg-panel-header/50 border border-border rounded-lg px-2.5 py-1.5 group">
                <div className="min-w-0 flex-1 flex items-center gap-1.5">
                  <FileText size={12} className="text-accent-text shrink-0" />
                  <span className="text-xs font-mono text-fg truncate">{doc.filename}</span>
                  <span className="text-xs text-fg-muted shrink-0">{doc.chunks}ch</span>
                </div>
                <SensitivitySelect
                  value={doc.sensitivity ?? 'internal'}
                  onChange={(level) => handleSetLevel(doc.filename, level)}
                  label={`Etichetta di ${doc.filename}`}
                />
                <button
                  onClick={() => handleDeleteDoc(doc.filename)}
                  className="can-hover:opacity-0 group-hover:opacity-100 focus-visible:opacity-100 p-1 text-fg-muted hover:text-rose-400 transition cursor-pointer"
                  title="Elimina documento"
                  aria-label={`Elimina il documento ${doc.filename}`}
                >
                  <Trash2 size={11} />
                </button>
                {doc.reading && <ReadingLine reading={doc.reading} onRetry={() => handleReadAgain(doc.filename)} />}
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'search' && (
        <div className="stack-y-2">
          <div className="flex gap-1 items-center">
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
              placeholder="Cerca nei documenti per significato…"
              className="flex-1 bg-input-bg border border-input-border rounded-lg px-2 py-1 text-xs text-fg focus:border-accent"
            />
            <button
              onClick={handleSearch}
              disabled={isSearching || !query.trim()}
              className="px-2 py-1 rounded-lg bg-accent/20 border border-accent/40 text-accent-text hover:bg-accent/25 transition disabled:opacity-50 cursor-pointer"
              title="Cerca"
            >
              {isSearching ? <Loader2 size={11} className="animate-spin" /> : <Search size={11} />}
            </button>
          </div>

          <div className="max-h-60 overflow-y-auto stack-y-1.5 pr-0.5 custom-scrollbar">
            {results.map((r) => (
              <div key={r.filename} className="bg-panel-header/50 border border-border rounded-lg p-2 stack-y-1">
                <div className="flex items-center justify-between gap-1 text-xs">
                  <span className="font-mono text-fg truncate">{r.filename}</span>
                  <span className="text-fg-muted tabular-nums shrink-0">{Math.round(r.chunks[0].score * 100)}%</span>
                </div>
                {r.chunks.slice(0, 2).map((c, i) => (
                  <p key={i} className="text-xs text-fg-muted leading-snug line-clamp-3">
                    {(c.page || c.read_from_image) && (
                      <span className="text-fg">{[c.page && `pag. ${c.page}`, c.read_from_image && 'da un’immagine'].filter(Boolean).join(', ')} · </span>
                    )}
                    {c.content}
                  </p>
                ))}
              </div>
            ))}
            {results.length === 0 && !isSearching && searched && (
              <p className="text-xs text-fg-muted italic py-2 text-center">Nessun risultato per "{searched}".</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

/** A che punto è la lettura delle pagine che sono immagini, e cosa non è riuscito. */
const ReadingLine: React.FC<{ reading: NonNullable<KbDocument['reading']>; onRetry: () => void }> = ({ reading, onRetry }) => {
  const { total, pending, failed, waiting } = reading;
  return (
    <p className="basis-full text-xs text-fg-muted flex flex-wrap items-center gap-x-1.5">
      {pending > 0 && (
        <span>
          Lette {total - pending - failed} di {pages(total)}
          {waiting ? `, in attesa: ${waiting}` : '…'}
        </span>
      )}
      {failed > 0 && (
        <span>
          {failed === 1 ? '1 pagina non letta' : `${failed} pagine non lette`}{' '}
          <button onClick={onRetry} className="underline text-accent-text cursor-pointer">
            Riprova
          </button>
        </span>
      )}
    </p>
  );
};
