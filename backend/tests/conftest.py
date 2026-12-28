"""Conftest pytest: ambiente isolato per i test.

Imposta le env vars PRIMA dell'import di qualsiasi modulo applicativo,
così config.py legge i valori di test invece del .env reale e nessun test
scrive nei dati persistenti (es. /data nel container di produzione).

I test non marcati `live` non possono aprire connessioni di rete verso host
non locali: un servizio reale (LLM, MetaMCP, SearXNG) non mockato
fallisce subito invece di rallentare o modificare l'infrastruttura.
"""
import ipaddress
import os
import socket
import tempfile

import primp
import pytest

# Deve avvenire prima di ogni import di moduli backend
_TEST_DATA_DIR = tempfile.mkdtemp(prefix="agent_test_")

_TEST_ENV = {
    "ALLOW_INSECURE": "1",
    "API_SECRET_KEY": "",
    "DATA_DIR": _TEST_DATA_DIR,
    "ENABLE_AUTOMATION_SCHEDULER": "0",
    "METRICS_SAMPLE_INTERVAL_S": "0",
    "WATCHDOG_URL": "",
    "TELEGRAM_BOT_TOKEN": "",
}
os.environ.update(_TEST_ENV)
# Il modello di embedding non si carica all'avvio nei test (app.startup legge EMBEDDING_WARMUP)
os.environ["EMBEDDING_WARMUP"] = "0"

from app.core.config import Settings, settings  # noqa: E402

# Ogni altra impostazione vale il suo default: né il `.env` del checkout né l'ambiente di chi lancia i test.
# Restano quelle della microVM, per i test `live`
_SETTING_NAMES = {f.alias for f in Settings.model_fields.values()}
for _name in list(os.environ):
    if _name.upper() in _SETTING_NAMES - set(_TEST_ENV) and not _name.upper().startswith("FIRECRACKER_"):
        del os.environ[_name]
Settings.model_config["env_file"] = None
settings.__init__()


class NetworkBlockedError(ConnectionRefusedError):
    """Connessione verso un host esterno tentata da un test non `live`."""


_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _is_local(address) -> bool:
    if not isinstance(address, tuple):
        return True  # socket Unix
    host = str(address[0])
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _guarded_connect(self, address):
    if not _is_local(address):
        raise NetworkBlockedError(f"Rete bloccata nei test non live: connessione a {address}")
    return _real_connect(self, address)


def _guarded_connect_ex(self, address):
    if not _is_local(address):
        raise NetworkBlockedError(f"Rete bloccata nei test non live: connessione a {address}")
    return _real_connect_ex(self, address)


def _blocked_client(*args, **kwargs):
    raise NetworkBlockedError("Rete bloccata nei test non live: client HTTP di ddgs")


@pytest.fixture(autouse=True)
def _block_external_network(request, monkeypatch):
    if request.node.get_closest_marker("live"):
        yield
        return
    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guarded_connect_ex)
    # `ddgs` esce con un client HTTP in Rust, che non passa da `socket`
    monkeypatch.setattr(primp, "Client", _blocked_client)
    yield


@pytest.fixture(scope="session", autouse=True)
def _init_storage():
    """Schemi dei DB di test creati come all'avvio del servizio (i TestClient non eseguono il lifespan)."""
    from app import startup
    startup.init_storage()
    # Gli utenti restano nel database di prima anche per i test che cambiano `data_dir`: ogni richiesta alle API li legge
    Settings.users_db_path = settings.users_db_path


@pytest.fixture(autouse=True)
def _restore_provider_registry():
    """Il registro dei provider e le loro impostazioni tornano come prima di ogni test: un test che ricostruisce un
    provider (configurazione della UI, `.env` cambiato) non lo lascia agli altri."""
    from app.llm import providers
    providers._ensure_loaded()
    saved = [(d, dict(d)) for d in (providers._PROVIDERS, providers._CLEARANCES, providers._UNAVAILABLE,
                                    providers._SETTINGS)]
    yield
    for target, copy in saved:
        target.clear()
        target.update(copy)


@pytest.fixture(autouse=True)
def _fresh_model_capabilities():
    """Cosa i server dichiarano dei loro modelli (immagini) è stato del processo: ogni test parte da una cache vuota."""
    from app.llm import providers
    providers._CAPABILITIES = providers._Capabilities()
    yield


@pytest.fixture(autouse=True)
def _fresh_executor_clis():
    """L'elenco delle CLI (memoria e copia in `tasks.db`) e i pulsanti dei progetti sono stato del processo."""
    import sqlite3

    from app.channels import project_menu
    from app.executors import clis

    def wipe():
        clis.reset()
        project_menu.reset()
        try:
            with sqlite3.connect(settings.tasks_db_path) as conn:
                conn.execute("DELETE FROM executor_clis")
        except sqlite3.OperationalError:  # un test che usa un database suo
            pass

    wipe()
    yield
    wipe()


@pytest.fixture(autouse=True)
def _fresh_search_state():
    """La cache delle chiamate di ricerca e i motori SearXNG sospesi sono stato del processo: ogni test parte da zero."""
    from app.registry import search_cache, search_providers
    search_cache.clear()
    search_providers.reset_suspended_engines()
    yield


@pytest.fixture(autouse=True)
def _no_session_from_earlier_tests():
    """`create_session` lascia la sessione nel contesto del thread dei test: senza questo un test eredita la sessione (e
    la finestra di contesto) di un altro."""
    from app.agent.stream_session import current_session_var
    token = current_session_var.set(None)
    yield
    current_session_var.reset(token)
