"""Avvio del backend in un unico punto: sicurezza, schemi dei database, registry, scheduler e campionamento della salute.

Nessun modulo crea tabelle o connessioni all'import: lo fanno queste funzioni, chiamate dal
lifespan FastAPI (app.api.main), dalla CLI e dal conftest dei test. Un errore di
inizializzazione blocca l'avvio invece di lasciare un servizio a metà.
"""
import logging
import os
import threading
from pathlib import Path
from typing import Optional

from app.agent import memory_consolidation
from app.agent.graph import get_checkpointer
from app.automations.db.schema import init_automations_db
from app.automations.scheduler import get_scheduler
from app.automations.watches import store as watches_store
from app.calendar.db import init_calendar_db
from app.channels import call_audio
from app.channels import hub as channel_hub
from app.channels import messages as channel_messages
from app.channels import telegram as telegram_channel
from app.channels import threads as channel_threads
from app.connectors import store as things_store
from app.core import runtime_settings
from app.core.config import settings
from app.devices import registry as device_registry
from app.executors import clis as executor_clis
from app.executors import config as executors_config
from app.llm import costs, provider_config
from app.memory import (
    chat_modes,
    facts,
    hybrid_search,
    incognito_store,
    procedures,
    profile,
    scans,
    thread_store,
    vector_store,
)
from app.notes import store as notes_store
from app.observability import health, system_config
from app.observability.store import init_metrics_db
from app.perception import pipeline as perception
from app.perception import store as perception_store
from app.projects import store as projects_store
from app.registry import search_quota
from app.registry.manager import get_registry_manager
from app.security import audit_log, flows, network, permissions
from app.tasks import manager as task_manager
from app.tasks import store as task_store
from app.users import requests as user_requests
from app.users import store as users_store

logger = logging.getLogger("startup")

# `_serving`: vero tra `start` e `stop`. Fuori da lì (test, script) un salvataggio non avvia campionatore né scheduler
_services_lock = threading.Lock()
_serving = False


def apply_system_settings() -> None:
    """Campionatore della salute e scheduler delle automazioni secondo la sezione `system` di adesso. Il campionatore
    riparte sempre (così una conservazione più corta vale subito); lo scheduler acceso non si tocca."""
    with _services_lock:
        if not _serving:
            return
        health.stop_sampler()
        health.start_sampler()
        try:
            # `get` e non `system_settings`: se la lettura fallisce non si avvia con il predefinito ciò che l'utente ha spento
            wanted = runtime_settings.get(system_config.SECTION_ID, "automation_scheduler")
        except Exception as e:
            logger.error(f"Scheduler delle automazioni lasciato com'è: impostazione non letta ({type(e).__name__})")
            return
        if wanted:
            get_scheduler().start()
        else:
            get_scheduler().stop()


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO)


def init_storage() -> None:
    """Crea le directory dei dati e gli schemi mancanti di tutti i database (idempotente)."""
    incognito_store.redact_logs(chat_modes.incognito_turn)
    for directory in (settings.data_dir, settings.artifacts_dir, settings.uploads_dir,
                      settings.knowledge_base_dir, Path(settings.checkpoint_db_path).parent):
        Path(directory).mkdir(parents=True, exist_ok=True)
    users_store.init_db()
    user_requests.recover()
    # checkpoints.db: checkpoint LangGraph, thread, audit, permessi e memoria vettoriale
    get_checkpointer().setup()
    thread_store.init_db()
    channel_threads.init_db()
    channel_messages.init_db()
    device_registry.init_db()
    profile.init_profile_db()
    procedures.init_procedures_db()
    memory_consolidation.init_consolidation_db()
    audit_log.init_audit_db()
    permissions.init_permissions_db()
    things_store.init_db()
    network.init_network_db()
    flows.init_flows_db()
    costs.init_costs_db()
    provider_config.init_provider_db()
    runtime_settings.init_db()
    executors_config.migrate_settings()
    search_quota.init_db()
    vector_store.init_vector_db()
    scans.init_db()
    facts.init_facts_db()
    hybrid_search.init_search_indexes()
    init_automations_db()
    watches_store.init_db()
    init_calendar_db()
    init_metrics_db()
    # tasks.db: task in background e i loro eventi, progetti e appunti
    task_store.init_db()
    executor_clis.init_db()
    projects_store.init_db()
    notes_store.init_db()
    # perception.db: osservazioni, episodi, proposte
    perception_store.init_db()
    # I provider dal .env e dalla configurazione della UI (provider_configs in mcp.db)
    provider_config.load_all()
    logger.info(f"Dati in {settings.data_dir}: directory e schemi pronti")


def start(warm_embeddings: Optional[bool] = None) -> None:
    """Avvio completo del servizio API.

    Il modello di embedding si carica in un thread daemon, in parallelo, senza bloccare l'avvio (`warm_embeddings`,
    oppure `EMBEDDING_WARMUP=0` nell'ambiente per spegnerlo). Un errore di caricamento resta nel log.
    """
    settings.validate_security()
    init_storage()
    get_registry_manager()
    # Il loop del servizio si ricorda anche a scheduler spento: acceso dalla UI (da un altro thread), i job girano lì
    get_scheduler().bind_loop()
    global _serving
    _serving = True
    apply_system_settings()
    call_audio.start_cleaner()
    user_requests.start_cleaner()
    memory_consolidation.start_scheduler()
    # A percezione spenta il lavoratore cancella solo ciò che è scaduto
    perception.start()
    hub = channel_hub.get_hub()
    # I canali configurati (UI, altrimenti .env; senza credenziali non si registrano e non partono)
    telegram_channel.register_configured(hub)
    hub.start()
    # L'elenco delle CLI del runner si legge subito, senza aspettarlo
    executor_clis.peek()
    # Dopo i canali: un task in coda che finisce subito manda la notifica a un canale già avviato
    task_manager.get_manager().recover()
    # Un task fermo su un'approvazione che scade: nessuno clicca, lo vede il controllo periodico
    task_manager.get_manager().watch_expiry()
    # Le pagine scansionate rimaste da leggere
    scans.wake()
    _warm_embeddings_async(warm_embeddings)


# Valori di `EMBEDDING_WARMUP` che spengono il caricamento all'avvio
_WARMUP_OFF = ("0", "false", "no", "off", "")


def _warm_embeddings_enabled(flag: Optional[bool]) -> bool:
    """None: vale `EMBEDDING_WARMUP` nell'ambiente del processo (default acceso)."""
    if flag is not None:
        return flag
    return os.environ.get("EMBEDDING_WARMUP", "1").strip().lower() not in _WARMUP_OFF


def _warm_embeddings_async(flag: Optional[bool]) -> None:
    """Carica il modello di embedding senza bloccare l'avvio. Un errore non ferma il servizio."""
    if not _warm_embeddings_enabled(flag):
        return
    # L'import (numpy, onnxruntime) si fa qui, nel thread che avvia: due thread che importano numpy insieme falliscono
    # con "partially initialized module" (7/12/2026). In background resta solo la costruzione del modello, la parte lenta
    try:
        import fastembed  # noqa: F401
    except Exception as e:
        logger.warning(f"Modello di embedding non caricato all'avvio (non bloccante): {e}")
        return

    def load() -> None:
        try:
            from app.memory import vector_store
            vector_store._get_embedder()
        except Exception as e:
            logger.warning(f"Modello di embedding non caricato all'avvio (non bloccante): {e}")

    threading.Thread(target=load, name="embedding-warmup", daemon=True).start()


def stop() -> None:
    global _serving
    task_manager.get_manager().stop_watching()
    channel_hub.get_hub().stop()
    call_audio.stop_cleaner()
    user_requests.stop_cleaner()
    memory_consolidation.stop_scheduler()
    perception.stop()
    scans.stop()
    with _services_lock:
        _serving = False
        health.stop_sampler()
        get_scheduler().stop()
