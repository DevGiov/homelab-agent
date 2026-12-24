import React, { useId, useState } from 'react';
import { Save } from 'lucide-react';
import type { SearchSettings, SearchSettingsPatch } from '../../../api/settings';
import { FieldHead } from '../channels/channelParts';
import { saveButtonClass } from '../channels/channelStyles';
import { inputClass } from '../providers/providerStyles';

type Key = 'searxng_url' | 'searxng_engines' | 'primary_lang' | 'fallback_lang';

const MAX_ENGINES = 20;
const LANGUAGE = /^[a-z]{2,3}(-[A-Z]{2})?$/;

const engineNames = (text: string) => [...new Set(text.split(',').map((e) => e.trim().toLowerCase()).filter(Boolean))];

/** Stessi limiti del backend. */
const FIELDS: Array<{ key: Key; label: string; hint: string; problem: (text: string) => string | null; placeholder?: string }> = [
  {
    key: 'searxng_url',
    label: 'Indirizzo di SearXNG',
    hint: 'Il server che riceve il testo delle ricerche; vuoto = SearXNG spento.',
    placeholder: 'http://searxng.example.local:8080',
    problem: (t) => (t === '' || /^https?:\/\/[^\s/?#]+\S*$/i.test(t) ? null : 'Scrivi un indirizzo che inizi con http:// o https://, oppure lascia vuoto.'),
  },
  {
    key: 'searxng_engines',
    label: 'Motori di ricerca',
    hint: 'Quali motori SearXNG interroga, separati da virgole: cambiandoli cambiano i risultati.',
    problem: (t) => {
      const names = engineNames(t);
      return names.length <= MAX_ENGINES && names.every((n) => /^[a-z0-9 _.-]+$/.test(n)) ? null : `Al massimo ${MAX_ENGINES} nomi di motori, separati da virgole.`;
    },
  },
  {
    key: 'primary_lang',
    label: 'Lingua principale',
    hint: 'La lingua in cui si cerca per prima (codice, come it o en).',
    problem: (t) => (LANGUAGE.test(t) ? null : 'Scrivi il codice di una lingua, come it o en.'),
  },
  {
    key: 'fallback_lang',
    label: 'Lingua di ripiego',
    hint: 'Si riprova in questa lingua se i risultati sono pochi; vuoto = non si riprova.',
    problem: (t) => (t === '' || LANGUAGE.test(t) ? null : 'Scrivi il codice di una lingua, come it o en, oppure lascia vuoto.'),
  },
];

interface Props {
  settings: SearchSettings;
  /** `false` se l'utente annulla la conferma o il salvataggio fallisce. */
  apply: (patch: SearchSettingsPatch, success: string) => Promise<boolean>;
  busy: boolean;
}

/** SearXNG: indirizzo, motori e lingue della ricerca. */
export const SearxngCard: React.FC<Props> = ({ settings, apply, busy }) => {
  const id = useId();
  const [draft, setDraft] = useState<Partial<Record<Key, string>>>({});

  const saved = (key: Key) => String(key === 'searxng_engines' ? settings[key].value.join(', ') : settings[key].value);
  const changed = FIELDS.filter((f) => draft[f.key] !== undefined && draft[f.key]!.trim() !== saved(f.key));
  const invalid = changed.some((f) => f.problem(draft[f.key]!.trim()));
  const forget = (key: Key) => setDraft((d) => ({ ...d, [key]: undefined }));
  const reachable = settings.status.searxng_reachable;

  const save = async () => {
    const fields = Object.fromEntries(
      changed.map((f) => [f.key, f.key === 'searxng_engines' ? engineNames(draft[f.key]!) : draft[f.key]!.trim()]),
    );
    if (await apply({ fields }, 'SearXNG salvato.')) setDraft({});
  };

  return (
    <section className="bg-panel/70 border border-border rounded-xl p-3.5 stack-y-3" aria-labelledby={`${id}-title`} data-testid="searxng-card">
      <h3 id={`${id}-title`} className="text-xs font-semibold text-fg">
        SearXNG
      </h3>
      <p className={`text-xs ${reachable === false ? 'text-amber-300' : 'text-fg-muted'}`} data-testid="searxng-status">
        {reachable === null ? 'Spento: senza un indirizzo SearXNG non viene usato.' : reachable ? 'SearXNG risponde.' : 'SearXNG non risponde a questo indirizzo.'}
      </p>

      {FIELDS.map(({ key, label, hint, problem, placeholder }) => {
        const text = draft[key] ?? saved(key);
        const error = draft[key] !== undefined && draft[key]!.trim() !== saved(key) ? problem(text.trim()) : null;
        return (
          <div key={key} className="stack-y-1 min-w-0">
            <FieldHead
              htmlFor={`${id}-${key}`}
              label={label}
              testKey={key}
              source={settings[key].source}
              onReset={async () => {
                if (await apply({ fields: { [key]: null } }, 'Il campo è tornato al valore del .env.')) forget(key);
              }}
              disabled={busy}
            />
            <input
              id={`${id}-${key}`}
              type="text"
              value={text}
              placeholder={placeholder}
              onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && changed.length > 0 && !invalid && !busy) save();
              }}
              disabled={busy}
              aria-invalid={error ? true : undefined}
              aria-describedby={`${id}-${key}-hint`}
              className={`${inputClass} font-mono`}
            />
            <p id={`${id}-${key}-hint`} className="text-xs text-fg-muted">
              {hint}
            </p>
            {error && (
              <p role="alert" className="text-xs text-rose-300">
                {error}
              </p>
            )}
          </div>
        );
      })}

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={save} disabled={changed.length === 0 || invalid || busy} aria-label="Salva SearXNG" className={saveButtonClass}>
          <Save size={12} aria-hidden="true" /> Salva
        </button>
        {changed.length > 0 && <span className="text-xs text-fg-muted">Ci sono modifiche non salvate.</span>}
      </div>
    </section>
  );
};
