import React, { useEffect, useState } from 'react';
import { MonitorSmartphone } from 'lucide-react';
import { getUiSurfaces, type UiBlock, type UiComponent, type UiSurface, type UiSurfaces } from '../../api/ui';
import { isKnownBlock, supports, surfaceProblems, TYPE_NAMES } from '../../utils/uiBlocks';
import { ChoiceBlock } from './ChoiceBlock';
import { GridBlock } from './GridBlock';
import { ListBlock } from './ListBlock';
import { NumberTile } from './NumberTile';
import { ProgressBar } from './ProgressBar';
import { TextBlock } from './TextBlock';
import { UiChart } from './UiChart';
import { UiImage } from './UiImage';

type View = 'chat' | 'watch' | 'panel';

const VIEW_NAMES: Record<View, string> = { chat: 'Chat', watch: 'Orologio', panel: 'Pannello' };
const A_SCREEN: Record<Exclude<View, 'chat'>, string> = { watch: 'un orologio', panel: 'un pannello' };
const FRAMES: Record<View, string> = {
  chat: '',
  watch: 'mx-auto w-[220px] h-[220px] rounded-full border-4 border-border overflow-y-auto px-7 py-6 text-center text-xs',
  panel: 'w-full aspect-video overflow-auto rounded-xl border-4 border-border p-3',
};

export interface UiBlockCardProps {
  block: UiBlock;
  chosen?: string;
  onChoose?: (blockId: string, option: { id: string; label: string }) => void;
}

/** I limiti degli schermi: si chiedono al server la prima volta che serve un'anteprima. */
function useSurfaces(wanted: boolean): { surfaces: UiSurfaces | null; failed: boolean } {
  const [surfaces, setSurfaces] = useState<UiSurfaces | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!wanted || surfaces) return;
    let active = true;
    setFailed(false);
    getUiSurfaces()
      .then((found) => active && setSurfaces(found))
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
    };
  }, [wanted, surfaces]);
  return { surfaces, failed };
}

/** Un blocco di `show_ui`: in chat, o nell'anteprima di un altro schermo («Mostra come»). */
export const UiBlockCard: React.FC<UiBlockCardProps> = ({ block, chosen, onChoose }) => {
  const [view, setView] = useState<View>('chat');
  const [picking, setPicking] = useState(false);
  const { surfaces, failed } = useSurfaces(view !== 'chat');

  if (!isKnownBlock(block)) {
    return (
      <p className="my-2" data-ui-block={block.id}>
        {block.spoken}
      </p>
    );
  }

  const surface: UiSurface | undefined = view === 'chat' ? undefined : surfaces?.[view];
  const problems = surface ? surfaceProblems(block, surface) : null;

  const render = (part: UiComponent): React.ReactNode => {
    if (surface && !supports(surface, part)) {
      return <p className="rounded-lg border border-dashed border-border px-2 py-1 text-xs text-fg-muted">{TYPE_NAMES[part.type]}: qui non si vede</p>;
    }
    switch (part.type) {
      case 'number':
        return <NumberTile part={part} />;
      case 'text':
        return <TextBlock part={part} />;
      case 'progress':
        return <ProgressBar part={part} />;
      case 'list':
        return <ListBlock part={part} columns={view === 'panel'} />;
      case 'chart':
        return <UiChart part={part} />;
      case 'image':
        return <UiImage part={part} />;
      case 'choice':
        // In anteprima si guarda soltanto
        return <ChoiceBlock part={part} chosen={chosen} onChoose={view === 'chat' && onChoose ? (option) => onChoose(block.id, option) : undefined} />;
      case 'grid':
        return <GridBlock items={part.items} columns={view === 'panel' ? 3 : 2} render={render} />;
    }
  };

  return (
    <section aria-label={block.spoken} className="my-2 min-w-0" data-ui-block={block.id}>
      <div className="flex items-start justify-between gap-2 mb-1.5">
        <span className="text-sm font-semibold text-fg min-w-0">{view === 'chat' ? block.title : null}</span>
        <button
          type="button"
          onClick={() => {
            setPicking(!picking);
            if (picking) setView('chat');
          }}
          aria-expanded={picking}
          aria-label="Mostra come su un altro schermo"
          title="Mostra come su un altro schermo"
          className="shrink-0 p-1 rounded-sm text-fg-muted hover:text-fg transition cursor-pointer"
        >
          <MonitorSmartphone size={14} aria-hidden="true" />
        </button>
      </div>
      {picking && (
        <label className="flex items-center gap-1.5 mb-1.5 text-xs text-fg-muted">
          Mostra come
          <select value={view} onChange={(e) => setView(e.target.value as View)} className="rounded-sm border border-border bg-panel text-fg text-xs py-0.5">
            {(Object.keys(VIEW_NAMES) as View[]).map((v) => (
              <option key={v} value={v}>
                {VIEW_NAMES[v]}
              </option>
            ))}
          </select>
        </label>
      )}

      <div className={FRAMES[view]} data-view={view}>
        <div className={view === 'panel' ? 'grid grid-cols-2 items-start gap-2' : 'flex flex-col gap-2'}>
          {view !== 'chat' && block.title && <div className={view === 'panel' ? 'col-span-2 font-semibold' : 'font-semibold'}>{block.title}</div>}
          {block.components.map((part, i) => (
            <div key={i} className={view === 'panel' && part.type === 'grid' ? 'col-span-2 min-w-0' : 'min-w-0'}>
              {render(part)}
            </div>
          ))}
        </div>
      </div>

      {view !== 'chat' && failed && <p role="status" className="mt-1 text-xs text-fg-muted">Limiti dello schermo non disponibili: riprova più tardi.</p>}
      {view !== 'chat' && problems && (
        <div role="status" className="mt-1 text-xs">
          {problems.over.length > 0 && (
            <p className="text-amber-300">
              Troppo per {A_SCREEN[view]}: {problems.over.join(', ')}.
            </p>
          )}
          {problems.missing.length > 0 && (
            <p className="text-amber-300">
              Su {A_SCREEN[view]} non c'è: {problems.missing.join(', ')}.
            </p>
          )}
          {problems.over.length === 0 && problems.missing.length === 0 && <p className="text-fg-muted">Rispetta i limiti di {A_SCREEN[view]}.</p>}
        </div>
      )}
    </section>
  );
};
