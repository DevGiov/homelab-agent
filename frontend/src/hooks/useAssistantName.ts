import { createContext, useContext, useEffect, useState } from 'react';
import { getSection, type AssistantSettings } from '../api/settings';
import { APP_TITLE } from '../utils/route';
import { onModelCatalogChanged } from './useModelCatalog';

/** Il nome dell'assistente dove l'interfaccia deve chiamarlo; senza un nome, quello neutro. */
export const AssistantNameContext = createContext(APP_TITLE);

export const useAssistantName = () => useContext(AssistantNameContext);

/** Il nome scelto dall'utente. Si rilegge quando si chiudono le impostazioni. */
export function useLoadAssistantName(): string {
  const [name, setName] = useState(APP_TITLE);
  useEffect(() => {
    let alive = true;
    const read = () => {
      getSection<AssistantSettings>('assistant')
        .then((s) => alive && setName(s.name?.value.trim() || APP_TITLE))
        // Un backend senza la sezione, o non raggiungibile: resta il nome che c'è
        .catch(() => {});
    };
    read();
    const off = onModelCatalogChanged(read);
    return () => {
      alive = false;
      off();
    };
  }, []);
  return name;
}
