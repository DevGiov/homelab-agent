import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteGuestChat,
  forgetGuestChat,
  getGuestChat,
  listGuestChats,
  sendGuestMessage,
  stopGuest,
  type GuestChat,
  type GuestEvent,
} from '../../api/guest';
import { errorCode } from '../../api/http';
import { formatApiError } from '../../utils/error';

export interface Message {
  id: number;
  from: 'user' | 'assistant';
  text: string;
  error?: string;
}

const GONE = "Quella conversazione non c'è più.";

const stepLine = (event: Extract<GuestEvent, { type: 'step' }>) =>
  event.tool === 'web_search' ? 'Cerco sul web...' : `Uso: ${event.title}...`;

/**
 * La conversazione della pagina di un utente. Con `keeps` il ruolo conserva: c'è l'elenco di quelle salvate e ogni turno
 * dice in quale continuare. Senza, c'è solo quella in memoria e le route delle salvate non si chiamano.
 */
export function useGuestConversation(keeps: boolean, onTurnEnd: () => void) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [step, setStep] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [chats, setChats] = useState<GuestChat[]>([]);
  // La conversazione salvata che si sta leggendo; `null`: una nuova
  const [current, setCurrent] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const nextId = useRef(0);
  const abort = useRef<AbortController | null>(null);
  // Cambia a ogni conversazione aperta o cominciata: una lettura partita prima non vale più
  const view = useRef(0);

  const reloadChats = useCallback(async () => {
    if (!keeps) return;
    try {
      setChats(await listGuestChats());
    } catch (err) {
      setNotice(formatApiError(err));
    }
  }, [keeps]);

  useEffect(() => {
    reloadChats();
  }, [reloadChats]);

  useEffect(() => () => abort.current?.abort(), []);

  /** La pagina torna vuota, pronta per una conversazione nuova. */
  const clear = () => {
    view.current += 1;
    setOpening(false);
    setMessages([]);
    setCurrent(null);
  };

  const send = async () => {
    const text = draft.trim();
    if (!text || busy || opening) return;
    const question: Message = { id: ++nextId.current, from: 'user', text };
    const answer: Message = { id: ++nextId.current, from: 'assistant', text: '' };
    const change = (patch: (message: Message) => Partial<Message>) =>
      setMessages((all) => all.map((m) => (m.id === answer.id ? { ...m, ...patch(m) } : m)));
    const controller = new AbortController();
    const onEvent = (event: GuestEvent) => {
      // Lasciata a metà per cominciarne un'altra: ciò che arriva ancora non è di questa
      if (controller.signal.aborted) return;
      if (event.type === 'chat') return setCurrent(event.id);
      if (event.type === 'step') return setStep(stepLine(event));
      setStep(null);
      if (event.type === 'content') change((m) => ({ text: m.text + event.delta }));
      else if (event.type === 'content_reset') change(() => ({ text: '' }));
      else if (event.type === 'final') change(() => ({ text: event.response.response }));
      else change(() => ({ error: event.error }));
    };

    const chat = keeps ? current : undefined;
    abort.current = controller;
    setBusy(true);
    setNotice(null);
    setDraft('');
    setMessages((all) => [...all, question, answer]);
    try {
      await sendGuestMessage(text, { first: messages.length === 0 && !chat, chat }, onEvent, controller.signal);
    } catch (err) {
      if (controller.signal.aborted) return;
      // Il turno non è partito (occupato, quota finita): il testo torna nel campo
      setMessages((all) => all.filter((m) => m.id !== question.id && m.id !== answer.id));
      setDraft(text);
      if (chat && errorCode(err) === 'not_found') {
        clear();
        setNotice("Quella conversazione non c'è più: invia di nuovo per cominciarne una.");
      } else setNotice(formatApiError(err));
    } finally {
      setBusy(false);
      setStep(null);
    }
    onTurnEnd();
    await reloadChats();
  };

  /** Un'azione il cui errore si legge sopra il campo. */
  const run = async (action: () => Promise<void>) => {
    setNotice(null);
    try {
      await action();
    } catch (err) {
      setNotice(formatApiError(err));
    }
  };

  const startNew = () =>
    run(async () => {
      abort.current?.abort();
      await forgetGuestChat();
      clear();
      await reloadChats();
    });

  const open = async (id: string) => {
    if (busy) return;
    const mine = ++view.current;
    setOpening(true);
    setNotice(null);
    try {
      const chat = await getGuestChat(id);
      if (mine !== view.current) return;
      setMessages(chat.messages.map((m) => ({ id: ++nextId.current, from: m.from, text: m.text })));
      setCurrent(chat.id);
    } catch (err) {
      if (mine !== view.current) return;
      setNotice(errorCode(err) === 'not_found' ? GONE : formatApiError(err));
      await reloadChats();
    } finally {
      if (mine === view.current) setOpening(false);
    }
  };

  const remove = async (id: string) => {
    await run(async () => {
      // Già eliminata altrove: è comunque andata
      await deleteGuestChat(id).catch((err) => {
        if (errorCode(err) !== 'not_found') throw err;
      });
      if (id === current) clear();
    });
    await reloadChats();
  };

  return {
    messages,
    draft,
    setDraft,
    busy,
    step,
    notice,
    setNotice,
    chats,
    current,
    opening,
    send,
    stop: () => run(stopGuest),
    run,
    startNew,
    open,
    remove,
  };
}
