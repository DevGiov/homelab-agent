import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

/** Tornando verso il basso, a questa distanza dal fondo si ricomincia a seguire. */
const RESUME_PX = 40;

/**
 * Un elenco che cresce in fondo (la chat): lo segue finché chi legge non scorre verso l'alto, e riprende quando torna giù.
 *
 * Lo spostamento è immediato: uno scorrimento animato riparte a ogni parola e resta sempre indietro rispetto al testo.
 * Con un dito sullo schermo la vista non si muove mai da sola.
 */
export function useStickToBottom<T extends HTMLElement>() {
  const scroller = useRef<T>(null);
  const content = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const touching = useRef(false);
  const lastTop = useRef(0);
  /** Chi legge si è allontanato dal fondo: la vista resta dov'è. */
  const [away, setAway] = useState(false);

  const follow = useCallback((on: boolean) => {
    following.current = on;
    setAway(!on);
  }, []);

  const keep = useCallback(() => {
    const el = scroller.current;
    if (!el || !following.current || touching.current) return;
    el.scrollTop = el.scrollHeight;
    lastTop.current = el.scrollTop;
  }, []);

  const toBottom = useCallback(() => {
    touching.current = false;
    follow(true);
    keep();
  }, [follow, keep]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const onScroll = () => {
      const gap = el.scrollHeight - el.clientHeight - el.scrollTop;
      const up = el.scrollTop < lastTop.current;
      lastTop.current = el.scrollTop;
      // Se il contenuto si accorcia la posizione scende da sola, ma si resta in fondo: non è chi legge che risale
      if (up && gap > 2) follow(false);
      else if (!up && gap <= RESUME_PX) follow(true);
    };
    const onTouchStart = (e: TouchEvent) => {
      touching.current = true;
      const end = () => {
        touching.current = false;
        keep();
      };
      // Sull'elemento toccato: se il testo che arriva lo toglie dalla pagina, la fine del tocco non risale fin qui
      e.target?.addEventListener('touchend', end, { once: true });
      e.target?.addEventListener('touchcancel', end, { once: true });
    };
    el.addEventListener('scroll', onScroll, { passive: true });
    el.addEventListener('touchstart', onTouchStart, { passive: true });
    return () => {
      el.removeEventListener('scroll', onScroll);
      el.removeEventListener('touchstart', onTouchStart);
    };
  }, [follow, keep]);

  // Anche ciò che cresce senza un nuovo messaggio: un'immagine che arriva, una scheda che si apre, la barra della chiamata
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(keep);
    if (scroller.current) observer.observe(scroller.current);
    if (content.current) observer.observe(content.current);
    return () => observer.disconnect();
  }, [keep]);

  // Prima che il browser disegni: il testo nuovo compare già alla sua altezza
  useLayoutEffect(keep);

  /** Chi porta la vista più su di proposito: il testo che arriva non la riporta in fondo. */
  const release = useCallback(() => follow(false), [follow]);

  return { scroller, content, away, toBottom, release };
}
