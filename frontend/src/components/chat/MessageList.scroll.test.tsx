import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { FormattedMessage } from '../../api/chat';
import type { ModelCatalog } from '../../hooks/useModelCatalog';
import { MessageList } from './MessageList';

// La chat segue il testo che arriva finché chi legge non scorre verso l'alto (prima ogni parola riportava in fondo).
// jsdom non calcola le altezze: qui le decide il test, 100 px per messaggio e 1 px per ogni carattere dell'ultimo
const VIEW = 300;
const message = (id: string, sender: 'user' | 'assistant', content = 'testo', extra: Partial<FormattedMessage> = {}): FormattedMessage => ({ id, sender, content, timestamp: '10:00', ...extra });
const CHAT = Array.from({ length: 6 }, (_, i) => message(`m${i}`, i % 2 ? 'assistant' : 'user'));
const writing = (text: string, extra: Partial<FormattedMessage> = {}) => [...CHAT.slice(0, 5), message('m5', 'assistant', text, extra)];

type Props = Partial<React.ComponentProps<typeof MessageList>>;
const list = (props: Props) => (
  <MessageList
    messages={CHAT}
    threadId="t1"
    isLoading
    isPaused={false}
    actions={{ onExecutePlan: () => {}, onOpenImage: () => {} }}
    models={{ providers: [] } as unknown as ModelCatalog}
    editDefaults={{ mode: 'auto', model: null }}
    {...props}
  />
);

function setup(props: Props = {}) {
  let height = 0;
  let top = 0;
  const measure = (p: Props) => {
    const messages = p.messages ?? CHAT;
    height = messages.length * 100 + (messages[messages.length - 1]?.content.length ?? 0);
  };
  measure(props);
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() => height);
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(() => VIEW);
  vi.spyOn(Element.prototype, 'scrollTop', 'get').mockImplementation(() => top);
  vi.spyOn(Element.prototype, 'scrollTop', 'set').mockImplementation((v) => void (top = Math.max(0, Math.min(v, height - VIEW))));
  const view = render(list(props));
  const region = screen.getByRole('region', { name: 'Messaggi' });
  return {
    region,
    top: () => top,
    bottom: () => height - VIEW,
    update: (next: Props) => {
      measure(next);
      top = Math.min(top, height - VIEW); // come fa il browser quando il contenuto si accorcia
      view.rerender(list({ ...props, ...next }));
      fireEvent.scroll(region);
    },
    scrollTo: (v: number) => {
      top = v;
      fireEvent.scroll(region);
    },
  };
}

const jump = () => screen.queryByRole('button', { name: /Ultimi messaggi|Serve una conferma/ });

afterEach(cleanup);

describe('scorrimento della chat', () => {
  it('segue subito il testo che arriva', () => {
    const chat = setup();
    expect(chat.top()).toBe(chat.bottom());
    for (const text of ['a'.repeat(50), 'a'.repeat(400)]) {
      chat.update({ messages: writing(text) });
      expect(chat.top()).toBe(chat.bottom());
    }
    expect(jump()).toBeNull();
  });

  it('chi scorre verso l\'alto resta dov\'è, e tornando giù riprende a seguire', () => {
    const chat = setup({ messages: writing('a'.repeat(400)) });
    chat.scrollTo(chat.bottom() - 10); // anche un piccolo scorrimento conta
    const here = chat.top();
    chat.update({ messages: writing('a'.repeat(600)) });
    expect(chat.top()).toBe(here);
    expect(jump()).not.toBeNull();
    chat.scrollTo(chat.bottom() - 100); // verso il basso, ma non ancora in fondo
    chat.update({ messages: writing('a'.repeat(610)) });
    expect(chat.top()).toBe(chat.bottom() - 110);
    chat.scrollTo(chat.bottom() - 20);
    chat.update({ messages: writing('a'.repeat(900)) });
    expect(chat.top()).toBe(chat.bottom());
    expect(jump()).toBeNull();
  });

  it('se il testo si accorcia non smette di seguire', () => {
    const chat = setup({ messages: writing('a'.repeat(600)) });
    chat.update({ messages: writing('') });
    chat.update({ messages: writing('a'.repeat(200)) });
    expect(chat.top()).toBe(chat.bottom());
  });

  it('con un dito sullo schermo non si muove, e riprende anche se il testo toccato non c\'è più', () => {
    const chat = setup({ messages: writing('a'.repeat(100)) });
    const before = chat.top();
    const touched = document.createElement('p');
    chat.region.append(touched);
    fireEvent.touchStart(touched);
    chat.update({ messages: writing('a'.repeat(300)) });
    expect(chat.top()).toBe(before);
    touched.remove();
    fireEvent.touchEnd(touched);
    expect(chat.top()).toBe(chat.bottom());
  });

  it('il pulsante riporta in fondo, e dice se serve una conferma', () => {
    const chat = setup({ messages: writing('a'.repeat(400)) });
    chat.scrollTo(50);
    expect(jump()?.textContent).toBe('Ultimi messaggi');
    const approval = { approval_required: true, request_id: 'apr_1', tool_used: 'exec_lxc_command' };
    chat.update({ messages: writing('a'.repeat(400), approval) });
    expect(jump()?.textContent).toBe('Serve una conferma');
    chat.update({ messages: writing('a'.repeat(400), { ...approval, approval_resolved: true }) });
    expect(jump()?.textContent).toBe('Ultimi messaggi');
    fireEvent.click(jump()!);
    expect(chat.top()).toBe(chat.bottom());
    expect(jump()).toBeNull();
  });

  it('scrivere un messaggio o aprire un\'altra conversazione porta in fondo; una frase della chiamata no', () => {
    const more = [...CHAT, message('m6', 'user')];
    const chat = setup();
    chat.scrollTo(50);
    chat.update({ messages: more, inCall: true });
    expect(chat.top()).toBe(50);
    chat.update({ messages: [...more, message('m7', 'user')] });
    expect(chat.top()).toBe(chat.bottom());
    chat.scrollTo(50);
    chat.update({ messages: CHAT, threadId: 't2', inCall: true });
    expect(chat.top()).toBe(chat.bottom());
  });

  it('segue anche ciò che cresce senza un messaggio nuovo', () => {
    let grown = () => {};
    vi.stubGlobal('ResizeObserver', class { constructor(cb: () => void) { grown = cb; } observe() {} disconnect() {} });
    const chat = setup();
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(() => 5000);
    const set = vi.spyOn(Element.prototype, 'scrollTop', 'set');
    act(() => grown());
    expect(set).toHaveBeenCalledWith(5000);
    chat.scrollTo(10);
    set.mockClear();
    act(() => grown());
    expect(set).not.toHaveBeenCalled();
  });
});
