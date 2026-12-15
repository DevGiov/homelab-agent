import React, { useEffect, useState } from 'react';
import { ImageOff, Loader2 } from 'lucide-react';
import { proxiedImage as proxied, type ProxiedImageResult as Loaded } from '../utils/proxiedImages';
import { imageHost } from '../utils/imageSource';

// Un'immagine di un altro host in una risposta (W25): il browser non la carica da solo (ISS-74). La chiede al backend,
// che la scarica solo da un host ammesso, e la mostra come `blob:` della pagina (la CSP lo permette).

export const ProxiedImage: React.FC<{ src: string; alt?: string }> = ({ src, alt }) => {
  const [loaded, setLoaded] = useState<Loaded | null>(null);

  useEffect(() => {
    let active = true;
    setLoaded(null);
    void proxied(src).then((r) => active && setLoaded(r));
    return () => {
      active = false;
    };
  }, [src]);

  if (!loaded) {
    return (
      <span className="inline-flex items-center gap-1.5 px-2 py-1 my-1 rounded-lg border border-border bg-panel/50 text-xs text-fg-muted" data-testid="proxied-image-loading">
        <Loader2 size={12} className="animate-spin shrink-0" aria-hidden="true" />
        <span>Immagine da {imageHost(src)}…</span>
      </span>
    );
  }
  if ('url' in loaded) {
    return <img src={loaded.url} alt={alt ?? ''} loading="lazy" className="max-w-full h-auto rounded-lg my-2" data-source-host={imageHost(src)} />;
  }
  const reason = loaded.error === 'host_not_allowed' ? `${imageHost(src)} non è tra gli host ammessi` : loaded.message;
  return (
    <span
      className="inline-flex items-center gap-1.5 flex-wrap px-2 py-1 my-1 rounded-lg border border-border bg-panel/50 text-xs text-fg-muted"
      data-testid="blocked-image"
      data-reason={loaded.error}
    >
      <ImageOff size={12} className="shrink-0" aria-hidden="true" />
      <span>
        Immagine esterna non caricata{alt ? `: ${alt}` : ''} ({reason})
      </span>
      <a href={src} target="_blank" rel="noopener noreferrer" className="text-accent-text hover:underline">
        apri da {imageHost(src)}
      </a>
    </span>
  );
};
