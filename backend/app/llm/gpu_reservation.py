"""La GPU dei modelli locali presa da una sessione di gioco (docs/providers/PROVIDERS_DESIGN.md, 5.9).

Lo dice il watchdog, insieme ai modelli che si possono usare. Finché dura, un turno dell'utente passa a un provider cloud
se i dati e la spesa lo permettono; il lavoro in background aspetta. Il modello salvato nella conversazione non cambia.
Se il watchdog non risponde non c'è alcuna prenotazione."""
import logging
import time
from typing import Any, Dict, Optional

from app.llm import model_availability, providers

logger = logging.getLogger("llm")

POLL_S = 15.0
# Una sessione di gioco più lunga di così fa partire comunque il lavoro che aspettava: fallirà dicendo perché
MAX_WAIT_S = 8 * 3600.0


def current() -> Optional[Dict[str, Any]]:
    """La prenotazione in corso (`message`, `app`, `since`), o None."""
    reservation = model_availability.reservation()
    return reservation if reservation and reservation.get("active") is True else None


def blocks(provider: Any, model: Optional[str]) -> bool:
    """La chiamata non può partire perché la GPU è del gioco. I modelli di un'altra GPU restano disponibili."""
    if current() is None or getattr(provider, "local_gpu", False) is not True:
        return False
    return model_availability.unavailable_reason(provider.effective_model(model)) is not None


def cloud() -> Optional[providers.LLMProvider]:
    """Il provider cloud che risponde intanto: quello scelto nelle impostazioni, altrimenti il primo utilizzabile."""
    chosen = providers.busy_provider_name()
    names = [chosen] if chosen else providers.registered_provider_names()
    for name in names:
        try:
            provider = providers.get_provider(name)
        except providers.ProviderUnavailableError:
            continue
        if isinstance(provider, providers.CloudOpenAIProvider):
            return provider
    return None


def postpones(provider_name: Optional[str] = None) -> bool:
    """Un lavoro in background su questo provider (None = il predefinito) deve aspettare la fine del gioco."""
    if current() is None:
        return False
    try:
        return blocks(providers.get_provider(provider_name or providers.default_provider_name()), None)
    except providers.ProviderUnavailableError:
        return False


def wait_until_free(provider_name: Optional[str], what: str) -> None:
    """Ferma chi chiama finché la GPU torna ai modelli. Solo per i thread del lavoro in background."""
    if not postpones(provider_name):
        return
    logger.info(f"{what}: rimandato alla fine della sessione di gioco")
    deadline = time.monotonic() + MAX_WAIT_S
    while postpones(provider_name) and time.monotonic() < deadline:
        time.sleep(POLL_S)


def view() -> Dict[str, Any]:
    """Lo stato per l'interfaccia: chi occupa la GPU e cosa si può usare intanto."""
    reservation = current()
    if reservation is None:
        return {"busy": False}
    provider = cloud()
    return {
        "busy": True,
        "message": reservation.get("message") or "GPU occupata",
        "app": reservation.get("app"),
        "since": reservation.get("since"),
        "cloud": {"provider": provider.name, "model": provider.effective_model()} if provider is not None else None,
    }
