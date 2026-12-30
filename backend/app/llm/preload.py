"""Il modello della chat pronto prima del messaggio.

Dopo un po' senza richieste il server toglie il modello dalla GPU, e ricaricarlo dura più di mezzo minuto: la Web UI chiama
qui quando l'utente comincia a scrivere. Si carica solo se la GPU è libera: un altro modello caricato, o in arrivo, lo sta
usando qualcuno, e toglierlo per una frase che forse non parte non va bene. Un modello persistente non conta, resta dov'è."""
import logging
from typing import Optional

from app.llm import providers

logger = logging.getLogger("llm")


def preload(provider_name: Optional[str], model: Optional[str]) -> str:
    """Avvia il caricamento e non lo aspetta. L'esito: `loading`, `ready`, `busy` (la GPU ha un altro modello),
    `unavailable` (il watchdog lo sconsiglia, o il server non risponde) o `not_local`. Non solleva."""
    try:
        provider = providers.get_provider(providers.require_provider(provider_name))
        if getattr(provider, "local_gpu", False) is not True:
            return "not_local"
        # `loaded` = il modello che c'è: se non ce n'è nessuno, il turno userà il predefinito
        wanted = provider.effective_model(None if model == providers.LOADED_MODEL else model)
        entries = provider.list_models_with_details()
        present = [e["id"] for e in entries if (e.get("is_loaded") or e.get("is_loading")) and not e.get("is_persistent")]
        if present:
            return "ready" if wanted in present or model == providers.LOADED_MODEL else "busy"
        entry = next((e for e in entries if e["id"] == wanted), None)
        if entry is None or entry.get("available") is False or entry.get("would_block"):
            return "unavailable"
        if entry.get("is_persistent"):
            return "ready"
        return "loading" if provider.load_model(wanted).get("status") == "ok" else "unavailable"
    except Exception as e:  # il messaggio parte anche a freddo
        logger.info(f"Modello non preparato prima del messaggio: {type(e).__name__}")
        return "unavailable"
