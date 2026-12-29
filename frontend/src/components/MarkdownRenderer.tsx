import React, { Suspense, createContext, lazy, memo, useContext, useEffect, useState } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Copy, Check, ExternalLink, Calendar, ImageOff } from 'lucide-react';
import { ErrorBoundary } from './ErrorBoundary';
import type { RehypePlugins } from './highlightPlugins';
import { shallowestHeading } from '../utils/headings';
import { fenceIsClosed } from '../utils/fence';
import { navigate } from '../hooks/useRoute';
import { formatRoute, isPlainClick } from '../utils/route';
import { isLocalImageSource } from '../utils/imageSource';

const ProxiedImage = lazy(() => import('./ProxiedImage').then((m) => ({ default: m.ProxiedImage })));
const AutomationProposalCard = lazy(() =>
  import('./automations/AutomationProposalCard').then((m) => ({ default: m.AutomationProposalCard })),
);

// Grafici e diagrammi si caricano solo quando la risposta ne ha uno: Mermaid pesa centinaia di kB
const ChartBlock = lazy(() => import('./charts/ChartBlock'));
const MermaidDiagram = lazy(() => import('./charts/MermaidDiagram'));

let loadedHighlight: RehypePlugins | null = null;
let highlightRequest: Promise<RehypePlugins> | null = null;

/** Carica highlight.js solo quando il contenuto ha un blocco di codice; finché non arriva il codice resta senza colori. */
function useHighlightPlugins(content: string): RehypePlugins | undefined {
  const [plugins, setPlugins] = useState(loadedHighlight);
  const needed = content.includes('```') || content.includes('~~~');

  useEffect(() => {
    if (!needed || plugins) return;
    let active = true;
    highlightRequest ??= import('./highlightPlugins').then((m) => (loadedHighlight = m.highlightPlugins));
    highlightRequest.then((p) => active && setPlugins(p)).catch((err) => console.warn('highlight.js non caricato:', err));
    return () => {
      active = false;
    };
  }, [needed, plugins]);

  return plugins ?? undefined;
}

const HEADING_STYLES: Record<number, string> = {
  1: 'text-base sm:text-lg font-bold text-fg mt-3 mb-2 pb-1 border-b border-border',
  2: 'text-sm sm:text-base font-semibold text-fg/90 mt-2.5 mb-1.5 pb-0.5 border-b border-border/60',
  3: 'text-xs sm:text-sm font-semibold text-accent-text mt-2 mb-1',
};

/** Il testo intero della risposta, per sapere se il recinto di un blocco è chiuso. */
const ContentContext = createContext('');
/** Vero per la pagina di un ospite: niente che chiami il backend o carichi da un altro host. */
const SandboxContext = createContext(false);
/** Di quanto scendono i titoli della risposta (vedi `heading`). */
const HeadingShiftContext = createContext(0);

/**
 * Titoli del testo: nella pagina stanno sotto il titolo della vista (h2), quindi il più alto diventa h3 e gli altri
 * seguono, qualunque sia il livello da cui parte il testo. L'aspetto resta quello del livello scritto.
 */
const heading = (written: number) =>
  function MarkdownHeading({ children }: { children?: React.ReactNode }) {
    const shift = useContext(HeadingShiftContext);
    return React.createElement(`h${Math.min(6, written + shift)}`, { className: HEADING_STYLES[written] }, children);
  };

/**
 * Come si disegna ogni elemento del testo. Sta fuori dal componente: con funzioni nuove a ogni disegno React ricostruirebbe
 * tutta la risposta a ogni parola che arriva, e un telefono non sta al passo (si perderebbe anche il tasto "Dati" di un grafico,
 * o il testo sotto il dito di chi scorre).
 */
const COMPONENTS: Components = {
  h1: heading(1), h2: heading(2), h3: heading(3), h4: heading(4), h5: heading(5), h6: heading(6),

  // Styled Paragraphs
  p: ({ children }) => (
    <p className="leading-relaxed text-xs sm:text-sm sm:leading-5 text-fg/90 mb-2 font-sans">
      {children}
    </p>
  ),

  // Styled Unordered & Ordered Lists
  ul: ({ children }) => (
    <ul className="list-disc list-inside stack-y-1 my-2 text-xs sm:text-sm text-fg/80 pl-1">
      {children}
    </ul>
  ),
  ol: ({ children }) => (
    <ol className="list-decimal list-inside stack-y-1 my-2 text-xs sm:text-sm text-fg/80 pl-1">
      {children}
    </ol>
  ),
  li: ({ children }) => (
    <li className="leading-normal">{children}</li>
  ),

  // Styled Blockquotes
  blockquote: ({ children }) => (
    <blockquote className="border-accent bg-panel/50 px-3 py-1.5 my-2 rounded-r-lg text-xs sm:text-sm text-fg/80 italic backdrop-blur-xs">
      {children}
    </blockquote>
  ),

  // Styled Hyperlinks & Event Anchors
  a: function MarkdownLink({ href, children }) {
    const sandboxed = useContext(SandboxContext);
    if (sandboxed && href?.startsWith('#')) return <span>{children}</span>;
    // #event-<uid> scritto dall'agente: un link alla URL del calendario con l'evento, apribile anche in un'altra scheda
    if (href?.startsWith('#event-')) {
      const route = { view: 'calendar', eventUid: href.slice('#event-'.length) } as const;
      return (
        <a
          href={formatRoute(route)}
          onClick={(e) => {
            if (!isPlainClick(e)) return;
            e.preventDefault();
            navigate(route);
          }}
          className="inline-flex items-center gap-1 text-accent-text hover:underline underline-offset-2 transition font-medium cursor-pointer"
          title="Apri nel Calendario"
        >
          <Calendar size={12} className="inline shrink-0" aria-hidden="true" />
          <span>{children}</span>
        </a>
      );
    }
    return (
      // In linea, non inline-flex: un link lungo va a capo come il testo invece di allargare il fumetto
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-accent-text hover:underline underline-offset-2 transition font-medium"
      >
        {children}
        <ExternalLink size={11} className="inline ml-0.5 align-[-1px]" aria-hidden="true" />
      </a>
    );
  },

  // Immagini: quelle dell'app si caricano; quelle di un altro host le scarica il backend, solo da un host ammesso
  // (W25), perché un'immagine caricata dal browser porterebbe al suo host l'indirizzo dell'utente e quello che c'è
  // nell'URL, anche dati privati scritti dal modello su istruzione di una pagina letta (ISS-74)
  img: function MarkdownImage({ src, alt }) {
    const sandboxed = useContext(SandboxContext);
    const source = sandboxed || typeof src !== 'string' ? undefined : src;
    if (isLocalImageSource(source)) {
      return <img src={source} alt={alt ?? ''} loading="lazy" className="max-w-full h-auto rounded-lg my-2" />;
    }
    if (source && /^https?:\/\//i.test(source.trim())) {
      return (
        <Suspense fallback={null}>
          <ProxiedImage src={source.trim()} alt={alt} />
        </Suspense>
      );
    }
    return (
      <span
        className="inline-flex items-center gap-1.5 flex-wrap px-2 py-1 my-1 rounded-lg border border-border bg-panel/50 text-xs text-fg-muted"
        data-testid="blocked-image"
      >
        <ImageOff size={12} className="shrink-0" aria-hidden="true" />
        <span>Immagine non caricata{alt ? `: ${alt}` : ''}</span>
      </span>
    );
  },

  // Styled GFM Tables
  table: ({ children }) => (
    <div
      tabIndex={0}
      role="group"
      aria-label="Tabella"
      className="overflow-x-auto my-3 rounded-xl border border-border shadow-xs bg-panel/40 backdrop-blur-md"
    >
      <table className="min-w-full w-max text-left text-xs border-collapse font-sans">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="bg-panel/70 text-fg font-semibold border-b border-border uppercase text-xs tracking-wider">
      {children}
    </thead>
  ),
  tbody: ({ children }) => (
    <tbody className="stack-divide-y stack-divide-border/60 text-fg/90">
      {children}
    </tbody>
  ),
  tr: ({ children }) => (
    <tr className="hover:bg-panel/40 transition-colors">
      {children}
    </tr>
  ),
  th: ({ children }) => (
    <th className="px-3 py-2 min-w-[7rem] max-w-[22rem] [overflow-wrap:break-word] font-medium text-accent-text">
      {children}
    </th>
  ),
  td: ({ children }) => (
    <td className="px-3 py-2 min-w-[7rem] max-w-[22rem] [overflow-wrap:break-word] text-xs leading-relaxed">
      {children}
    </td>
  ),

  code: MarkdownCode,
  pre: MarkdownPre,
};

interface MarkdownRendererProps {
  content: string;
  className?: string;
  /** Nessuna immagine, scheda o diagramma: ciò che il testo chiede resta testo o codice. */
  sandboxed?: boolean;
}

/** `memo`: durante lo streaming si ridisegna solo il testo che cambia, non i messaggi già scritti. */
export const MarkdownRenderer = memo(function MarkdownRenderer({ content, className = '', sandboxed = false }: MarkdownRendererProps) {
  const rehypePlugins = useHighlightPlugins(content);
  return (
    // overflow-wrap:anywhere: URL e parole senza spazi vanno a capo dentro il fumetto; i blocchi di codice no (white-space: pre),
    // scorrono nel loro riquadro. Le tabelle no: le loro celle tengono una larghezza minima e la tabella scorre di lato
    <div className={`markdown-body stack-y-2 text-fg [overflow-wrap:anywhere] ${className}`}>
      <SandboxContext.Provider value={sandboxed}>
      <ContentContext.Provider value={content}>
      <HeadingShiftContext.Provider value={3 - shallowestHeading(content)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={rehypePlugins}
        components={COMPONENTS}
      >
        {content}
      </ReactMarkdown>
      </HeadingShiftContext.Provider>
      </ContentContext.Provider>
      </SandboxContext.Provider>
    </div>
  );
});


const RICH_LANGUAGES = ['chart', 'mermaid'];

/** `pre` nativo, salvo per grafici e diagrammi: non stanno in un blocco a spaziatura fissa. */
function MarkdownPre({ node: _node, children, ...props }: React.ComponentProps<'pre'> & { node?: unknown }) {
  const className = React.isValidElement(children) ? String((children.props as { className?: string }).className ?? '') : '';
  if (RICH_LANGUAGES.some((lang) => className.includes(`language-${lang}`))) return <>{children}</>;
  return <pre {...props}>{children}</pre>;
}

function MarkdownCode({ node, className, children, ...props }: React.ComponentProps<'code'> & { node?: { position?: { start: { offset?: number }; end: { offset?: number } } } }) {
  const content = useContext(ContentContext);
  const sandboxed = useContext(SandboxContext);
  const match = /language-(\w+)/.exec(className || '');
  const rawText = extractText(children).replace(/\n$/, '');

  if (!match && !rawText.includes('\n')) {
    // Inline code snippet
    return (
      <code
        className="bg-panel/80 border border-border text-accent-text px-1.5 py-0.5 rounded-sm font-mono text-xs"
        {...props}
      >
        {children}
      </code>
    );
  }

  const lang = match ? match[1] : '';
  const isAutomationProposal =
    lang === 'automation_proposal' ||
    lang === 'automation' ||
    Boolean(className?.includes('automation_proposal') || className?.includes('automation-proposal'));

  if (isAutomationProposal && !sandboxed) {
    const rawBlock = (
      <CodeBlock language="json" rawCode={rawText}>
        {children}
      </CodeBlock>
    );
    return (
      <ErrorBoundary title="Errore anteprima automazione" fallback={rawBlock}>
        <Suspense fallback={rawBlock}>
          <AutomationProposalCard rawJson={rawText} />
        </Suspense>
      </ErrorBoundary>
    );
  }

  const rawBlock = (
    <CodeBlock language={lang} rawCode={rawText}>
      {children}
    </CodeBlock>
  );

  // Grafici e diagrammi solo a recinto chiuso: durante lo streaming resta il codice
  // Un diagramma Mermaid può chiedere immagini da fuori: per un ospite resta codice
  if (!sandboxed && (lang === 'chart' || lang === 'mermaid') && fenceIsClosed(content, node?.position?.start.offset, node?.position?.end.offset)) {
    const Block = lang === 'chart' ? ChartBlock : MermaidDiagram;
    return (
      <ErrorBoundary title="Errore nel disegno" fallback={rawBlock}>
        <Suspense fallback={rawBlock}>
          <Block code={rawText} source={rawBlock} />
        </Suspense>
      </ErrorBoundary>
    );
  }

  return rawBlock;
}

// Helper to extract text recursively from React nodes (avoids [object Object] from rehype AST)
function extractText(node: React.ReactNode): string {
  if (typeof node === 'string') return node;
  if (typeof node === 'number') return String(node);
  if (!node) return '';
  if (Array.isArray(node)) return node.map(extractText).join('');
  if (React.isValidElement(node) && node.props && (node.props as any).children) {
    return extractText((node.props as any).children);
  }
  return '';
}

// Helper Sub-component for Fenced Code Blocks with Copy Button
const CodeBlock: React.FC<{ language: string; rawCode: string; children: React.ReactNode }> = ({
  language,
  rawCode,
  children,
}) => {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    navigator.clipboard.writeText(rawCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="my-3 rounded-xl border border-border/80 bg-panel/70 backdrop-blur-md overflow-hidden shadow-xs font-mono text-xs">
      {/* Header bar */}
      <div className="bg-panel/90 border-b border-border/60 px-3 py-1.5 flex items-center justify-between text-fg-muted">
        <span className="text-xs font-semibold uppercase text-accent-text tracking-wider">
          {language || 'codice'}
        </span>
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 text-xs text-fg-muted hover:text-fg transition bg-panel/60 hover:bg-panel px-2 py-0.5 rounded-sm border border-border/60 cursor-pointer"
          title="Copia il codice negli appunti"
        >
          {copied ? (
            <>
              <Check size={11} className="text-emerald-400" />
              <span className="text-emerald-400 font-medium">Copiato!</span>
            </>
          ) : (
            <>
              <Copy size={11} />
              <span>Copia</span>
            </>
          )}
        </button>
      </div>

      {/* Il codice scorre in orizzontale nel suo riquadro, raggiungibile col Tab per scorrerlo da tastiera.
          Fondo e testo vengono da `.hljs` (index.css), scuri o chiari secondo il tema: niente classi di colore qui */}
      <pre className="p-3 leading-relaxed font-mono text-xs whitespace-pre hljs">
        <code
          tabIndex={0}
          role="group"
          aria-label={language ? `Codice ${language}` : 'Codice'}
          className={`hljs block overflow-x-auto ${language ? `language-${language}` : ''}`}
        >
          {children}
        </code>
      </pre>
    </div>
  );
};
