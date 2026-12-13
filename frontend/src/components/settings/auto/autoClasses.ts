import type { AutoClassInfo, AutoClassMode, AutoModeSettings } from '../../../api/security';

/** Il catalogo delle classi di azione: quello del backend (`status.classes`), o, senza, le chiavi di `classes` con l'id come nome. */
export function classCatalogue(settings: AutoModeSettings): AutoClassInfo[] {
  const listed = settings.status?.classes;
  if (Array.isArray(listed) && listed.length > 0) return listed;
  return Object.keys(settings.classes?.value ?? {}).map((id) => ({ id, label: id, description: '', locked: false, default: 'ask' as AutoClassMode }));
}

/** Come vale oggi una classe modificabile: il valore salvato, poi il default del catalogo. */
export function effectiveClassMode(info: AutoClassInfo, saved: Record<string, AutoClassMode> | undefined): AutoClassMode {
  return saved?.[info.id] ?? info.default ?? 'ask';
}

/** Nome leggibile di una classe: l'etichetta del catalogo, se c'è, altrimenti l'id. */
export function classLabel(id: string, catalogue: AutoClassInfo[]): string {
  return catalogue.find((c) => c.id === id)?.label || id;
}
