import { describe, expect, it, vi } from 'vitest';
import { ApiError } from './http';
import {
  PHASE_LABELS,
  PROJECT_PHASES,
  SLUG_PATTERN,
  nextPhase,
  previousPhase,
  projectErrorMessage,
  slugFromTitle,
  validateFilePath,
  withExitConfirm,
} from './projects';

const apiError = (status: number, detail: unknown) => new ApiError(status, detail, 'testo del backend');

describe('fasi', () => {
  it('le 8 fasi hanno le etichette italiane del contratto', () => {
    expect(PROJECT_PHASES.map((p) => PHASE_LABELS[p])).toEqual(['Bozza', 'Ricerca', 'Contesto', 'Piano', 'Approvato', 'In esecuzione', 'Verifica', 'Fatto']);
  });

  it('precedente e successiva seguono l\'ordine; ai due capi non ci sono', () => {
    expect(previousPhase('draft')).toBeNull();
    expect(nextPhase('done')).toBeNull();
    expect(previousPhase('plan')).toBe('context');
    expect(nextPhase('plan')).toBe('approved');
    expect(nextPhase('draft')).toBe('research');
    expect(previousPhase('verify')).toBe('plan');
  });

  it('da "In esecuzione" si torna a "Piano": "Approvato" non si può dare da PATCH né da /approve', () => {
    expect(previousPhase('running')).toBe('plan');
  });

  it('da "In esecuzione" non c\'è una fase successiva: Verifica arriva da sola quando i lavori sono finiti', () => {
    expect(nextPhase('running')).toBeNull();
    expect(nextPhase('approved')).toBe('running');
    expect(nextPhase('verify')).toBe('done');
  });

  it('i due rifiuti del cambio di fase hanno un messaggio italiano', () => {
    expect(projectErrorMessage(apiError(409, { code: 'items_running' }))).toMatch(/lavori in corso/);
    expect(projectErrorMessage(apiError(409, { code: 'use_advance' }))).toMatch(/arriva da sola/);
  });
});

describe('slugFromTitle', () => {
  it.each([
    ['Casa nuova', 'casa-nuova'],
    ['  Più città, già!  ', 'piu-citta-gia'],
    ['Viaggio a Tōkyō 2027', 'viaggio-a-tokyo-2027'],
    ['---x---', 'x'],
    ['', ''],
    ['???', ''],
  ])('%j -> %j', (title, slug) => expect(slugFromTitle(title)).toBe(slug));

  it('al massimo 40 caratteri, senza trattino finale', () => {
    const slug = slugFromTitle('uno due tre quattro cinque sei sette otto nove dieci');
    expect(slug.length).toBeLessThanOrEqual(40);
    expect(slug.endsWith('-')).toBe(false);
    expect(slug.startsWith('uno-due-tre-quattro-cinque-sei-sette')).toBe(true);
  });

  it('uno slug proposto da un titolo normale rispetta la regola del contratto', () => {
    expect(SLUG_PATTERN.test(slugFromTitle('Rifacimento del bagno'))).toBe(true);
    // Un solo carattere è troppo corto per la regola (minimo 2)
    expect(SLUG_PATTERN.test(slugFromTitle('A'))).toBe(false);
  });
});

describe('validateFilePath (contratto 1.2)', () => {
  it.each(['README.md', 'brief.md', 'ricerca/fonti.md', 'a/b/c/d/e/f.txt', 'dati_1.json', 'x.yaml', 'x.yml', 'x.toml', 'x.csv', 'My-file.v2.md'])('accetta %s', (path) => {
    expect(validateFilePath(path)).toBeNull();
  });

  it.each([
    ['', /Scrivi il percorso/],
    ['a/b/c/d/e/f/g.md', /al massimo 6/],
    ['/a.md', /cominciare o finire/],
    ['a//b.md', /cominciare o finire/],
    ['a/', /cominciare o finire/],
    ['../x.md', /"\.\."/],
    ['a/../x.md', /"\.\."/],
    ['./x.md', /"\."/],
    ['.nascosto.md', /nascosti/],
    ['a/.git/x.md', /nascosti/],
    ['con spazio.md', /non è un nome valido/],
    ['è.md', /non è un nome valido/],
    ['a\\b.md', /non è un nome valido/],
    [`${'x'.repeat(100)}.md`, /non è un nome valido/],
    ['AGENTS.md', /AGENTS\.md/],
    ['sub/agents.md', /AGENTS\.md/],
    ['immagine.png', /estensione/],
    ['senza-estensione', /estensione/],
    ['x.MD', /estensione/],
  ])('rifiuta %j', (path, message) => {
    expect(validateFilePath(path)).toMatch(message);
  });

  it('un nome di 100 caratteri è ancora valido', () => {
    expect(validateFilePath(`${'x'.repeat(97)}.md`)).toBeNull();
  });
});

describe('projectErrorMessage', () => {
  it.each([
    [409, 'projects_unavailable', /non sono disponibili/],
    [502, 'runner_unreachable', /runner non risponde/],
    [409, 'project_exists', /Esiste già un progetto/],
    [422, 'unknown_repo', /non è tra quelli/],
    [409, 'conflict', /^Il file è cambiato nel frattempo: ricarica$/],
    [422, 'bad_path', /percorso non è valido/],
    [413, 'too_large', /troppo grande/],
    [422, 'bad_content', /non è testo valido/],
    [422, 'use_approve', /Approva il piano/],
    [409, 'already_approved', /già approvato/],
    [409, 'plan_locked', /Il piano è chiuso/],
    [409, 'not_running', /non è in esecuzione/],
  ])('%i %s ha un messaggio italiano', (status, code, message) => {
    expect(projectErrorMessage(apiError(status, { code, message: 'inglese' }))).toMatch(message);
  });

  it('bad_plan porta il suo motivo; senza motivo resta il testo generico', () => {
    expect(projectErrorMessage(new ApiError(422, { code: 'bad_plan', message: 'Dipendenza sconosciuta: x' }, 'Dipendenza sconosciuta: x'))).toBe('Il piano non è valido. Dipendenza sconosciuta: x');
    expect(projectErrorMessage(apiError(422, { code: 'bad_plan' }))).toMatch(/^Il piano non è valido\. /);
  });

  it('flow_denied porta il testo del backend', () => {
    expect(projectErrorMessage(apiError(409, { code: 'flow_denied', message: 'Un segreto non esce mai.', can_override: false }))).toBe('Un segreto non esce mai.');
  });

  it('un codice sconosciuto ricade sul messaggio, un errore qualsiasi sul testo di riserva', () => {
    expect(projectErrorMessage(apiError(500, { code: 'strano' }))).toBe('testo del backend');
    expect(projectErrorMessage('boh', 'Riserva')).toBe('boh');
    expect(projectErrorMessage(null, 'Riserva')).toBe('Riserva');
  });
});

describe('withExitConfirm', () => {
  const denied = (canOverride: boolean) => apiError(409, { code: 'flow_denied', message: 'Dati interni.', can_override: canOverride });

  it('senza blocco non chiede nulla', async () => {
    const ask = vi.fn();
    expect(await withExitConfirm(async (allow) => (allow ? 'sì' : 'ok'), ask)).toBe('ok');
    expect(ask).not.toHaveBeenCalled();
  });

  it('con can_override chiede e, dopo il sì, ripete con allow_exit', async () => {
    const run = vi.fn(async (allow: boolean) => {
      if (!allow) throw denied(true);
      return 'fatto';
    });
    const ask = vi.fn(async () => true);
    expect(await withExitConfirm(run, ask)).toBe('fatto');
    expect(ask).toHaveBeenCalledWith('Dati interni.');
    expect(run.mock.calls.map((c) => c[0])).toEqual([false, true]);
  });

  it('dopo il no non ripete e dà null', async () => {
    const run = vi.fn(async () => {
      throw denied(true);
    });
    expect(await withExitConfirm(run, async () => false)).toBeNull();
    expect(run).toHaveBeenCalledTimes(1);
  });

  it('senza can_override l\'errore passa senza domande', async () => {
    const ask = vi.fn();
    await expect(withExitConfirm(async () => Promise.reject(denied(false)), ask)).rejects.toThrow();
    expect(ask).not.toHaveBeenCalled();
  });
});
