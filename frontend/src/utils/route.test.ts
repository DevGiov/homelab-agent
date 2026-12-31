import { describe, expect, it } from 'vitest';
import { documentTitle, formatRoute, HOME, isPlainClick, NOTES_ROUTE, parseRoute, viewRoute, type Route } from './route';

describe('formatRoute e parseRoute', () => {
  const table: Array<[Route, string]> = [
    [{ view: 'chat', threadId: null }, '/'],
    [{ view: 'chat', threadId: 'thread_1731580000000' }, '/c/thread_1731580000000'],
    [{ view: 'automations' }, '/automazioni'],
    [{ view: 'automations', artifactId: 'art_0123456789' }, '/automazioni?artefatto=art_0123456789'],
    [{ view: 'automations', tab: 'watches' }, '/automazioni?scheda=avvisi'],
    [{ view: 'calendar', eventUid: null }, '/calendario'],
    [{ view: 'calendar', eventUid: 'evt-42@esempio.invalid' }, '/calendario?evento=evt-42%40esempio.invalid'],
    [{ view: 'projects', slug: null }, '/progetti'],
    [{ view: 'projects', slug: 'casa-nuova' }, '/progetti/casa-nuova'],
    [{ view: 'proposals' }, '/proposte'],
    [{ view: 'memory' }, '/memoria'],
    [{ view: 'metrics' }, '/metriche'],
    [{ view: 'task', taskId: 'tsk_a1b2c3' }, '/attivita/tsk_a1b2c3'],
  ];

  it.each(table)('%j ↔ %s', (route, url) => {
    expect(formatRoute(route)).toBe(url);
    expect(parseRoute(url)).toEqual(route);
  });

  it('codifica gli id con caratteri strani e li ritrova uguali', () => {
    for (const threadId of ['a/b', 'con spazio', 'cento%', 'domanda?x=1', 'hash#2', 'più è già', 'emoji 🚀', "apice'", 'a+b&c=d']) {
      const url = formatRoute({ view: 'chat', threadId });
      expect(url.startsWith('/c/')).toBe(true);
      // Un solo segmento dopo /c/, niente query né frammento
      expect(url.slice(3)).not.toMatch(/[/?#\s]/);
      expect(parseRoute(url)).toEqual({ view: 'chat', threadId });
    }
    const eventUid = 'uid con spazi & simboli=?#/';
    expect(parseRoute(formatRoute({ view: 'calendar', eventUid }))).toEqual({ view: 'calendar', eventUid });
  });

  it('legge la forma che il browser dà al percorso: caratteri non ASCII già codificati', () => {
    expect(parseRoute('/c/pi%C3%B9')).toEqual({ view: 'chat', threadId: 'più' });
    expect(parseRoute('/c/a:b')).toEqual({ view: 'chat', threadId: 'a:b' });
    expect(formatRoute({ view: 'chat', threadId: 'a:b' })).toBe('/c/a%3Ab');
  });

  it('i percorsi sconosciuti sono la pagina iniziale', () => {
    for (const url of ['/sconosciuto', '/c', '/c/', '/c/a/b', '//memoria', '/Memoria', '/memoria/extra', '/c/%E0%A4%A', '/chat', '/attivita', '/attivita/', '/attivita/a/b', '/attivita/%E0%A4%A', '/Attivita/x']) {
      expect(parseRoute(url)).toEqual(HOME);
    }
  });

  it("la pagina di un task: id con caratteri strani, barra finale, titolo", () => {
    for (const taskId of ['tsk_x', 'a/b', 'con spazio', 'hash#2']) {
      expect(parseRoute(formatRoute({ view: 'task', taskId }))).toEqual({ view: 'task', taskId });
    }
    expect(parseRoute('/attivita/tsk_a/')).toEqual({ view: 'task', taskId: 'tsk_a' });
    expect(documentTitle({ view: 'task', taskId: 'tsk_a' })).toBe('Attività · Assistente');
  });

  it('tollera una barra finale e ignora query e frammento dove non servono', () => {
    expect(parseRoute('/memoria/')).toEqual({ view: 'memory' });
    expect(parseRoute('/c/abc/')).toEqual({ view: 'chat', threadId: 'abc' });
    expect(parseRoute('/metriche?x=1#sezione')).toEqual({ view: 'metrics' });
    expect(parseRoute('/calendario?altro=1')).toEqual({ view: 'calendar', eventUid: null });
    expect(parseRoute('/calendario?evento=')).toEqual({ view: 'calendar', eventUid: null });
    expect(parseRoute('/calendario?evento=abc#x')).toEqual({ view: 'calendar', eventUid: 'abc' });
  });

  it('un id vuoto non diventa un percorso', () => {
    expect(formatRoute({ view: 'chat', threadId: '' })).toBe('/');
    expect(formatRoute({ view: 'calendar', eventUid: '' })).toBe('/calendario');
  });

  it("l'ingresso di ogni vista", () => {
    expect(viewRoute('chat')).toEqual(HOME);
    expect(viewRoute('calendar')).toEqual({ view: 'calendar', eventUid: null });
    expect(viewRoute('memory')).toEqual({ view: 'memory' });
    expect(viewRoute('projects')).toEqual({ view: 'projects', slug: null });
  });

  it('i progetti: elenco, progetto, barra finale, percorsi che non lo sono', () => {
    expect(parseRoute('/progetti/')).toEqual({ view: 'projects', slug: null });
    expect(parseRoute('/progetti/casa-nuova/')).toEqual({ view: 'projects', slug: 'casa-nuova' });
    expect(parseRoute('/progetti/casa-nuova?x=1#y')).toEqual({ view: 'projects', slug: 'casa-nuova' });
    expect(parseRoute('/progetti/%E0%A4%A')).toEqual({ view: 'projects', slug: null });
    expect(formatRoute({ view: 'projects', slug: '' })).toBe('/progetti');
    for (const url of ['/progetti/a/b', '/Progetti', '/progetto']) expect(parseRoute(url)).toEqual(HOME);
  });
});

describe('documentTitle', () => {
  it('nomina il posto prima dell’app', () => {
    expect(documentTitle({ view: 'chat', threadId: 'thr-1' }, 'Volo Giappone 2027')).toBe('Volo Giappone 2027 · Assistente');
    expect(documentTitle({ view: 'chat', threadId: 'thr-1' })).toBe('Conversazione · Assistente');
    expect(documentTitle(HOME, 'titolo vecchio')).toBe('Nuova conversazione · Assistente');
    expect(documentTitle({ view: 'memory' })).toBe('Memoria · Assistente');
    expect(documentTitle({ view: 'calendar', eventUid: 'x' })).toBe('Calendario · Assistente');
    expect(documentTitle({ view: 'automations' })).toBe('Automazioni · Assistente');
    expect(documentTitle({ view: 'metrics' })).toBe('Metriche · Assistente');
    expect(documentTitle({ view: 'projects', slug: null })).toBe('Progetti · Assistente');
    expect(documentTitle({ view: 'projects', slug: 'casa-nuova' })).toBe('casa-nuova · Progetti · Assistente');
  });
});

describe('isPlainClick', () => {
  const click = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, defaultPrevented: false };

  it('il clic sinistro senza modificatori resta nella pagina', () => {
    expect(isPlainClick(click)).toBe(true);
  });

  it('nuova scheda, nuova finestra, tasto centrale e clic già gestiti restano al browser', () => {
    expect(isPlainClick({ ...click, ctrlKey: true })).toBe(false);
    expect(isPlainClick({ ...click, metaKey: true })).toBe(false);
    expect(isPlainClick({ ...click, shiftKey: true })).toBe(false);
    expect(isPlainClick({ ...click, altKey: true })).toBe(false);
    expect(isPlainClick({ ...click, button: 1 })).toBe(false);
    expect(isPlainClick({ ...click, defaultPrevented: true })).toBe(false);
  });
});

describe('la scheda «Appunti»', () => {
  it('ha la sua URL, che non si confonde con un progetto che si chiama «appunti»', () => {
    expect(formatRoute(NOTES_ROUTE)).toBe('/progetti?scheda=appunti');
    expect(parseRoute('/progetti?scheda=appunti')).toEqual({ view: 'projects', slug: null, tab: 'notes' });
    expect(parseRoute('/progetti/?scheda=appunti')).toEqual(NOTES_ROUTE);
    expect(parseRoute('/progetti/appunti')).toEqual({ view: 'projects', slug: 'appunti' });
    expect(parseRoute('/progetti?scheda=altro')).toEqual({ view: 'projects', slug: null });
    expect(documentTitle(NOTES_ROUTE, null, 'Iris')).toBe('Appunti · Progetti · Iris');
  });
});
