import logging
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("config")

# Livelli che un provider cloud può ricevere da .env: `private` verso un servizio cloud si concede solo a mano
# (docs/providers/PROVIDERS_DESIGN.md, decisione 5), mai da una variabile
CLOUD_CLEARANCES = ("public", "internal")

# Livelli che un canale su un servizio di terzi può ricevere senza conferma (docs/channels/CHANNELS_DESIGN.md,
# decisione 2): `private` solo dopo che l'utente l'ha chiesto dalla chat
CHANNEL_CLEARANCES = ("public", "internal")

# Radice del backend (contiene app/, sdk/ e .env)
BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BACKEND_DIR / ".env") if (BACKEND_DIR / ".env").exists() else None, env_file_encoding="utf-8", extra="ignore")

    # --- Sicurezza (Fase 0) ---
    api_secret_key: str = Field(default="", alias="API_SECRET_KEY")
    allow_insecure: bool = Field(default=False, alias="ALLOW_INSECURE")
    # Dopo aver creato il primo utente: la chiave dell'installazione non apre più niente, nemmeno se `users.db` si perde
    login_required: bool = Field(default=False, alias="LOGIN_REQUIRED")
    cors_origins: str = Field(
        default="http://localhost:5173,http://localhost:4173",
        alias="CORS_ORIGINS",
    )
    rate_limit: str = Field(default="30/minute", alias="RATE_LIMIT")

    # Gli indirizzi dei servizi dipendono dall'installazione: i default qui sono neutri (localhost oppure vuoto =
    # funzione spenta) e i valori veri stanno in .env. Lo verifica tests/test_config_defaults.py
    # --- MetaMCP ---
    metamcp_url: str = Field(default="http://localhost:12008/metamcp/MetaMCP/mcp", alias="METAMCP_URL")
    metamcp_api_key: str = Field(default="", alias="METAMCP_API_KEY")

    # --- LLM ---
    # Modello delle richieste che non ne indicano uno. Vuoto = quello caricato sul server, altrimenti il primo della
    # sua lista (LLMProvider.effective_model): nessun nome nel codice, perché i modelli dipendono dall'installazione
    default_model: str = Field(default="", alias="DEFAULT_MODEL")
    llama_cpp_url: str = Field(default="http://localhost:8080/v1", alias="LLAMA_CPP_URL")
    ollama_url: str = Field(default="", alias="OLLAMA_URL")
    # Livello di sensibilità più alto che ogni provider può ricevere (public, internal, private): app.security.flows.
    # Impostazione esplicita, non dedotta dall'indirizzo. `private` vale per un server dei modelli in casa; un
    # indirizzo che porta a un servizio cloud (anche attraverso un proxy locale) va abbassato a `internal`
    llama_cpp_clearance: str = Field(default="private", alias="LLAMA_CPP_CLEARANCE")
    ollama_clearance: str = Field(default="private", alias="OLLAMA_CLEARANCE")
    # --- AWS Bedrock (provider cloud, docs/providers/PROVIDERS_DESIGN.md) ---
    # Il provider esiste solo con una chiave API oppure le credenziali AWS, la regione e almeno un modello: altrimenti
    # non c'è e nulla cambia. La chiave API ha la precedenza sulla firma SigV4 delle credenziali AWS
    bedrock_api_key: str = Field(default="", alias="BEDROCK_API_KEY", repr=False)
    aws_access_key_id: str = Field(default="", alias="AWS_ACCESS_KEY_ID", repr=False)
    aws_secret_access_key: str = Field(default="", alias="AWS_SECRET_ACCESS_KEY", repr=False)
    aws_session_token: str = Field(default="", alias="AWS_SESSION_TOKEN", repr=False)
    aws_region: str = Field(default="", alias="AWS_REGION")
    # Identificativi dei modelli offerti, separati da virgola: l'endpoint non ha un elenco (`GET /models` dà 404)
    bedrock_models: str = Field(default="", alias="BEDROCK_MODELS")
    # Livello più alto che Bedrock può ricevere: public o internal. `private` e ogni altro valore sono rifiutati
    bedrock_clearance: str = Field(default="public", alias="BEDROCK_CLEARANCE")
    # Watchdog delle risorse: dice quali modelli si possono usare. Vuoto = disattivato
    watchdog_url: str = Field(default="", alias="WATCHDOG_URL")

    # --- Canali (app.channels) ---
    # Indirizzo della Web UI per i link alle conversazioni nei canali (`<url>/c/<thread>`). È un indirizzo
    # dell'installazione: vive solo in .env. Vuoto = nessun link, i canali dicono di aprire l'app
    web_ui_url: str = Field(default="", alias="WEB_UI_URL")
    # Quanto un canale aspetta la fine del turno prima di dire che la risposta sarà nell'app (il turno continua)
    channel_reply_timeout_seconds: int = Field(default=300, alias="CHANNEL_REPLY_TIMEOUT_SECONDS")
    # Voce: il modello del provider locale (LLM_FALLBACK_PROVIDER) che trascrive l'audio (/v1/audio/transcriptions) e legge
    # le risposte (/v1/audio/speech). Vuoto = niente ascolto. La lingua è un codice (it, en), vuota = la decide il modello;
    # il nome della voce è uno di quelli del modello, vuoto = la sua predefinita
    voice_model: str = Field(default="", alias="VOICE_MODEL")
    voice_language: str = Field(default="", alias="VOICE_LANGUAGE")
    voice_name: str = Field(default="", alias="VOICE_NAME")
    # Un server di sintesi a parte con la stessa API (`<url>/audio/speech`), per esempio il servizio `tts` del compose. Riceve
    # il testo delle risposte, anche privato: deve essere tuo. Vuoto = legge solo il modello del provider locale
    speech_url: str = Field(default="", alias="SPEECH_URL")
    # Un server di trascrizione a parte (`<url>/audio/transcriptions`), per esempio il servizio `stt` del compose. Riceve l'audio
    # del microfono: deve essere tuo. Vuoto = ascolta solo il modello del provider locale
    listen_url: str = Field(default="", alias="LISTEN_URL")
    # Telegram (app.channels.telegram, long polling). Token vuoto = canale spento. Con il token servono gli id numerici
    # degli utenti ammessi, separati da virgola: senza, il canale non parte. Il token non va mai in log, errori o risposte
    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN", repr=False)
    telegram_allowed_users: str = Field(default="", alias="TELEGRAM_ALLOWED_USERS")
    # Livello consegnato senza conferma: public o internal. `private` passa solo con il pulsante "Mostra qui"
    telegram_clearance: str = Field(default="internal", alias="TELEGRAM_CLEARANCE")

    # --- Task in background (app.tasks, docs/tasks/T1_CONTRACT.md) ---
    # Base della sezione `tasks` delle impostazioni a runtime: la Web UI le cambia mentre il servizio gira.
    # Quando un turno act o plan diventa un task, per canale: `auto` (decide il modello del router), `always`, `never`
    tasks_delegation_web: str = Field(default="auto", alias="TASKS_DELEGATION_WEB")
    tasks_delegation_telegram: str = Field(default="auto", alias="TASKS_DELEGATION_TELEGRAM")
    # Ogni altro canale (per esempio una futura voce): lì un turno lungo non deve bloccare la conversazione
    tasks_delegation_other: str = Field(default="always", alias="TASKS_DELEGATION_OTHER")
    # Quanti task girano insieme sui provider cloud (sul provider locale, quello di ripiego, sempre uno alla volta)
    tasks_cloud_parallel: int = Field(default=2, alias="TASKS_CLOUD_PARALLEL")

    # --- Contesto della conversazione (app.memory.context_config, W23) ---
    # Base della sezione `memory`: ripiegare da soli i messaggi vecchi nel riassunto, e a quale quota della finestra del modello
    memory_autocompact: bool = Field(default=True, alias="MEMORY_AUTOCOMPACT")
    memory_autocompact_threshold: float = Field(default=0.8, alias="MEMORY_AUTOCOMPACT_THRESHOLD")

    # --- Esecutori esterni (app.executors, docs/tasks/T5A_CONTRACT.md) ---
    # Base della sezione `executors`: il runner sulla macchina del workspace, dove girano le CLI di programmazione.
    # Indirizzo e token sono dell'installazione: vivono solo in .env o nelle impostazioni
    executors_enabled: bool = Field(default=False, alias="EXECUTORS_ENABLED")
    executors_runner_url: str = Field(default="", alias="EXECUTORS_RUNNER_URL")
    executors_runner_token: str = Field(default="", alias="EXECUTORS_RUNNER_TOKEN", repr=False)

    # --- Storage ---
    # Unica directory dei dati persistenti (database, memoria, artefatti, upload, knowledge base).
    # Default: <repo>/data, che dentro il container (backend in /app) coincide con il volume /data.
    data_dir: str = Field(default=str(BACKEND_DIR.parent / "data"), alias="DATA_DIR")
    # L'audio delle chiamate, se si sceglie di conservarlo per un giorno (app.channels.call_audio). Vuoto = in data_dir.
    # Meglio fuori dai backup: una copia lo terrebbe ben oltre un giorno
    call_audio_dir: str = Field(default="", alias="CALL_AUDIO_DIR")
    enable_automation_scheduler: bool = Field(default=True, alias="ENABLE_AUTOMATION_SCHEDULER")
    # Osservabilità: campionamento della salute dei servizi (0 = disattivato) e conservazione delle metriche
    metrics_sample_interval_s: int = Field(default=60, alias="METRICS_SAMPLE_INTERVAL_S")
    metrics_retention_days: int = Field(default=30, alias="METRICS_RETENTION_DAYS")
    truncation_limit: int = Field(default=40000, alias="TRUNCATION_LIMIT")
    # Caratteri di ogni risultato di tool ripetuti nei passi di selezione; la sintesi finale li riceve interi
    agent_observation_limit: int = Field(default=4000, alias="AGENT_OBSERVATION_LIMIT")
    # Pensiero dei passi precedenti nell'agent loop: `auto` segue il profilo del modello (app/llm/reasoning.py), `on` e
    # `off` lo forzano (confronti nelle valutazioni)
    agent_interleaved_thinking: str = Field(default="auto", alias="AGENT_INTERLEAVED_THINKING")
    # Ragionamento delle chiamate di servizio, che di base non ragionano: coppie `ruolo=livello` separate da virgole
    # (ruoli: route, prefetch, summarize, consolidate, title, rewrite_exit, auto_review, rollback, plan; livelli: off, low,
    # medium, high, max). Esempio: `auto_review=low` (app/agent/turn_reasoning.py)
    reasoning_service_levels: str = Field(default="", alias="REASONING_SERVICE_LEVELS")
    # Modello del provider di ripiego (quello locale) per alcune chiamate di servizio, al posto del modello del turno:
    # coppie `ruolo=modello` separate da virgole, stessi ruoli di REASONING_SERVICE_LEVELS. Esempio:
    # `title=Qwen3.5-2B-RX550`, un modello piccolo sempre caricato su un'altra GPU. Vale solo se il provider locale elenca
    # quel modello; altrimenti la chiamata segue la via di sempre (app/agent/llm_calls.py, `choose_provider`)
    role_models: str = Field(default="", alias="ROLE_MODELS")

    # --- Ricerca web ---
    # Vuoto = ricerca web via SearXNG disattivata
    searxng_url: str = Field(default="", alias="SEARXNG_URL")
    # Motori chiesti a SearXNG: quelli che rispondono da un IP di casa (verificato il 7/12/2026, docs/status/09-ROUND3)
    searxng_engines: str = Field(default="yandex,duckduckgo,bing", alias="SEARXNG_ENGINES")
    search_primary_lang: str = Field(default="en", alias="SEARCH_PRIMARY_LANG")
    search_fallback_lang: str = Field(default="it", alias="SEARCH_FALLBACK_LANG")
    # Brave Search API (app.registry.search_config, sezione `search`): la chiave è dell'installazione, vive solo in
    # .env o nelle impostazioni; vuota = Brave non si usa. Interruttore, budget e limiti stanno nella sezione
    brave_search_api_key: str = Field(default="", alias="BRAVE_SEARCH_API_KEY", repr=False)

    # --- Mappe (app.trips, docs/maps/TRIP_CARD_CONTRACT.md) ---
    # Indirizzo di Horizon, da cui si legge il viaggio della scheda nella chat. Vuoto = niente mappa: resta il testo
    horizon_url: str = Field(default="", alias="HORIZON_URL")
    # L'indirizzo con cui la sua pagina si apre da un browser, per i link nel calendario e sul telefono. Vuoto = lo stesso
    horizon_public_url: str = Field(default="", alias="HORIZON_PUBLIC_URL")

    # --- Firecracker ---
    # Vuoto = sandbox non configurata (il codice chiede l'approvazione invece di eseguire)
    firecracker_api_url: str = Field(default="", alias="FIRECRACKER_API_URL")
    firecracker_log_url: str = Field(default="", alias="FIRECRACKER_LOG_URL")
    firecracker_kernel_path: str = Field(default="/opt/firecracker/vmlinux.bin", alias="FIRECRACKER_KERNEL_PATH")
    firecracker_rootfs_path: str = Field(default="/opt/firecracker/rootfs.ext4", alias="FIRECRACKER_ROOTFS_PATH")

    @field_validator("bedrock_clearance", mode="after")
    @classmethod
    def _cloud_clearance(cls, v):
        value = str(v).strip().lower()
        if value in CLOUD_CLEARANCES:
            return value
        logger.error(f"BEDROCK_CLEARANCE={v!r} rifiutato: un provider cloud ammette solo {' o '.join(CLOUD_CLEARANCES)} "
                     f"(`private` si concede a mano, non da .env). Resta `public`.")
        return "public"

    @field_validator("telegram_clearance", mode="after")
    @classmethod
    def _telegram_clearance(cls, v):
        value = str(v).strip().lower()
        if value in CHANNEL_CLEARANCES:
            return value
        logger.error(f"TELEGRAM_CLEARANCE={v!r} rifiutato: Telegram ammette solo {' o '.join(CHANNEL_CLEARANCES)} "
                     f"(`private` passa solo con la conferma nella chat). Resta `public`.")
        return "public"

    @property
    def bedrock_model_list(self) -> List[str]:
        return [m.strip() for m in self.bedrock_models.split(",") if m.strip()]

    @field_validator("cors_origins", mode="after")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def call_audio_path(self) -> Path:
        return Path(self.call_audio_dir.strip() or Path(self.data_dir) / "call_audio")

    # --- Percezione (docs/perception/PERCEPTION_DESIGN.md): si cambia anche dalla Web UI (sezione `perception`) ---
    perception_enabled: bool = Field(default=False, alias="PERCEPTION_ENABLED")
    # Giorni per cui resta il testo passato dal filtro e le proposte non accettate
    perception_retention_days: int = Field(default=7, alias="PERCEPTION_RETENTION_DAYS")
    # Avvisi che al giorno possono interrompere, e l'orario (di Roma) in cui nessuno interrompe
    perception_alerts_per_day: int = Field(default=3, alias="PERCEPTION_ALERTS_PER_DAY")
    perception_quiet_hours: str = Field(default="22:00-07:00", alias="PERCEPTION_QUIET_HOURS")
    # Ogni quanti minuti si leggono le caselle di posta accese (app.perception.mail), da 5 a 240
    perception_mail_minutes: int = Field(default=15, alias="PERCEPTION_MAIL_MINUTES")

    # --- Avvisi (app.automations.watches, docs/automations/WATCHES_DESIGN.md) ---
    # Ore di casa (TZ) in cui nessun avviso scrive, `HH:MM-HH:MM` anche a cavallo della mezzanotte; vuoto = mai
    watch_quiet_hours: str = Field(default="00:00-09:00", alias="WATCH_QUIET_HOURS")

    # --- Percorsi derivati da data_dir: non configurabili singolarmente ---
    @property
    def perception_db_path(self) -> str:
        """Osservazioni, episodi e proposte della percezione (app.perception.store)."""
        return str(Path(self.data_dir) / "perception.db")

    @property
    def checkpoint_db_path(self) -> str:
        """Checkpoint LangGraph, thread, audit, permessi e memoria vettoriale."""
        return str(Path(self.data_dir) / "checkpoints.db")

    @property
    def users_db_path(self) -> str:
        """Utenti, sessioni e chiavi con nome (app.users.store)."""
        return str(Path(self.data_dir) / "users.db")

    @property
    def tasks_db_path(self) -> str:
        """Task in background e i loro eventi (app.tasks.store)."""
        return str(Path(self.data_dir) / "tasks.db")

    @property
    def automations_db_path(self) -> str:
        return str(Path(self.data_dir) / "automations.db")

    @property
    def calendar_db_path(self) -> str:
        return str(Path(self.data_dir) / "calendar.db")

    @property
    def metrics_db_path(self) -> str:
        """Chiamate LLM, turni e campioni di salute dei servizi."""
        return str(Path(self.data_dir) / "metrics.db")

    @property
    def mcp_db_path(self) -> str:
        """Server MCP registrati dalla UI, impostazioni per tool, prezzi dei modelli e tetti di spesa."""
        return str(Path(self.data_dir) / "mcp.db")

    @property
    def artifacts_dir(self) -> str:
        return str(Path(self.data_dir) / "artifacts")

    @property
    def automation_scripts_dir(self) -> str:
        """Gli script degli step di codice: ci scrive solo chi gestisce l'installazione, mai un tool."""
        return str(Path(self.data_dir) / "automation_scripts")

    @property
    def uploads_dir(self) -> str:
        return str(Path(self.data_dir) / "uploads")

    @property
    def knowledge_base_dir(self) -> str:
        return str(Path(self.data_dir) / "knowledge_base")

    def validate_security(self) -> None:
        """Fail-fast se l'API è esposta senza chiave e senza ALLOW_INSECURE."""
        if not self.api_secret_key.strip() and not self.allow_insecure:
            raise RuntimeError(
                "API_SECRET_KEY non impostata: l'API verrebbe esposta senza autenticazione. "
                "Imposta API_SECRET_KEY in backend/.env oppure ALLOW_INSECURE=1 per ambienti di sviluppo."
            )

settings = Settings()
