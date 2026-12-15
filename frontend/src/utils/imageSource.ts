// Immagini nelle risposte: il browser carica da solo un `<img>` e così dice al suo host l'indirizzo dell'utente e
// tutto ciò che sta nell'URL. Un testo letto dal web può far scrivere al modello un'immagine con dati privati
// nell'indirizzo: per questo si caricano solo le immagini che non escono dall'app.

/** Vero se l'immagine non esce dall'app: `data:image/…`, `blob:` della pagina, o un percorso dello stesso host. */
export function isLocalImageSource(src: string | undefined, origin: string = window.location.origin): boolean {
  if (!src) return false;
  const value = src.trim();
  if (/^data:image\//i.test(value)) return true;
  if (/^blob:/i.test(value)) {
    try {
      return new URL(value.slice('blob:'.length)).origin === origin;
    } catch {
      return false;
    }
  }
  if (/^[a-z][a-z0-9+.-]*:/i.test(value) || value.startsWith('//') || value.startsWith('\\')) {
    // Uno schema (http, https, ftp, …) o un URL senza schema verso un altro host: vale solo se è lo stesso host
    try {
      return new URL(value, origin).origin === origin && /^https?:$/i.test(new URL(value, origin).protocol);
    } catch {
      return false;
    }
  }
  try {
    return new URL(value, origin).origin === origin;
  } catch {
    return false;
  }
}

/** L'host da mostrare al posto di un'immagine esterna; il testo com'è se non è un URL. */
export function imageHost(src: string): string {
  try {
    return new URL(src, window.location.origin).host || src;
  } catch {
    return src;
  }
}
