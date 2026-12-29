import React, { useEffect, useState } from 'react';
import type { UiImage as Image } from '../../api/ui';
import { getBlob } from '../../api/http';

/** Un'immagine già nella conversazione: si scarica con le credenziali della pagina e si mostra come `blob:`. */
export const UiImage: React.FC<{ part: Image }> = ({ part }) => {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let active = true;
    let made: string | null = null;
    setUrl(null);
    setFailed(false);
    getBlob(`/automations/artifacts/${encodeURIComponent(part.artifact_id)}/download`)
      .then((blob) => {
        if (!active) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [part.artifact_id]);

  if (url) return <img src={url} alt={part.alt} className="max-w-full h-auto rounded-lg" data-ui="image" />;
  return (
    <p className="text-xs text-fg-muted" data-ui="image">
      {failed ? `Immagine non disponibile: ${part.alt}` : `Carico l'immagine: ${part.alt}`}
    </p>
  );
};
