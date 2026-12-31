import React, { useEffect, useId, useRef, useState } from 'react';
import { createRole, ROLE_LABEL_MAX, ROLE_LIMITS, updateRole, type Role, type RoleDraft, type RoleTool, type ToolAccess } from '../../../api/roles';
import { ApiError, errorCode } from '../../../api/http';
import { formatApiError } from '../../../utils/error';
import { touchButtonClass, touchFieldClass, touchPrimaryClass } from '../touchStyles';
import { RoleTools } from './RoleTools';

type Limit = keyof typeof ROLE_LIMITS;

const FIELDS: Array<{ key: Limit; label: string; hint?: string }> = [
  { key: 'turns_per_day', label: 'Messaggi al giorno' },
  { key: 'turn_seconds', label: 'Tempo massimo per una risposta (secondi)' },
  { key: 'max_input_chars', label: 'Lunghezza massima di un messaggio (caratteri)' },
  {
    key: 'max_answer_tokens',
    label: 'Lunghezza massima della risposta (unità del modello)',
    hint: "Un'unità è circa tre quarti di una parola.",
  },
  { key: 'keep_days', label: 'Conversazioni tenute (giorni)' },
];

const FLAGS: Array<{ key: 'telegram' | 'alongside'; label: string; hint?: string }> = [
  { key: 'telegram', label: 'Può usare Telegram' },
  {
    key: 'alongside',
    label: 'Può lavorare insieme a te',
    hint: "Se il modello ha due posti. Le tue risposte rallentano un po' mentre lavora",
  },
];

interface Problem {
  /** `label`, un limite, `tool:<nome>` o `form`. */
  at: string;
  message: string;
}

/** Il `detail.tool` di un 422 `bad_tool` o `bad_fixed`. */
const refusedTool = (err: unknown) => (err instanceof ApiError ? (err.detail as { tool?: unknown } | null)?.tool : undefined);

/**
 * Uno strumento che non si può più lasciare libero chiede. Il contrario no: chi chiedeva non diventa libero senza che
 * l'amministratore lo scelga.
 */
function allowedNow(tools: RoleTool[], chosen: Record<string, ToolAccess>): Record<string, ToolAccess> {
  return Object.fromEntries(
    Object.entries(chosen).map(([name, access]) => {
      const offered = tools.find((t) => t.name === name)?.access;
      return [name, access === 'free' && offered && !offered.includes('free') ? 'ask' : access];
    }),
  );
}

/** Uno strumento del ruolo con una scelta che non è più tra le sue. */
const unsettled = (tools: RoleTool[], chosen: Record<string, ToolAccess>) =>
  tools.find((t) => chosen[t.name] && !t.access.includes(chosen[t.name]));

/**
 * Uno strumento del ruolo legato a un argomento che non dichiara più. Non lo si slega da soli: diventerebbe di chiunque
 * senza che l'amministratore lo scelga.
 */
const untied = (tools: RoleTool[], chosen: Record<string, ToolAccess>, fixed: Record<string, string>) =>
  tools.find((t) => chosen[t.name] && fixed[t.name] !== undefined && !t.text_args?.includes(fixed[t.name]));

interface RoleEditorProps {
  /** `null`: un ruolo nuovo. */
  roleId: string | null;
  initial: RoleDraft;
  tools: RoleTool[];
  onSaved: (saved: Role) => Promise<void>;
  onCancel: () => void;
}

export const RoleEditor: React.FC<RoleEditorProps> = ({ roleId, initial, tools, onSaved, onCancel }) => {
  const id = useId();
  const [label, setLabel] = useState(initial.label);
  const [limits, setLimits] = useState<Record<Limit, string>>(
    () => Object.fromEntries(FIELDS.map(({ key }) => [key, String(initial[key])])) as Record<Limit, string>,
  );
  const [chosen, setChosen] = useState(() => allowedNow(tools, initial.tools));
  const [fixed, setFixed] = useState<Record<string, string>>(() => ({ ...initial.fixed }));
  const [flags, setFlags] = useState({ telegram: initial.telegram, alongside: initial.alongside });
  const [problem, setProblem] = useState<Problem | null>(null);
  const [busy, setBusy] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const nameField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    nameField.current?.focus();
  }, []);

  // L'errore può essere lontano dal pulsante premuto: lo si porta in vista
  useEffect(() => {
    if (problem) form.current?.querySelector('[role="alert"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [problem]);

  const check = (): Problem | null => {
    if (!label.trim()) return { at: 'label', message: 'Scrivi un nome.' };
    const open = unsettled(tools, chosen);
    if (open) return { at: `tool:${open.name}`, message: 'Questo strumento non può più chiedere a te: scegli tra le voci qui sopra.' };
    const lost = untied(tools, chosen, fixed);
    if (lost) {
      const message = fixed[lost.name] ? 'Questo argomento non si può più legare: scegli per chi vale.' : 'Scegli quale argomento è il nome di gioco.';
      return { at: `tool:${lost.name}`, message };
    }
    const wrong = FIELDS.find(({ key }) => {
      const value = Number(limits[key]);
      const [min, max] = ROLE_LIMITS[key];
      return limits[key].trim() === '' || !Number.isInteger(value) || value < min || value > max;
    });
    if (!wrong) return null;
    const [min, max] = ROLE_LIMITS[wrong.key];
    return { at: wrong.key, message: `Un numero intero da ${min} a ${max}.` };
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const invalid = check();
    setProblem(invalid);
    if (invalid) return;
    const draft: RoleDraft = {
      label: label.trim(),
      tools: chosen,
      fixed,
      turns_per_day: Number(limits.turns_per_day),
      turn_seconds: Number(limits.turn_seconds),
      max_input_chars: Number(limits.max_input_chars),
      max_answer_tokens: Number(limits.max_answer_tokens),
      keep_days: Number(limits.keep_days),
      ...flags,
    };
    setBusy(true);
    try {
      const { role } = await (roleId ? updateRole(roleId, draft) : createRole(draft));
      await onSaved(role);
    } catch (err) {
      const tool = refusedTool(err);
      if (errorCode(err) === 'exists') setProblem({ at: 'label', message: "C'è già un ruolo con questo nome." });
      else if (errorCode(err) === 'bad_tool' && typeof tool === 'string') {
        setProblem({ at: `tool:${tool}`, message: 'Questo strumento non si può dare in questo modo: toglilo o cambia la scelta.' });
      } else if (errorCode(err) === 'bad_fixed' && typeof tool === 'string') {
        setProblem({ at: `tool:${tool}`, message: formatApiError(err) });
      } else if (errorCode(err) === 'not_found') setProblem({ at: 'form', message: "Questo ruolo non c'è più: annulla e ricomincia." });
      else setProblem({ at: 'form', message: `Il ruolo non è stato salvato: ${formatApiError(err)}` });
      setBusy(false);
    }
  };

  /** Senza `arg` lo strumento vale per chiunque. */
  const tie = (name: string, arg: string | undefined) =>
    setFixed((all) => {
      const next = { ...all };
      if (arg === undefined) delete next[name];
      else next[name] = arg;
      return next;
    });

  const errorAt = (at: string) =>
    problem?.at === at && (
      <p id={`${id}-${at}-error`} role="alert" className="text-xs text-rose-300 [overflow-wrap:anywhere]">
        {problem.message}
      </p>
    );
  const described = (at: string) => (problem?.at === at ? { 'aria-invalid': true, 'aria-describedby': `${id}-${at}-error` } : {});

  return (
    <form
      ref={form}
      onSubmit={save}
      noValidate
      aria-label={roleId ? `Modifica il ruolo ${initial.label}` : 'Nuovo ruolo'}
      className="rounded-xl border border-border bg-panel/60 p-3 stack-y-3"
    >
      <div className="stack-y-1">
        <label htmlFor={`${id}-label`} className="text-xs font-medium text-fg-muted">
          Nome del ruolo
        </label>
        <input
          ref={nameField}
          id={`${id}-label`}
          type="text"
          autoComplete="off"
          maxLength={ROLE_LABEL_MAX}
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          className={touchFieldClass}
          {...described('label')}
        />
        {errorAt('label')}
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {FIELDS.map(({ key, label: text, hint }) => (
          <div key={key} className="min-w-0 flex flex-col justify-end gap-1">
            <label htmlFor={`${id}-${key}`} className="text-xs font-medium text-fg-muted">
              {text}
            </label>
            {hint && <p className="text-xs text-fg-muted">{hint}</p>}
            <input
              id={`${id}-${key}`}
              type="number"
              inputMode="numeric"
              min={ROLE_LIMITS[key][0]}
              max={ROLE_LIMITS[key][1]}
              value={limits[key]}
              onChange={(e) => setLimits((all) => ({ ...all, [key]: e.target.value }))}
              className={touchFieldClass}
              {...described(key)}
            />
            {key === 'keep_days' && Number(limits.keep_days) === 0 && <p className="text-xs text-fg-muted">Non si salvano</p>}
            {errorAt(key)}
          </div>
        ))}
      </div>
      <div className="stack-y-1">
        {FLAGS.map(({ key, label: text, hint }) => (
          <div key={key}>
            <label className="flex min-h-10 items-center gap-2 text-xs text-fg cursor-pointer">
              <input
                type="checkbox"
                checked={flags[key]}
                onChange={(e) => setFlags((all) => ({ ...all, [key]: e.target.checked }))}
                aria-describedby={hint ? `${id}-${key}-hint` : undefined}
                className="size-4 shrink-0 accent-accent cursor-pointer"
              />
              {text}
            </label>
            {hint && (
              <p id={`${id}-${key}-hint`} className="pl-6 text-xs text-fg-muted">
                {hint}
              </p>
            )}
          </div>
        ))}
      </div>
      <RoleTools
        tools={tools}
        chosen={chosen}
        fixed={fixed}
        onTie={tie}
        problem={problem?.at.startsWith('tool:') ? { tool: problem.at.slice(5), message: problem.message } : null}
        onChange={(name, access) => {
          setChosen((all) => {
            const next = { ...all };
            if (access) next[name] = access;
            else delete next[name];
            return next;
          });
          // Uno strumento tolto dal ruolo non lascia il suo argomento legato
          if (!access) tie(name, undefined);
        }}
      />
      {errorAt('form')}
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={touchPrimaryClass}>
          Salva il ruolo
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={touchButtonClass}>
          Annulla
        </button>
      </div>
    </form>
  );
};
