# Impostazioni modificabili dalla Web UI: design

**Data:** 27 novembre 2026
**Stato:** principio deciso dal maintainer il 27/11/2026; R1 (canali e Telegram): backend costruito il 27/11/2026 sul ramo `feat/r1-settings-backend` ([sezione 8](#8-r1-come-è-stato-costruito)), interfaccia in costruzione; non ancora provato dal vivo. R2 (ricerca web, agente, metriche, scheduler): costruito il 24/12/2026 sul ramo `feat/r2-settings` ([sezione 11](#11-r2-come-è-stato-costruito-24122026)), non ancora provato dal vivo. R3 (server MCP predefinito): costruito il 24/12/2026 sul ramo `feat/r3-metamcp` ([sezione 12](#12-r3-il-server-mcp-predefinito-24122026)), non ancora provato dal vivo.
**Contesto:** oggi il backend legge 39 impostazioni dal `.env` all'avvio. Solo i provider di modelli si gestiscono dalla Web UI ([PROVIDERS_DESIGN.md, 5.8](../providers/PROVIDERS_DESIGN.md#58-provider-gestiti-dalla-web-ui-pu)). Cambiare il resto vuol dire entrare nel container, scrivere il file e ricreare il backend.

---

## 1. Il principio

Decisione del maintainer del 27/11/2026:

> Quando possibile, un'impostazione si cambia dalla Web UI mentre il servizio gira, invece di stare scritta solo nel `.env`.

- **Il `.env` resta il valore di base**, campo per campo, come per i provider: la UI sovrascrive un campo, "Ripristina il .env" lo riporta al valore del file. Un'istanza nuova parte dal `.env` e funziona senza passare dalla UI.
- **Effetto subito** quando si può (il componente si ricostruisce sotto un lock, come i provider). Quando serve un riavvio, la UI lo dice accanto al campo e dopo il salvataggio ("Salvato: vale dal prossimo riavvio del backend").
- **Restano solo nel `.env`** le impostazioni che servono prima che la UI esista o che la proteggono: la chiave dell'API e di cifratura, `ALLOW_INSECURE`, le origini CORS, il limite di richieste, i percorsi dei dati. Cambiarle dalla UI vorrebbe dire poter togliere la protezione della UI stessa.
- **Credenziali** in sola scrittura (`{set, source}`), cifrate con `secret_box`; senza `API_SECRET_KEY` non si salvano (409 `no_secret_key`). È la regola dei provider.
- **Cosa decide chi riceve i dati o chi comanda l'agente** (livello di un canale, utenti ammessi) chiede una conferma per allargarsi e finisce nell'audit, solo con i nomi dei campi.
- **Nessun tool dell'agente** raggiunge queste API: un test lo controlla, come per i provider.

## 2. Inventario

| Impostazioni | Dove | Fase |
| :--- | :--- | :--- |
| `API_SECRET_KEY`, `ALLOW_INSECURE`, `CORS_ORIGINS`, `RATE_LIMIT`, `DATA_DIR` e percorsi derivati | Solo `.env` | — |
| Provider: `LLAMA_CPP_URL`, `OLLAMA_URL`, `DEFAULT_MODEL`, `*_CLEARANCE`, Bedrock e AWS | UI, subito | ✅ PU |
| Canali: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS`, `TELEGRAM_CLEARANCE`, `WEB_UI_URL`, `CHANNEL_REPLY_TIMEOUT_SECONDS`; e `voice_replies`, solo dalla UI (predefinito acceso, senza variabile) | UI, subito (il canale si riavvia da solo) | **R1**; `voice_replies`: [CHANNELS_DESIGN 8.3](../channels/CHANNELS_DESIGN.md#83-risposte-vocali-terza-parte-di-c4-24122026) |
| Ricerca web: `SEARXNG_URL`, `SEARXNG_ENGINES`, `SEARCH_PRIMARY_LANG`, `SEARCH_FALLBACK_LANG` (sezione `search`, scheda "Ricerca web") | UI, subito | ✅ R2 ([11](#11-r2-come-è-stato-costruito-24122026)) |
| Brave Search API: `BRAVE_SEARCH_API_KEY` (credenziale), con interruttore, budget mensile, prezzo per 1.000 richieste e richieste al secondo (sezione `search`, scheda "Ricerca web"; consumo del mese in `mcp.db`, tabella `search_usage`) | UI, subito | W11 ([09-ROUND3](../status/09-ROUND3-2026-12-07.md)) |
| Agente: `AGENT_OBSERVATION_LIMIT`, `TRUNCATION_LIMIT`, `AGENT_INTERLEAVED_THINKING` (sezione `agent`, scheda "Agente") | UI, subito (il loop li legge quando parte) | ✅ R2 |
| Servizi: `WATCHDOG_URL` (sezione `agent`) | UI, subito | ✅ R2 |
| Sandbox: `FIRECRACKER_API_URL`, `FIRECRACKER_LOG_URL`, `FIRECRACKER_KERNEL_PATH`, `FIRECRACKER_ROOTFS_PATH` | Solo `.env`: la sandbox può ricevere dati `private`, e l'indirizzo decide dove vanno (come `LISTEN_URL` e `SPEECH_URL`) | — |
| Audio delle chiamate: `CALL_AUDIO_DIR` | Solo `.env` (un percorso di dati); l'interruttore `keep_call_audio` è nella sezione `voice` | [VOICE_DESIGN 5.6](../channels/VOICE_DESIGN.md#56-laudio-delle-chiamate-per-un-giorno) |
| Metriche e automazioni: `METRICS_SAMPLE_INTERVAL_S`, `METRICS_RETENTION_DAYS`, `ENABLE_AUTOMATION_SCHEDULER` (sezione `system`, scheda "Agente") | UI, subito: il campionatore e lo scheduler si riavviano da soli | ✅ R2 |
| Mappe: `HORIZON_URL`, `HORIZON_PUBLIC_URL` | Solo `.env`: di lì si leggono i viaggi, che dicono dove va una persona. Vuoto = nessuna mappa nella chat. Il secondo è l'indirizzo dei link nel calendario e sul telefono; vuoto = il primo ([contratto](../maps/TRIP_CARD_CONTRACT.md)) | X1 |
| MetaMCP: `METAMCP_URL`, `METAMCP_API_KEY` (credenziale) (sezione `metamcp`, scheda "Server MCP", scheda del server predefinito) | UI, subito: il catalogo dei tool si ricarica | ✅ R3 ([12](#12-r3-il-server-mcp-predefinito-24122026)) |
| Contesto della conversazione: `MEMORY_AUTOCOMPACT` (acceso), `MEMORY_AUTOCOMPACT_THRESHOLD` (0,8; da 0,5 a 0,95) (sezione `memory`, scheda "Memoria") | UI, subito (vale dal turno successivo) | W23 ([11-USAGE](../status/11-USAGE-2026-12-15.md#w23-as-built-an-explicit-visible-context)) |
| Task in background: `TASKS_DELEGATION_WEB`, `TASKS_DELEGATION_TELEGRAM`, `TASKS_DELEGATION_OTHER` (`auto`, `auto`, `always`; ognuno `auto` / `always` / `never`), `TASKS_CLOUD_PARALLEL` | UI, subito (vale dal turno successivo) | T1 ([T1_CONTRACT.md](../tasks/T1_CONTRACT.md)), W16 ([10-USAGE](../status/10-USAGE-2026-12-14.md#iss-62)) |
| Agenti esterni: `EXECUTORS_ENABLED`, `EXECUTORS_RUNNER_URL`, `EXECUTORS_RUNNER_TOKEN` (credenziale); e, solo dalla UI, `disabled_clis` (CLI spente), `approved_repos` (repository il cui ramo si pubblica da solo) e i quattro limiti (sezione `executors`, scheda "Task"). L'elenco delle CLI è nella configurazione del runner | UI, subito | [T7_1 3](../tasks/T7_1_CONTRACT.md#3-il-backend) |
| Percezione: `PERCEPTION_ENABLED` (spenta), `PERCEPTION_RETENTION_DAYS`, `PERCEPTION_ALERTS_PER_DAY`, `PERCEPTION_QUIET_HOURS`, `PERCEPTION_MAIL_MINUTES` (sezione `perception`) | UI, subito | [PERCEPTION_DESIGN 12](../perception/PERCEPTION_DESIGN.md#12-impostazioni) |
| Avvisi: `WATCH_QUIET_HOURS` (`00:00-09:00`; vuoto = scrivono a qualsiasi ora) | Solo `.env` per ora: la pagina degli avvisi le dice, non le cambia | [WATCHES_DESIGN 4](../automations/WATCHES_DESIGN.md#ore-di-silenzio) |

Una variabile nuova si classifica qui quando si aggiunge (anche "solo `.env`", con il motivo).

## 3. Il meccanismo (R1)

Un modulo generico, `app/core/runtime_settings.py`, che R2 e R3 riusano. I provider restano sul loro modulo ([provider_config.py](../../backend/app/llm/provider_config.py)), che ha regole proprie (indirizzo, livello, tipi).

- **Sezioni dichiarate nel codice.** Ogni sezione ha un id (`channels`, poi `search`, ...), i campi con l'attributo di `Settings` da cui viene il valore di base, il tipo e il validatore, quali sono credenziali, e una funzione `apply()` chiamata dopo un salvataggio (sotto un lock) che rende effettivo il cambio. Un campo che non si applica subito ha `restart: true`.
- **Tabella `runtime_settings` in `mcp.db`:** `(section, key, value_json, updated_at)`; le credenziali di una sezione in una riga cifrata `(section, "__secrets__", sealed)`. Una riga assente = vale il `.env`.
- **Lettura:** `runtime_settings.get(section, key)` restituisce il valore effettivo (UI, altrimenti `.env`, altrimenti default). Il codice che oggi legge `settings.telegram_*` o `settings.web_ui_url` legge da qui.
- **Audit:** `settings_update`, `settings_reset`, con sezione e nomi dei campi; mai i valori delle credenziali.

## 4. Canali (R1)

- **Campi della sezione `channels`:** `web_ui_url` (URL http/https o vuoto), `reply_timeout_seconds` (intero 30-3600).
- **Campi della sezione `telegram`:** `enabled` (bool, default vero se c'è il token), `allowed_users` (lista di id interi positivi), `clearance` (`public` o `internal`; `private` non si concede mai: decisione 2 di [CHANNELS_DESIGN.md](../channels/CHANNELS_DESIGN.md)), `voice_replies` (bool, predefinito vero, senza variabile del `.env` e senza conferma: a una nota vocale la risposta arriva anche a voce); credenziale `bot_token`.
- **Applicare:** dopo un salvataggio della sezione `telegram` il hub ferma il canale Telegram se c'è, lo toglie, ne costruisce uno nuovo dai valori effettivi e lo avvia. Senza token, spento o senza utenti ammessi: resta fermo, e lo stato lo dice. Il hub guadagna `unregister(channel_id)` e `replace(channel)`.
- **Conferme:** alzare `clearance` da `public` a `internal`, e aggiungere un id ad `allowed_users`, vogliono `confirm: true` (409 `confirm_required` senza): chi è ammesso comanda l'agente. Togliere un utente o abbassare il livello no.
- **Prova:** "Prova il bot" chiama `getMe` con il token salvato o con quello della bozza e restituisce solo `{ok, bot_username, error}`. Il token non torna mai indietro, nemmeno nell'errore (la redazione di [telegram.py](../../backend/app/channels/telegram.py)).
- **Stato:** `running` (il ciclo di polling è attivo), `last_error` (l'ultimo errore della Bot API, già ripulito), `ignored` (messaggi scartati per tipo).

## 5. API (contratto di R1)

Tutte con la chiave dell'API. Errori come i provider: `{"detail": {"code", "message"}}`, 409 per i conflitti, 422 per un valore non valido, 404 per una sezione che non esiste.

```
GET  /v1/settings/channels
  -> {"web_ui_url": {"value", "source"}, "reply_timeout_seconds": {"value", "source"},
      "telegram": {"enabled": {"value", "source"}, "allowed_users": {"value": [int], "source"},
                   "clearance": {"value", "source"}, "voice_replies": {"value": bool, "source"}, "secrets": {"bot_token": {"set": bool, "source": "env"|"ui"|null}},
                   "status": {"running": bool, "last_error": str|null, "ignored": {kind: int}}},
      "can_store_secrets": bool}
     # source: "env" | "ui" | "default"

PATCH /v1/settings/channels
  {"fields"?: {"web_ui_url"?: str|null, "reply_timeout_seconds"?: int|null},
   "telegram"?: {"fields"?: {"enabled"?: bool|null, "allowed_users"?: [int]|null, "clearance"?: str|null,
                             "voice_replies"?: bool|null},
                 "secrets"?: {"bot_token"?: str|null}},
   "confirm"?: bool}
  -> come GET          # null = togli il valore della UI (torna al .env)
  409 confirm_required (livello alzato o utente aggiunto senza confirm), 409 no_secret_key

POST /v1/settings/channels/reset           -> come GET   # toglie ogni valore della UI dei canali
POST /v1/settings/channels/telegram/test   corpo facoltativo {"secrets": {"bot_token": str}}
  -> {"ok": bool, "bot_username": str|null, "error": str|null}
```

## 6. Interfaccia (R1)

Una scheda "Canali" nelle impostazioni:

- **Telegram:** stato (attivo, fermo con il motivo, ultimo errore), interruttore, token in sola scrittura con "Prova il bot" (mostra `@nome_del_bot`), risposte a voce alle note vocali (interruttore), utenti ammessi (lista di id, aggiungi e togli; aggiungere chiede conferma: "L'utente <id> potrà dare comandi all'agente"), livello senza conferma (`public` o `internal`, alzarlo chiede conferma), "Ripristina il .env". Un aiuto breve: come creare il bot con BotFather e come trovare il proprio id (per esempio scrivendo a un bot come @userinfobot).
- **Generale:** indirizzo della Web UI per i link, attesa massima della risposta.
- Ogni campo dice da dove viene il valore (`.env`, UI, default), come nella scheda Provider.

## 7. Ordine di costruzione

| Fase | Contenuto |
| :--- | :--- |
| **R1** | Modulo generico, sezione `channels` con Telegram, scheda "Canali", riavvio a caldo del canale |
| **R2** | Ricerca web, limiti dell'agente, watchdog, Firecracker, metriche, scheduler |
| **R3** | MetaMCP con riconnessione |

## 8. R1 come è stato costruito

Il backend, il 27/11/2026, sul ramo `feat/r1-settings-backend` (da `dev`). Non provato con un bot vero.

- **Modulo [`runtime_settings.py`](../../backend/app/core/runtime_settings.py)**: `Section` e `Field` come in 3. Le sezioni stanno nei moduli di `SECTION_MODULES` (oggi [`channels/config.py`](../../backend/app/channels/config.py)): R2 e R3 ne aggiungono uno. `channels` e `telegram` sono due sezioni; `telegram` è una *parte* di `channels` (le API la mostrano dentro, non ha route sue). Lettura con `get(sezione, campo)` o `snapshot(sezione)`; scrittura solo da `update` e `reset`, sotto un lock, con `apply()` della sezione dentro il lock.
- **Tabella** `runtime_settings` in `mcp.db`, creata da `startup.init_storage`. La riga `(sezione, "__secrets__")` contiene `{"names", "sealed"}`: i nomi in chiaro servono a dire `{set: true}` quando la credenziale non si legge più (come `secret_names` dei provider).
- **Il hub** legge `web_ui_url` e `reply_timeout_seconds` effettivi a ogni messaggio; `telegram.from_settings` legge token, `enabled`, utenti e livello effettivi. `TELEGRAM_CLEARANCE` del `.env` segue la regola di prima (public o internal, il resto vale public); dalla UI `private` è un 422.
- **A caldo**: `ChannelHub.unregister(id)` e `replace(canale)`, serializzate da un lock del hub; `replace` ferma il vecchio canale e avvia il nuovo solo se il hub è già partito (altrimenti parte con il hub). Dopo un salvataggio o un ripristino di `telegram`, `telegram.apply_settings()` costruisce il canale dai valori effettivi e lo sostituisce, o toglie quello che c'era se ora è spento, senza token o senza utenti.
- **Un turno in corso durante il cambio** risponde con il canale registrato al momento della consegna, e con il suo livello; se il canale è stato tolto, la risposta resta nell'app.
- **Stato**: `TelegramChannel.running` e `last_error` (l'ultimo errore della Bot API, già ripulito; torna `null` dopo una `getUpdates` riuscita). "Prova il bot" chiama `getMe` con il trasporto che aggiunge il token solo al percorso e restituisce l'errore ripulito.
- **Verifica**: 65 test in `tests/test_runtime_settings_api.py` con una Bot API finta, più il controllo esteso in `test_provider_config_api.py` (nessun modulo dell'agente chiama `update`, `reset` o `view`, né importa le route). 18 mutazioni delle righe chiave: 16 colte; restano la redazione ripetuta in "Prova il bot" (l'errore è già ripulito dalla chiamata alla Bot API) e una variante di `running` equivalente dopo lo stop.

Precisazioni rispetto a 5 (le forme delle risposte non cambiano):

- **Percorsi**: `GET`, `PATCH` e `POST .../reset` sono `/v1/settings/{section}`; in R1 esiste solo `channels`, ogni altro nome (anche `telegram`) è 404 `not_found`. `POST /v1/settings/channels/telegram/test` è fisso.
- **422**: `{"detail": {"code": "invalid", "message"}}`, con un messaggio che non ripete il valore. Un corpo che non è un oggetto JSON riceve il 422 standard di FastAPI. Chiavi sconosciute (un campo, una parte, una credenziale) sono 422.
- **Tutto o niente**: una `PATCH` con un valore non valido, una conferma mancante o un token senza `API_SECRET_KEY` non salva nemmeno gli altri campi della richiesta.
- **Conferme** sul valore effettivo prima e dopo: anche un `null` che riporta al `.env` un livello più alto o utenti in più chiede `confirm`. Il **ripristino** non chiede conferme: rimette il `.env`, che scrive chi gestisce l'istanza.
- **`last_error`** dice anche perché il canale non si costruisce quando la UI non può dedurlo dai campi: token salvato illeggibile (`API_SECRET_KEY` cambiata), `TELEGRAM_ALLOWED_USERS` del `.env` non valida (allora `allowed_users` vale `[]` con origine `env`). Spento, senza token o senza utenti: `last_error` è `null` e la UI lo legge dai campi.
- **Valori**: il token deve avere la forma `<id>:<segreto>` (422 altrimenti, anche nella bozza di "Prova il bot"); `allowed_users` torna ordinata e senza ripetizioni, al massimo 100 id; `reply_timeout_seconds` è un intero; `web_ui_url` perde la barra finale, e `""` dalla UI vuol dire "nessun link" (diverso da `null`, che torna al `.env`). `enabled` ha origine `default` finché la UI non lo imposta.
- **`restart`** esiste in `Field` ma non è nelle risposte: nessun campo di R1 vuole un riavvio. R2 lo aggiunge al contratto quando serve.

## 9. La sezione `memory` (W23, 15/12/2026)

Il contesto della conversazione ([11-USAGE, W23](../status/11-USAGE-2026-12-15.md#w23-as-built-an-explicit-visible-context)). Dichiarata in [`memory/context_config.py`](../../backend/app/memory/context_config.py), mostrata nella scheda "Memoria" delle impostazioni, stesse route delle altre sezioni (`GET`, `PATCH`, `POST .../reset` su `/v1/settings/memory`).

- **Campi:** `autocompact` (bool, predefinito acceso; `.env`: `MEMORY_AUTOCOMPACT`) e `autocompact_threshold` (quota della finestra del modello, 0,5-0,95, predefinita 0,8; `.env`: `MEMORY_AUTOCOMPACT_THRESHOLD`). Un valore fuori intervallo è un 422 dalla UI, e dal `.env` vale il predefinito (con il motivo in `env_errors`).
- **Quando valgono:** `retrieve_memory.conversation_window` li legge a ogni turno (`context_config.autocompact_settings()`, che ricade sui predefiniti se la lettura fallisce). Nessuna credenziale, nessuna conferma, nessun `apply`.
- **Cosa fanno:** con `autocompact` acceso e la finestra del modello nota, si ripiega quando i messaggi non riassunti con le parti fisse del prompt supererebbero `autocompact_threshold` della finestra; senza finestra restano i limiti fissi (20 messaggi, circa 6000 token); spento, non si ripiega mai da solo.
- **UI:** interruttore, soglia in percentuale (50-95) con il pulsante "torna al .env" per campo e "Ripristina il .env" per la sezione.

## 10. Le sezioni `voice` e `models` (23/12/2026)

Una scheda sola, «Voce e modelli», con due riquadri. Stesse route delle altre sezioni, tutto vale subito, nessuna credenziale e nessuna conferma.

- **`voice`** ([`channels/voice_config.py`](../../backend/app/channels/voice_config.py)): `listen_engine` (`model` o `server`; `server` è un 422 senza `LISTEN_URL`), `listen_model` (`VOICE_MODEL`),
  `speech_engine` (`model` o `server`; `server` è un 422 senza `SPEECH_URL`), `speech_model` (vuoto = lo stesso che ascolta), `voice_name` (`VOICE_NAME`), `server_voice`, `language`
  (`VOICE_LANGUAGE`), `call_pause_ms`, `check_heard` (controllo delle parole, predefinito acceso) e `vocabulary` (parole dell'utente, al massimo 2000 caratteri). Lo stato dice se i due server
  rispondono e quali voci ci sono. `LISTEN_URL` e `SPEECH_URL` non si cambiano dalla UI: decidono dove vanno l'audio e il testo delle risposte.
  `keep_call_audio` (`on`/`off`, predefinito spento) conserva per un giorno le frasi delle chiamate; spento, anche con il ripristino, la sua `apply` cancella tutto ([VOICE_DESIGN 5.6](../channels/VOICE_DESIGN.md#56-laudio-delle-chiamate-per-un-giorno)).
- **`models`** ([`agent/role_config.py`](../../backend/app/agent/role_config.py)): un campo per ruolo di servizio, base `ROLE_MODELS`; vuoto = il modello della conversazione, anche se il `.env` ne indica
  uno. Il revisore della modalità auto non c'è, perché usa sempre il modello del turno.

## 11. R2: come è stato costruito (24/12/2026)

Le impostazioni rimaste nel solo `.env`, con lo stesso modulo e le stesse route delle altre sezioni (`GET`, `PATCH`, `POST .../reset` su `/v1/settings/{sezione}`). Tutto vale subito: nessun campo vuole un riavvio.

| Sezione | Campo | Base (`.env`) | Valori | Conferma (`confirm: true`) |
| :--- | :--- | :--- | :--- | :--- |
| `search` | `searxng_url` | `SEARXNG_URL` | URL http/https o vuoto (= spento); perde la barra finale | quando cambia verso un indirizzo non vuoto diverso: riceve il testo delle ricerche |
| | `searxng_engines` | `SEARXNG_ENGINES` | lista di nomi `[a-z0-9 _.-]`, al massimo 20 | |
| | `primary_lang`, `fallback_lang` | `SEARCH_PRIMARY_LANG`, `SEARCH_FALLBACK_LANG` | codice come `it`, `en`, `it-IT`; il ripiego può essere vuoto | |
| `agent` | `observation_limit` | `AGENT_OBSERVATION_LIMIT` | intero 500-50.000 | |
| | `truncation_limit` | `TRUNCATION_LIMIT` | intero 5.000-400.000, non sotto `observation_limit` | |
| | `interleaved_thinking` | `AGENT_INTERLEAVED_THINKING` | `auto`, `on`, `off` | |
| | `watchdog_url` | `WATCHDOG_URL` | URL http/https o vuoto (= spento) | |
| `system` | `metrics_sample_interval_s` | `METRICS_SAMPLE_INTERVAL_S` | 0 (= spento) o 10-3.600 | |
| | `metrics_retention_days` | `METRICS_RETENTION_DAYS` | intero 1-365 | quando si abbassa: la pulizia cancella le metriche più vecchie |
| | `automation_scheduler` | `ENABLE_AUTOMATION_SCHEDULER` | bool | |

- **Lettura:** `runtime_settings.effective(sezione)` dà tutti i campi, con i predefiniti dichiarati se la lettura fallisce; le funzioni di ogni modulo (`searxng_config`, `agent_limits`, `system_settings`, ...) passano da lì. L'agent loop legge i limiti una volta, quando parte o riprende.
- **Un valore del `.env` fuori intervallo** vale il predefinito, con il motivo in `env_errors`. `METRICS_RETENTION_DAYS` oltre 365 vale 365: il predefinito cancellerebbe metriche che si volevano tenere. Per lo stesso motivo, se la conservazione non si legge la pulizia salta.
- **Vincolo tra campi** (`Section.check`): una modifica che tocca `observation_limit` o `truncation_limit` e li lascia in conflitto è un 422; se il conflitto viene dal `.env`, il tetto vale il più grande tra il predefinito e `observation_limit`.
- **`apply`:** `search` svuota la cache delle ricerche e i motori sospesi; `agent` svuota la cache del watchdog; `system` chiama `startup.apply_system_settings`: il campionatore riparte sempre (così una conservazione più corta pulisce subito), lo scheduler si ferma o parte solo se cambia. I job girano sul loop del servizio, che `startup.start` ricorda anche a scheduler spento. Prima di `startup.start` e dopo `stop` non parte nulla.
- **Stato:** `search.status.searxng_reachable` e `agent.status.watchdog_reachable` (`null` se spenti; una richiesta con 2 s di attesa a ogni lettura della sezione); `system.status.sampler_running` e `scheduler_running`.
- **Le valutazioni** (`app.evals --interleaved`, anche il predefinito `auto`) forzano il pensiero tra i passi per la sola loro esecuzione con `reasoning.forced_interleaved`, sopra UI e `.env`.
- **UI:** i campi di SearXNG nella scheda "Ricerca web" (il ripristino della scheda vale per Brave e SearXNG insieme); la scheda nuova "Agente" con i riquadri "Limiti e modelli" e "Metriche e automazioni".

Differenze dal contratto: il ripiego della lingua può essere vuoto (= non si riprova, come prima con `SEARCH_FALLBACK_LANG=`); nel `.env` i nomi dei motori si accettano anche in maiuscolo (si salvano in minuscolo); il vincolo dal `.env` qui sopra.

## 12. R3: il server MCP predefinito (24/12/2026)

La sezione `metamcp` ([`mcp/config.py`](../../backend/app/mcp/config.py)), con le route delle altre sezioni (`GET`, `PATCH`, `POST .../reset` su `/v1/settings/metamcp`) e `POST /v1/settings/metamcp/test`. Con essa la fase R è finita.

- **Campi:** `url` (`METAMCP_URL`; http/https o vuoto = nessun server predefinito) e la credenziale `api_key` (`METAMCP_API_KEY`, solo caratteri visibili). Se le impostazioni non si leggono valgono quelle del `.env`: è un collegamento, non un limite.
- **La chiave è legata al suo indirizzo**, come quelle dei provider ([5.8.9](../providers/PROVIDERS_DESIGN.md#589-credenziali-legate-allindirizzo)): un indirizzo diverso senza la chiave scritta nella stessa richiesta è 409 `secret_required`; quella del `.env` vale solo per l'indirizzo del `.env`, anche togliendo quella della UI. In più la regola vale alla lettura: se il `.env` cambia e la chiave del `.env` si trova accanto a un indirizzo salvato dalla UI diverso dal suo, non parte (`status.key_withheld`).
- **Conferma** (409 `confirm_required`) per un indirizzo non vuoto diverso, sul valore effettivo prima e dopo. Il ripristino non la chiede al backend (come le altre sezioni): la chiede la UI.
- **Ciò che era stato scelto per il server di prima si azzera** prima di salvare, anche con il ripristino; se non si riesce, non si salva nulla. Le tre cose non portano il nome del server predefinito: la sensibilità (`mcp_flow_settings`) è per prefisso o nome del tool, le impostazioni dei tool (`mcp_tool_settings`) per nome del catalogo, i permessi (`tool_permissions` e quelli della chat) per nome senza prefisso. Quindi si tolgono: sensibilità e impostazioni di tutto ciò che non è di un server aggiunto dalla UI (`<id>`, `<id>__...`), e i permessi di ogni tool che non è di questo codice, **anche quelli dei server aggiunti dalla UI**, che non si distinguono. Restare senza indirizzo non azzera: lo fa l'indirizzo che arriva dopo.
- **Dopo il salvataggio** il client vecchio si chiude (senza aspettare una chiamata in corso) e il catalogo si ricarica; una ricarica partita prima del cambio si ripete. Un server che non risponde non annulla il salvataggio: lo dicono lo stato e la scheda, e i tool di prima non restano.
- **Prova:** con la bozza, senza salvare, solo `{ok, tools, error}`. Con un indirizzo nuovo la chiave di quello di prima non parte e non si fa nessuna richiesta. Il client MCP toglie la chiave dai suoi errori e dalle sue righe di log.
- **Lettori:** `store.builtin_server` (hub, campioni di salute) e `/v1/status` usano i valori effettivi.

**Cosa resta fuori:**

- Un turno già in corso al momento del cambio tiene la classificazione letta quando è partito, e una conferma già in attesa, se approvata dopo, esegue sul server nuovo.
- Un cambio di `METAMCP_URL` nel `.env` (con un riavvio) non azzera le scelte: l'azzeramento segue i cambi fatti dalla UI.
- Il server nuovo che esponga tool con il prefisso di un server aggiunto dalla UI prende il nome di quei tool, e con esso la loro classificazione (succedeva già cambiando il `.env`).
- La fiducia nel nome resta: i tool `proxmox-mcp__*` del server predefinito contano come tool di questo codice (`BUILTIN_NAMESPACES`), quindi quelli di sola lettura non chiedono conferma nemmeno sul server nuovo. Uno step di un'automazione che chiama un tool MCP chiama quello con lo stesso nome.
- Con `METAMCP_API_KEY` impostata, per un server nuovo senza autenticazione va scritta comunque una chiave: quella del `.env` non si può "togliere", come per i provider.
