import React, { useContext, useEffect, useState } from 'react';
import { ThemeContext } from '../../theme/context';
import { peekDiagram, renderDiagram, type DiagramResult, type MermaidThemeKey } from './mermaidRender';

/** Il tema dell'app: dal provider, o dalla classe del body dove non c'è (test, pagine fuori dal provider). */
function useThemeKey(): MermaidThemeKey {
  const theme = useContext(ThemeContext);
  const dark = theme ? theme.themeDef.isDark : document.body.classList.contains('dark');
  return dark ? 'dark' : 'light';
}

/**
 * Diagramma Mermaid. `source` è il blocco di codice com'è: si vede mentre il diagramma si carica, se il testo ha un errore
 * e quando si preme "Codice".
 */
const MermaidDiagram: React.FC<{ code: string; source: React.ReactNode }> = ({ code, source }) => {
  const theme = useThemeKey();
  const [result, setResult] = useState<DiagramResult | undefined>(() => peekDiagram(code, theme));
  const [showCode, setShowCode] = useState(false);

  useEffect(() => {
    let active = true;
    const ready = peekDiagram(code, theme);
    setResult(ready);
    if (!ready) {
      renderDiagram(code, theme).then((r) => active && setResult(r));
    }
    return () => {
      active = false;
    };
  }, [code, theme]);

  if (!result) return <div aria-busy="true">{source}</div>;
  if ('error' in result) {
    return (
      <div>
        {source}
        <p className="-mt-1 mb-2 text-xs text-fg-muted" role="note">
          Diagramma non valido: ecco il codice.
        </p>
      </div>
    );
  }
  return (
    <figure className="my-3 rounded-2xl border border-border bg-panel/60 p-3 min-w-0 font-sans">
      <figcaption className="flex items-center justify-between mb-2">
        <span className="text-xs font-semibold text-fg">Diagramma</span>
        <button
          type="button"
          aria-pressed={showCode}
          onClick={() => setShowCode((v) => !v)}
          className={`text-xs px-2 py-0.5 rounded-sm border transition ${
            showCode ? 'border-accent text-accent-text bg-accent-subtle' : 'border-border/60 text-fg-muted hover:text-fg bg-panel/60 hover:bg-panel'
          }`}
        >
          Codice
        </button>
      </figcaption>
      {showCode ? (
        source
      ) : (
        // Solo l'SVG ripulito da sanitizeSvg
        <div role="img" aria-label="Diagramma" className="overflow-x-auto [&_svg]:mx-auto [&_svg]:max-w-full" dangerouslySetInnerHTML={{ __html: result.svg }} />
      )}
    </figure>
  );
};

export default MermaidDiagram;
