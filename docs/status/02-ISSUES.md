# 02 — Problemi rilevati

Assessment del 2026-10-26. Severità: **S1** bug attivo in produzione · **S2** blocca qualità o sviluppo · **S3** debito tecnico · **S4** cosmetico.

| ID | Titolo | Sev. | Area | Stato |
| :--- | :--- | :---: | :--- | :--- |
| [ISS-01](#iss-01) | Retention automazioni rotta (`older_than_days`) | S1 | backend/automations | ✅ Risolto (`7205e75`) |
| [ISS-02](#iss-02) | `logger` non definito in `api.py` | S1 | backend/api | ✅ Risolto (`7205e75`) |
| [ISS-03](#iss-03) | `GET /v1/threads` → 500 su DB checkpoint vuoto | S1 | backend/api | ✅ Risolto (`7205e75`) |
| [ISS-04](#iss-04) | Suite di test che non termina (dipendenze live) | S2 | test | ✅ Risolto (`0021414`) |
| [ISS-05](#iss-05) | Test falliti (guardrails, tool_safety, modes, automations_api) | S2 | test | ✅ Risolto (`0021414`) |
| [ISS-06](#iss-06) | CI non versionata e troppo permissiva | S2 | CI | ✅ Risolto (A4) |
| [ISS-07](#iss-07) | Ambiente locale rotto dopo lo spostamento in `projects/` | S2 | dev env | ✅ Risolto (`b20e63b`) |
| [ISS-08](#iss-08) | 208 errori ruff | S3 | backend | ✅ Risolto (A4) |
| [ISS-09](#iss-09) | Moduli monolitici, backend non strutturato a pacchetti | S3 | architettura | 🟡 Pacchetti fatti, restano funzioni lunghe |
| [ISS-10](#iss-10) | Fallback MCP legacy e shim di retrocompatibilità | S3 | backend | ✅ Risolto (B4, B5) |
| [ISS-11](#iss-11) | Bundle frontend unico da 947 kB | S3 | frontend | ✅ Risolto (Fase C) |
| [ISS-12](#iss-12) | Warning oxlint (hook deps, catch inutilizzati) | S4 | frontend | ✅ Risolto (A4) |
| [ISS-13](#iss-13) | `dev` non mergiato in `main` (100 commit) | S3 | processo | ✅ Risolto (A5, `v0.9.0`) |
| [ISS-14](#iss-14) | Documentazione disallineata | S4 | docs | ✅ Risolto (A5) |
| [ISS-15](#iss-15) | `pytest` assente nel container di produzione | S2 | deploy/test | ✅ Risolto (`b20e63b`) |
| [ISS-16](#iss-16) | Attesa di 180 s sul caricamento del modello anche se il load fallisce | S1 | backend/providers | ✅ Risolto (`b20e63b`) |
| [ISS-17](#iss-17) | I test non isolavano i dati persistenti | S1 | test | ✅ Risolto (`b20e63b`) |
| [ISS-18](#iss-18) | Fallback della sandbox: codice LLM eseguito dentro `agent-backend` | S2 | backend/registry | ✅ Risolto (fallback con approvazione) |
| [ISS-19](#iss-19) | PLAN ignorava la modalità di sicurezza scelta dall'utente | S1 | backend/graph | ✅ Risolto (`0021414`) |
| [ISS-20](#iss-20) | Fallback del router: "ct"/"vm" cercati come sottostringhe | S3 | backend/router | ✅ Risolto (`0021414`) |
| [ISS-21](#iss-21) | Risoluzione template non deterministica (template sbagliato creato) | S1 | backend/automations | ✅ Risolto (`0021414`) |
| [ISS-22](#iss-22) | Modello di embedding scaricato a runtime da HuggingFace | S2 | deploy | ✅ Risolto (`16eae3a`) |
| [ISS-23](#iss-23) | Il router chiama l'LLM con `requests` diretto, scavalcando i provider | S3 | backend/router | ✅ Risolto in B8 |
| [ISS-24](#iss-24) | Letta non in esecuzione su CT 102: niente memoria archivistica né summary persistenti | S2 | infra/memoria | ✅ Risolto (Letta rimosso, E1) |
| [ISS-25](#iss-25) | Recupero dei thread dai checkpoint a ogni apertura; `verify_api_key` triplicata | S3 | backend | ✅ Risolto (B10) |
| [ISS-26](#iss-26) | Agent loop lento sui modelli locali: prompt non riusabile dalla cache di llama.cpp e osservazioni senza limite | S2 | backend/agent, infra LLM | ✅ Risolto (backend 2026-10-27, cache di LFM2.5 2026-10-31) |
| [ISS-27](#iss-27) | Eval `planning/new-service` e `rollback/ip-only` da rivedere insieme a ProxmoxMcp | S3 | evals, ProxmoxMcp | Rimandato |
| [ISS-28](#iss-28) | La selezione dei tool a volte mette chiamate inventate in `final_answer`, che il loop mostra come risposta | S2 | agent loop | ✅ Risolto 2026-10-31 |
| [ISS-29](#iss-29) | Gli step agentici delle automazioni non usano mai i tool | S1 | automazioni | ✅ Risolto 2026-11-02 |
| [ISS-30](#iss-30) | In chat il loop non riprende dopo un'approvazione | S1 | agent loop | ✅ Risolto 2026-11-02 |
| [ISS-31](#iss-31) | Nei piani un'approvazione è trattata come un errore e annulla i passi fatti | S1 | agente/piani | ✅ Risolto 2026-11-02 |
| [ISS-32](#iss-32) | Nelle run l'approvazione non esegue il tool, o lascia la run ferma | S1 | automazioni | ✅ Risolto 2026-11-02 |
| [ISS-33](#iss-33) | `normalize_proposal`: comportamenti dubbi fissati dai test | S3 | backend/automations | 🟡 Da decidere caso per caso |
| [ISS-34](#iss-34) | Lo `sync` di un turno in corso manda sempre vuoti tool, traccia e piano | S3 | backend/streaming | ✅ Risolto (tool e traccia 2026-11-30, piano 2026-12-24) |
| [ISS-35](#iss-35) | La Web UI ignora gli eventi `approval_required` e `status` | S4 | frontend | ✅ Risolto (`status` 2026-12-06, `approval_required` 2026-12-24) |
| [ISS-36](#iss-36) | Le sessioni di streaming finite restano in memoria | S3 | backend/streaming | ✅ Risolto (2026-12-23) |
| [ISS-37](#iss-37) | `POST /v1/chat/stop` su un turno già finito salva comunque "interrotta" | S4 | backend/api | ✅ Risolto (T0, 2026-11-30) |
| [ISS-38](#iss-38) | La ricerca web non porta nel contesto i prodotti che Bing non indicizza | S2 | ricerca web | 🟢 Parte nel codice fatta (2026-11-26); resta un motore in più in SearXNG |
| [ISS-39](#iss-39) | Un'immagine sul modello Vision esaurisce la VRAM, chiude il modello e in chat compare HTTP 502 | S1 | vision / LLM | 🟢 Parte nel codice fatta (2026-11-26); resta il preset sull'host della GPU |
| [ISS-40](#iss-40) | Un'approvazione di chat scaduta risponde 404, oppure viene accettata dopo i 5 minuti | S1 | approvazioni | 🟢 Fatto nel codice (2026-11-26); resta la classificazione dei server Minecraft sull'istanza |
| [ISS-41](#iss-41) | Un messaggio mandato mentre un turno lavora viene salvato ma non elaborato; Telegram lo scarta | S2 | backend/streaming | ✅ Risolto (T0, 2026-11-30) |
| [ISS-42](#iss-42) | Lo stop non ferma il piano e il grafo arriva comunque in fondo; `timeout_seconds` delle modalità non è letto | S3 | backend/agent | 🟢 Chiuso (2026-12-24); un tool già partito non si interrompe |
| [ISS-43](#iss-43) | Il rollback del piano chiama il client MCP direttamente, senza registry, controlli e audit | S2 | backend/agent, sicurezza | ✅ Risolto (2026-11-30); restano le inverse dei tool interni (T3) |
| [ISS-44](#iss-44) | Una run annullata durante l'ultimo step finisce `completed`; nessun pulsante per annullare una run | S3 | automazioni | ✅ Risolto (T0, 2026-11-30) |
| [ISS-45](#iss-45) | `trigger_automation_run` esegue la run dentro il turno della chat | S3 | automazioni | ✅ Risolto (2026-11-30) |
| [ISS-46](#iss-46) | Un piano vecchio della conversazione veniva rieseguito da ogni turno `act` con `execute` | S1 | backend/agent | ✅ Risolto (2026-11-30) |
| [ISS-47](06-USAGE-2026-12-06.md#iss-47) | In ask/act/plan la risposta non arriva in streaming (risposta dentro il JSON della selezione; Strata non trasmette con lo schema) | S1 | agent loop / streaming | ✅ Risolto (2026-12-06); resta ~10 s di selezione muta su Strata |
| [ISS-48](06-USAGE-2026-12-06.md#iss-48) | Uno stream interrotto (iOS in background, rete) non viene mai ripreso: "Load failed" fino al reload | S1 | frontend/streaming | ✅ Risolto (2026-12-06) |
| [ISS-49](06-USAGE-2026-12-06.md#iss-49) | Approvazioni in chat: pannello senza ripresa, `final` che si può perdere, risoluzione che blocca l'event loop | S1 | approvazioni | ✅ Risolto (2026-12-06) |
| [ISS-50](06-USAGE-2026-12-06.md#iss-50) | Troppe approvazioni: tool MCP di lettura come modifiche, parole comuni come testo esterno, conversazione resa privata da un fatto qualsiasi | S2 | sicurezza/UX | ✅ Risolto (2026-12-06); resta la doppia scheda per una chiamata |
| [ISS-51](06-USAGE-2026-12-06.md#iss-51) | Un task in attesa di approvazione non scade mai; un riavvio lo fa fallire | S2 | task | ✅ Risolto (2026-12-06) |
| [ISS-52](06-USAGE-2026-12-06.md#iss-52) | Conversazione nuova assente dalla cronologia, titolo non aggiornato; `GET /v1/threads` da 128 KB | S2 | frontend | ✅ Risolto (2026-12-06) |
| [ISS-53](06-USAGE-2026-12-06.md#iss-53) | Metriche live: modalità "chat" durante un turno instradato altrove | S3 | streaming/metriche | ✅ Risolto (2026-12-06) |
| [ISS-54](06-USAGE-2026-12-06.md#iss-54) | Il selettore parte dal predefinito di `.env` e non dal modello caricato; manca la conferma prima dello swap | S2 | frontend/modelli | ✅ Risolto (2026-12-06) |
| [ISS-55](06-USAGE-2026-12-06.md#iss-55) | Bedrock: parametri rifiutati (Ergo vuole `temperature=1`), modelli non abilitati in elenco, errori fuorvianti | S2 | provider cloud | ✅ Risolto (2026-12-06) |
| [ISS-56](06-USAGE-2026-12-06.md#iss-56) | Mobile: la lista dei modelli esce dallo schermo; le tabelle si schiacciano | S2 | frontend/mobile | ✅ Risolto (2026-12-06) |
| [ISS-57](06-USAGE-2026-12-06.md#iss-57) | Impostazioni: modello predefinito a testo libero; la chat non vede il cambio senza reload | S3 | frontend/impostazioni | ✅ Risolto (2026-12-06) |
| [ISS-58](06-USAGE-2026-12-06.md#iss-58) | Primo caricamento: schermo di un colore solo per qualche secondo (non riprodotto in LAN) | S3 | frontend | 🟢 Fatto nel codice (2026-12-06); da misurare sul telefono |
| [ISS-59](06-USAGE-2026-12-06.md#iss-59) | Una richiesta con "tool" ed "elenco" riceve il catalogo dei tool invece di essere eseguita | S2 | agent loop | ✅ Risolto (2026-12-06) |
| [ISS-60](06-USAGE-2026-12-06.md#iss-60) | Altri difetti del frontend: coda dopo lo stop, stream di un altro thread, accessibilità | S3 | frontend | ✅ Risolto (2026-12-06) |
| [ISS-61](06-USAGE-2026-12-06.md#iss-61) | Task e Telegram: punti aperti dei contratti T0-T5b e difetti trovati in revisione | S2 | task/canali | 🟢 T-1…T-9 fatti (2026-12-06); restano T4c e i punti in 07 §4 |
| [ISS-62](10-USAGE-2026-12-14.md#iss-62) | Ogni turno `act` o `plan` diventa un task in background, anche una domanda al calendario da 15 secondi: la delega è tutto o niente | — | backend/task | 🟢 Installato (W16, 2026-12-14): delega `auto`/`always`/`never` per canale e per messaggio |
| [ISS-63](10-USAGE-2026-12-14.md#iss-63) | Un task in background non si può ispezionare: il link del pannello apre la conversazione, i passi salvati hanno solo il nome del tool | — | frontend/task | 🟢 Installato (W17, 2026-12-14): pagina del task con la timeline |
| [ISS-64](10-USAGE-2026-12-14.md#iss-64) | Il testo che il modello scrive prima di chiamare i tool viene scartato: niente note di avanzamento | — | backend/agent loop | 🟢 Installato (W18, 2026-12-14): note di avanzamento |
| [ISS-65](10-USAGE-2026-12-14.md#iss-65) | La chat tiene ogni pezzo di un task finito come messaggio a sé (scheda "Ci penso io", approvazioni anche scadute, risultato) | — | frontend/chat | 🟢 Installato (W18, 2026-12-14): un blocco per richiesta |
| [ISS-66](10-USAGE-2026-12-14.md#iss-66) | Calendario su mobile: ogni evento è un puntino dello stesso colore, senza titolo; la UI non permette un colore per evento | — | frontend/calendario | 🟢 Installato (W19, 2026-12-14): etichette con colore, barre su mobile, corsie per le sovrapposizioni |
| [ISS-67](11-USAGE-2026-12-15.md#iss-67) | L'agente non può creare né assegnare le etichette del calendario | — | backend/calendario | ✅ Risolto e verificato dal vivo (W20, 2026-12-15) |
| [ISS-68](11-USAGE-2026-12-15.md#iss-68) | L'agente ripete "la lista è stata troncata": `calendar_list_events` restituisce 47 KB e il loop taglia a 40.000 caratteri | — | backend/agent loop | ✅ Risolto e verificato dal vivo (W20, 2026-12-15) |
| [ISS-69](11-USAGE-2026-12-15.md#iss-69) | Il contesto non si vede né si controlla: riassunto progressivo invisibile, budget fissi che ignorano la finestra del modello | — | backend/frontend/contesto | ✅ Risolto e verificato dal vivo (W23, 2026-12-15); resta che llama-swap dichiara la finestra solo per il modello caricato |
| [ISS-70](11-USAGE-2026-12-15.md#iss-70) | Qwen4 GSQ "non vede" le immagini: la visione si deduceva dal nome del modello | — | backend/vision | ✅ Risolto e verificato dal vivo (W21, 2026-12-15): la visione viene da ciò che il server dichiara |
| [ISS-71](11-USAGE-2026-12-15.md#iss-71) | Un gioco fatto in chat si raggiunge solo da Automazioni → Artefatti e si scarica come `.md` | — | backend/frontend/artefatti | ✅ Risolto (download W22, artefatti in chat W24, 2026-12-15) |
| [ISS-72](11-USAGE-2026-12-15.md#iss-72) | Le risposte sono solo Markdown: niente grafici, schede o immagini | — | frontend/risposte | 🟢 Costruiti grafici, diagrammi Mermaid, schede dai risultati dei tool e immagini dal backend (W25, 2026-12-15); restano le schede dei progressi di download; video rinviato per decisione |
| [ISS-73](11-USAGE-2026-12-15.md#iss-73) | La sandbox del codice ripiega sull'esecuzione senza isolamento: l'API Firecracker risponde ma nessuna microVM parte | — | sicurezza/sandbox | 🟡 Aperto, fuori da questo repository; il codice cade nel ripiego con approvazione |
| [ISS-74](11-USAGE-2026-12-15.md#iss-74) | Le immagini esterne nelle risposte erano un'uscita di dati (il browser le caricava subito) | — | sicurezza/frontend | ✅ Risolto e verificato dal vivo (2026-12-15) |
| [ISS-75](11-USAGE-2026-12-15.md#iss-75) | Il backend girava in UTC: data e ora dell'agente, "oggi" del calendario e `HH:MM` dei messaggi sfasati | — | deploy/configurazione | ✅ Risolto con `TZ` e verificato dal vivo (2026-12-15) |
| [ISS-76](11-USAGE-2026-12-15.md#iss-76-openrouter-added-from-the-ui-did-not-work-found-and-fixed-15122026) | OpenRouter aggiunto dalla UI non funzionava: indirizzo con il suffisso dell'endpoint, salute sempre "ok", capacità non lette, router che non decideva | — | provider cloud | ✅ Risolto e verificato dal vivo (2026-12-15); resta che alcuni modelli gratuiti ragionano senza limiti e hanno limiti di richieste a monte |
| [ISS-77](11-USAGE-2026-12-15.md#iss-77-deleting-a-conversation-left-its-intermediate-data-found-and-fixed-15122026) | Eliminare una conversazione lasciava i dati intermedi (`writes` di LangGraph e checkpoint dei task) | — | backend/memoria | ✅ Risolto (2026-12-15); le righe già rimaste non si toccano: cancellarle aspetta l'utente |
| [ISS-78](#iss-78) | Uno step di automazione eseguiva qualunque file `.py`, anche un artefatto scritto dal modello, dentro il backend; un artefatto poteva indicare qualunque file | S2 | automazioni, sicurezza | ✅ Risolto (2026-12-24) |
| [ISS-79](#iss-79) | Un errore del server a metà dello stream passava per una risposta intera | S1 | backend/providers | ✅ Risolto |

I documenti [10](10-USAGE-2026-12-14.md) e [11](11-USAGE-2026-12-15.md) non assegnano una severità a ISS-62…77: la colonna resta vuota (—) finché non la decide il maintainer.

---

## ISS-01
**Retention automazioni rotta (`older_than_days`)** — S1

- **Evidenza**: log di `agent-backend` su CT 125:
  `ERROR:automations.scheduler:Errore durante l'esecuzione di auto-retention cleanup: bulk_delete_runs() got an unexpected keyword argument 'older_than_days'`
- **Causa**: `automations/db.py:622` (oggi [db/runs.py](../../backend/app/automations/db/runs.py)) definisce `bulk_delete_runs(status, before_date, automation_id, failed_only, preserve_protected, run_ids, db_path)`, ma tre chiamanti passano `older_than_days`:
  - [automations/scheduler.py:189](../../backend/app/automations/scheduler.py) e `:195` (job di retention)
  - [automations/router.py:262](../../backend/app/automations/router.py) (`DELETE /v1/automations/runs`)
  - [automations/router.py:275](../../backend/app/automations/router.py) (`POST /v1/automations/runs/delete-batch`)
- **Impatto**: le run storiche non vengono mai eliminate e `automations.db` cresce senza limite. Gli endpoint di cancellazione massiva rispondono con 500 (dedotto dal codice). Il tracker M9 segna la retention come completata, ma non funziona.
- **Perché i test non l'hanno visto**: nessun test esegue `_run_retention_cleanup` né le due route di cancellazione con i parametri reali.

## ISS-02
**`logger` non definito in `api.py`** — S1

- **Evidenza**: `ruff F821` su [api.py:1012](../../backend/app/api/) e [api.py:1048](../../backend/app/api/). Il modulo importa `logging` ma non definisce mai `logger`.
- **Impatto**: quando si entra nei rami di errore, l'endpoint fallisce con `NameError` (500) invece di scrivere un warning nel log e proseguire.

## ISS-03
**`GET /v1/threads` → 500 su DB checkpoint vuoto** — S1

- **Evidenza**: `test_stream_api.py` (2 test) riceve `500 != 200`. Riprodotto: in un DB di test pulito `sqlite_master` è vuoto e la query in [api.py:743](../../backend/app/api/) fa `SELECT ... FROM checkpoints`.
- **Causa**: la tabella `checkpoints` viene creata da `SqliteSaver` in modo lazy, solo alla prima esecuzione del grafo. `thread_store.init_db()` crea le sue tabelle, non quelle di LangGraph.
- **Impatto**: dopo un reset del database (operazione prevista in dev da AGENTS.md), la lista dei thread va in errore finché non parte la prima chat. La UI resta senza sidebar.
- **Consolidamento (B6, 2026-10-27)**: tutti gli schemi (checkpoint LangGraph, thread, audit, permessi, memoria vettoriale, automazioni, calendario) li crea [startup.py](../../backend/app/startup.py) `init_databases()`, chiamata dal lifespan, dalla CLI e dal `conftest` dei test. Nessun modulo crea tabelle o connessioni all'import; un errore di inizializzazione blocca l'avvio invece di essere solo loggato. Checkpointer, grafo compilato e registry dei tool sono creati alla prima richiesta (`get_checkpointer`, `get_app_graph`, `get_registry_manager`). Rimosse le migrazioni di colonne di `thread_messages` e `audit_log`, già applicate al DB di produzione, e le chiamate a `thread_store.init_db()` ripetute a ogni salvataggio.

## ISS-04
**Suite di test che non termina** — S2

- **Evidenza**: `pytest` completo bloccato oltre 10 minuti. Eseguiti file per file con timeout di 90 s, 7 file non terminano:
  `test_conversation_length`, `test_dynamic_tool_selection`, `test_phase4`, `test_rollback`, `test_memory_api`, `test_router_and_prefetch`, `test_automations_api::test_resolve_approval_create_automation_from_template`.
- **Causa**: test di integrazione che chiamano servizi reali (LLM via `build_graph()`, MetaMCP, Letta) senza mock né timeout; alcuni sono script "dimostrativi" che scrivono `memory/test_*.jsonl`. Manca una separazione unit/live e `pytest-timeout` non è installato.
- **Impatto**: impossibile usare i test come gate, sia in locale sia nel container (`docker exec agent-backend pytest` previsto dal workflow).

## ISS-05
**Test falliti** — S2

| Test | Errore | Ipotesi |
| :--- | :--- | :--- |
| `test_guardrails::TestApprovalWorkflow::test_pending_list_and_filter` | `6 != 2` | Approvazioni persistenti (M0) condivise tra test: stato non isolato |
| `test_tool_safety::TestMetaMCPPrefixAndRouter::test_router_infrastructure_and_confirmation_queries` | `'chat' != 'act'` | Il router "unificato LLM" (`d72ab1b`) ha cambiato la classificazione; test o regole da riallineare |
| `test_modes_and_registries::test_code_exec_sandbox` | `False is not true` | Sandbox di esecuzione codice non disponibile in locale (Firecracker o timeout di 60 s) |
| `test_stream_api` (2 test) | `500 != 200` | Vedi [ISS-03](#iss-03) |
| `test_agent_verification` | nessun test raccolto | Script, non test pytest |

## ISS-06
**CI non versionata e troppo permissiva** — S2 · ✅ Risolto in A4

- `.github/workflows/backend-ci.yml` esiste in locale ma non è tracciato da git: la CI non è mai girata.
- Anche committato, il workflow esegue solo 3 file di test, ignora ruff (`|| true`) e non copre il frontend (build e oxlint).
- **Fix**: sostituito da [ci.yml](../../.github/workflows/ci.yml), versionato e bloccante. Job **backend**: costruisce lo stage `test` del Dockerfile (lo stesso di `make test-container`, con cache GHA) ed esegue `ruff check` e l'intera suite `pytest`. Job **frontend**: Node 22 come il Dockerfile, `npm ci`, `npm run lint` (ora `oxlint --deny-warnings`), `npm run build`.

## ISS-07
**Ambiente locale rotto dopo lo spostamento in `projects/`** — S2

- `backend/.venv` è stato creato nel vecchio percorso `homelab/homelab-agent/`: gli entry-point (`.venv/bin/pytest`, ecc.) hanno uno shebang che punta a un interprete inesistente. Funziona solo `.venv/bin/python -m ...`.
- Python locale 3.14 contro 3.12 in Docker e CI: possibili divergenze (già visibile un `DeprecationWarning` di slowapi).
- `__pycache__` obsoleti riportano il percorso vecchio nei traceback.

## ISS-08
**208 errori ruff** — S3 · ✅ Risolto in A4

79 `F401` (import inutilizzati), 24 `I001`, 21 `B904`, 19 `E402`, 19 `E702`, 13 `W293`, 10 `F841`, 9 `B008`, 3 `F811`, 2 `F821` (→ [ISS-02](#iss-02)), più altri minori. 120 si correggono con `--fix`.

- **Fix**: `ruff check` → 0 errori (`target-version` portato a `py312`). Fix automatici più correzioni manuali: `raise ... from e` nei 21 `except`, import spostati in testa (`api.py`, `graph.py`, `letta_client.py`, `search_content.py`), `BackgroundTasks()` tolto dai default degli endpoint (FastAPI lo inietta), `B008` ammesso solo per i marcatori FastAPI (`Body`, `Depends`, `File`, `Query`, `Security`) via `extend-immutable-calls`. Rimossi anche i `datetime.utcnow()` deprecati in `graph.py`: la suite non emette più warning.

## ISS-09
**Moduli monolitici, backend non strutturato a pacchetti** — S3

- **Avanzamento (G3, 2026-11-14)**: `normalize_proposal` divisa (da 327 righe a 19, passi con nome in [proposal_normalization.py](../../backend/app/automations/proposal_normalization.py)); restano 17 funzioni sopra le 100 righe, di cui 4 sono schemi statici.
- **Stato (2026-11-02)**: la struttura a pacchetti è fatta (fase B). Resta il criterio di uscita "nessuna funzione sopra ~100 righe": 18 funzioni lo superano. Alcune sono schemi statici (`get_tools` dei registry, `init_automations_db`); quelle con logica sono `normalize_proposal` (327 righe), `route_turn` (196), `run_script` (182), `execute_search` (171), `run_agent_flow_stream` (150). Si dividono quando si toccano quei file.
- File oltre le 1000 righe: [graph.py](../../backend/app/agent/graph.py) (1730), `automations/db.py` (1315), [api.py](../../backend/app/api/) (1202).
- Tutti i moduli e i 34 test stanno nella radice di `backend/`, insieme ai database SQLite.
- La ristrutturazione a pacchetti (Fase 1.5 della vecchia roadmap) era stata rinviata per non rompere CT 112, ora dismesso: il vincolo non esiste più.
- **Avanzamento (B7, 2026-10-27)**: i dati persistenti stanno tutti in `DATA_DIR` (default `<repo>/data`, `/data` nei compose); database, memoria, artefatti, upload e knowledge base sono proprietà di `settings` derivate da lì e non più configurabili singolarmente, così un `CHECKPOINT_DB_PATH` rimasto in un `.env` non può più far scrivere i test sui dati reali. Rimossi il controllo "`/data` esiste ed è scrivibile" e i fallback nella radice di `backend/`. `create_artifact` scriveva sul percorso suggerito dal modello: ora tiene solo il nome del file dentro `artifacts/`. I test che sovrascrivevano i percorsi ripristinano `data_dir` a fine test; `test_guardrails` usa un DB delle automazioni isolato (passava solo grazie a un percorso rimasto puntato su una directory cancellata).
- **Avanzamento (B11, 2026-10-27)**: [runner.py](../../backend/app/automations/runner.py) da 991 a 330 righe. Ogni tipo di step ha il suo gestore in [automations/steps/](../../backend/app/automations/steps/) (approval, codice, calendario, tool, agentico), scelto da `select_handler` con un `StepContext` comune; template e contenuto degli step in `templating.py`, raccolta dei secrets in `run_secrets.py`. `execute_run` delega l'esecuzione e la registrazione di ogni step a `_run_step`. Rimossi l'alias `create_run`, il parametro doppione `is_dry_run` di `start_run` e un ramo irraggiungibile (`calendar_*` nel gestore dei tool). Bug corretto: il tool `automations_trigger_run` importava un `get_runner` inesistente e chiamava `execute_run` con parametri sbagliati, quindi l'avvio di un'automazione dalla chat falliva sempre.
- **Avanzamento (B12, 2026-10-27)**: `run_agent_loop` (una funzione da 536 righe) è ora un ingresso sottile su [AgentLoop](../../backend/app/agent/agent_loop.py), che tiene lo stato del turno (osservazioni, cache, anti-loop, ragionamenti) con un metodo per fase: selezione del tool, risposta finale, chiamate parallele, validazione, ripetizioni, esecuzione, approvazione, sintesi; il metodo più lungo è `run` (42 righe). I prompt sono in `agent_prompts.py`, testo invariato. Rimossi i due `except TypeError` che ritentavano la chiamata LLM senza `reasoning_phase` o `images` (nascondevano anche i `TypeError` veri): il contratto delle funzioni LLM è documentato nel modulo. Rimosso un ramo anti-loop irraggiungibile ("avviso al primo doppione": il contatore includeva già la prima chiamata, quindi una ripetizione chiudeva sempre il loop). Nuovi test in `test_agent_loop.py`.
- **Avanzamento (B13, 2026-10-27)**: `automations/router.py` (799 righe) diviso in [automations/routes/](../../backend/app/automations/routes/), un modulo per dominio (il più grande, `definitions.py`, 270 righe); `security/guardrails.py` (770) diviso in [policy.py](../../backend/app/security/policy.py) (classificazione, analisi shell, decisione) e [approvals.py](../../backend/app/security/approvals.py) (richieste, scope, approvazioni a runtime). Con B13 la Fase B è completa, ma il criterio di uscita "nessuna funzione sopra ~100 righe" non è ancora rispettato: restano 19 funzioni, le più lunghe `automations/models.py::normalize_proposal` (327), `agent/nodes/plan.py::plan_graph_node` (220), `agent/mode_router.py::route_turn` (196), `automations/code_runner.py::run_script` (182), `registry/web_search_service.py::execute_search` (171), `api/routes/approvals.py::resolve_approval_endpoint` (150), `api/agent_runner.py::run_agent_flow_stream` (149); i `get_tools` di calendario e automazioni (266 e 243) sono quasi solo schemi JSON statici.
- **Avanzamento (B1, 2026-10-27)**: codice nel pacchetto `app/` con sottopacchetti per dominio e import assoluti; `api.py` diviso in `app/api/routes/` (8 router, il più grande ~240 righe) più `agent_runner.py` e `deps.py`. Restano `graph.py` (B2), `automations/db.py` (B3) e i database nella radice del codice (B7).
- **Avanzamento (B2, 2026-10-27)**: `graph.py` (1730 righe) diviso in `app/agent/nodes/` (un modulo per nodo, il più grande ~235 righe), `execution_log.py` (Saga/WAL, ~340), `llm_calls.py`, `state.py` e `memory/transcript.py`; `graph.py` resta con la sola costruzione del grafo (~75 righe). Restano `automations/db.py` (B3) e i database nella radice del codice (B7).
- **Avanzamento (B3, 2026-10-27)**: `automations/db.py` (1316 righe) diviso nel pacchetto `app/automations/db/` (il modulo più grande, `runs.py`, ~420 righe); i chiamanti importano i moduli per aggregato. Sopra le ~600 righe restano `automations/runner.py` (995), `automations/router.py` (808), `agent_loop.py` (605) e `automations/models.py` (602).

## ISS-10
**Fallback MCP legacy e shim di retrocompatibilità** — S3 · ✅ Risolto in B4 e B5

- [registry/metamcp.py:25](../../backend/app/registry/metamcp.py): l'SDK MCP ufficiale è primario, ma resta il fallback al client custom [mcp_client.py](../../backend/app/mcp/client.py) (316 righe).
- [config.py](../../backend/app/core/config.py) mantiene costanti "per retrocompatibilità" oltre a Pydantic Settings.
- Contrario al principio "No Legacy Code" di [AGENTS.md](../../AGENTS.md).
- **Avanzamento (B4, 2026-10-27)**: client legacy e wrapper SSE sostituiti da un unico [client.py](../../backend/app/mcp/client.py) sull'SDK `mcp` 2.x in Streamable HTTP, condiviso da registry, catalogo ed esecuzione dei piani. La sessione vive in un solo task asyncio (prima veniva aperta e chiusa in task diversi). `call_tool` ritenta solo su sessione già aperta e mai dopo un timeout: prima un timeout dell'SDK faceva rieseguire il tool al client legacy. Un risultato `isError` diventa `{"error": ...}`, quindi audit e piani vedono i tool falliti. Rimossi il fallback OpenAPI del catalogo e `METAMCP_URL_HTTP`. Restano le costanti di retrocompatibilità di `config.py` (B5).
- **Fix (B5, 2026-10-27)**: [config.py](../../backend/app/core/config.py) espone solo l'istanza `settings` (più `BACKEND_DIR`); i moduli leggono `settings.<campo>` al momento dell'uso e i test sovrascrivono gli attributi di `settings`. `memory_dir` vuota viene risolta da un validator accanto al DB dei checkpoint. `SEARXNG_URL`, `SEARXNG_ENGINES`, `SEARCH_PRIMARY_LANG` e `SEARCH_FALLBACK_LANG` non sono più letti con `os.environ` ma passano dalle settings. Rimossi i riferimenti a chiavi mai definite (`OLLAMA_MODEL`, `LLAMA_CPP_API_KEY`).

## ISS-11
**Bundle frontend unico da 947 kB** — S3

Nessun code-splitting: automazioni, calendario e highlight.js finiscono tutti nel chunk iniziale. Componenti da oltre 1000 righe: `AutomationsView`, `api.ts`, `CalendarView`, `Chat`.

- **C1 (2026-10-27)**: viste secondarie con `React.lazy` dietro `LazyBoundary` (Suspense + ErrorBoundary, così un chunk che non arriva non fa cadere l'app); highlight.js caricato da `MarkdownRenderer` solo quando il contenuto ha un blocco di codice; React in un chunk vendor separato. Chunk iniziale da 947 a 291 kB, JS iniziale da 262 a 160 kB gzip. In nginx: `index.html` sempre rivalidato, asset con hash `immutable`, chunk mancante = 404 invece della pagina SPA, gzip attivo.
- **C2 (2026-10-27)**: `api.ts` diviso in `src/api/` (un modulo per gruppo di route) su un client `fetch` con `ApiError`; axios rimosso, JS iniziale da 541 a 490 kB (144 kB gzip).
- **C3 (2026-10-27)**: `Chat.tsx` (1205), `AutomationsView.tsx` (1385) e `CalendarView.tsx` (1285) divisi in sotto-componenti con hook dedicati; `useChat` da 830 a 436 righe (stream con oggetto `StreamHandlers`, diagnostica in un unico stato, un solo updater dei messaggi). Bug trovati e corretti: la rigenerazione dopo la modifica di un prompt inviava il prompt vecchio; vista settimana e "oggi" del mese usavano date UTC (giorno sbagliato tra mezzanotte e le 2); il selettore del mese si riapriva cliccando sul titolo.
- **Chiusura (2026-10-28)**: divisi anche i 6 componenti rimasti sopra le 500 righe, valutati uno per uno. Bug trovati e corretti:
  - **Modifica automazione**: il salvataggio sostituiva tutti i trigger con un solo cron (webhook e manuali cancellati, il primo trigger trasformato in un cron alle 12:00). Scheda trigger rimossa: i trigger si modificano solo dal loro modale.
  - **Modifica automazione**: il JSON dei parametri di uno step non si poteva digitare (ogni tasto che lo rendeva non valido veniva scartato); tipi di step e tool sconosciuti comparivano come la prima opzione; id dei nuovi step potevano collidere.
  - **Trigger**: un cron `1-5` veniva salvato come solo lunedì; il fuso era sempre forzato a `Europe/Rome`; i trigger manuali e di altri tipi venivano eliminati.
  - **Impostazioni**: la modalità di sicurezza non arrivava alla toolbar della chat fino al reload (ora `useSecurityMode`, condiviso).
  - **Artefatti e trigger**: la copia negli appunti usava `navigator.clipboard`, assente su HTTP in LAN; gli artefatti mostravano due toast per ogni azione.

## ISS-12
**Warning oxlint** — S4 · ✅ Risolto in A4

- `react-hooks/exhaustive-deps`: `CalendarView.tsx:95` e `:218`, `ArtifactsView.tsx:93` e `:128`. Rischio di stale closure.
- `no-unused-vars` sul parametro dei `catch`: `AutomationProposalCard.tsx:141`, `ArtifactsView.tsx:153`, `:172`, `:191`. Errori inghiottiti senza feedback.
- Con oxlint 1.76 i warning erano 16 (in più: `only-export-components`, escape inutili, `Boolean()` ridondante).
- **Fix**: 0 warning con `--deny-warnings`. `showFeedback` di `AutomationsView` e `ArtifactsView` stabilizzato con `useCallback`, così i loader dei figli possono dipenderne senza loop; `ArtifactsView` sceglie il primo artefatto con un setter funzionale invece di leggere `selectedId`; `useTheme` spostato in `theme/useTheme.ts` con il context in `theme/context.ts`.

## ISS-13
**`dev` non mergiato in `main`** — S3 · ✅ Risolto in A5

100 commit avanti. `main` non rappresenta nessuno stato funzionante noto.

- **Fix**: `main` portato in fast-forward su `dev` e taggato `v0.9.0`, primo baseline stabile (CI verde, verificato su CT 125). Da qui `main` = ultimo stato verificato; lo sviluppo resta su `dev`.

## ISS-14
**Documentazione disallineata** — S4 · ✅ Risolto in A5

- [ROADMAP.md](../../ROADMAP.md) è ferma ad agosto.
- Il tracker automazioni dichiara M9 completata nonostante [ISS-01](#iss-01).
- 3 file in `docs/` hanno modifiche non committate (percorsi aggiornati).
- **Fix**: [ROADMAP.md](../../ROADMAP.md) marcata come storica (la roadmap attiva è [04-ROADMAP.md](04-ROADMAP.md)); nota sul bug di retention nel tracker automazioni; percorsi in `docs/` già committati. Workflow di test in README e piano corretti: `pytest` solo nel servizio `backend-test`. [backend/README.md](../../backend/README.md) senza la sezione systemd legacy e con installazione via `make venv`.

## ISS-15
**`pytest` assente nel container di produzione** — S2

- **Evidenza** (2026-10-26, CT 125): `docker exec agent-backend python -m pytest` → `No module named pytest`.
- **Causa**: [requirements.txt](../../backend/requirements.txt) non include le dipendenze di test e il Dockerfile non ha uno stage di test.
- **Impatto**: il passo 5 del workflow in [AGENTS.md](../../AGENTS.md) ("In-Container Test Execution") non è eseguibile.
- **Fix previsto**: in A2/A3, `requirements-dev.txt` installato in uno stage o target Docker `test` (per esempio `docker compose run --rm backend-test`), senza appesantire l'immagine di produzione.

## ISS-16
**Attesa di 180 s sul caricamento del modello anche se il load fallisce** — S1 · ✅ Risolto in `b20e63b`

- **Causa**: `OpenAICompatProvider.ensure_model_loaded` ([providers.py](../../backend/app/llm/providers.py)), introdotto in `675d12a`, dopo una richiesta `/models/load` fallita (server irraggiungibile, endpoint non supportato, modello sconosciuto) continuava a interrogare `/models` ogni secondo fino a 180 s.
- **Impatto**: con l'LLM non raggiungibile, ogni chiamata (router, chat, titoli) restava appesa fino a 3 minuti invece di fallire. È anche la causa principale dei test bloccati di [ISS-04](#iss-04).
- **Fix**: se il load non parte (`status != "ok"`), il metodo ritorna subito `False`. Coperto da due test in `test_model_features.py`.

## ISS-17
**I test non isolavano i dati persistenti** — S1 · ✅ Risolto in `b20e63b`

- **Causa**: `conftest.py` isolava solo `CHECKPOINT_DB_PATH`. Automazioni, calendario, artefatti e memoria usavano `/data/...` quando la directory era scrivibile, o i file nella radice di `backend/` in locale.
- **Impatto**: eseguire `pytest` dentro `agent-backend`, come prescriveva il workflow, avrebbe scritto nei database di produzione. In locale i test sporcavano `backend/*.db` e `backend/memory/`.
- **Fix**: `conftest.py` reindirizza tutti i path in una directory temporanea e disattiva lo scheduler. `MEMORY_DIR` è diventato configurabile (`config.MEMORY_DIR`). I test girano nel servizio `backend-test`, senza il volume di produzione e con `/data` su tmpfs.

## ISS-18
**Fallback della sandbox: codice LLM eseguito dentro `agent-backend`** — S2 · ✅ Risolto (opzione b: fallback solo previa approvazione)

- **Evidenza**: [registry/firecracker_sandbox.py](../../backend/app/registry/firecracker_sandbox.py) `_execute_fallback`. Se l'API Firecracker non risponde, fallisce o va in timeout, il codice Python del tool `python_interpreter` viene eseguito con `subprocess` nel container del backend (`sandboxed: False`).
- **Impatto**: codice generato dall'LLM con accesso a `/data` (database, memoria), a `.env` (chiavi API) e alla rete del backend. Oggi su CT 125 Firecracker risponde, quindi il fallback scatta solo se la sandbox va giù.
- **Opzioni valutate**: (a) nessun fallback; (b) fallback solo previa approvazione utente; (c) container usa-e-getta. **Scelta (b)**, il 2026-10-26.
- **Implementazione**:
  - `FirecrackerSandbox.execute_code` non ripiega più da sola: ritorna `sandbox_unavailable`. L'esecuzione locale è un metodo separato, `execute_local`.
  - `CodeExecRegistry` solleva `guardrails.ApprovalRequired(LOCAL_CODE_FALLBACK)`; il registry manager la converte in una richiesta di approvazione standard (card inline) con il codice come anteprima e `command_prefix = "local-fallback"`.
  - L'esecuzione locale è autorizzata solo da: approvazione di quella richiesta (contextvar non impostabile dall'LLM), permesso "per questa chat" o "sempre" su `python_interpreter` + `local-fallback`, oppure modalità `dangerous`, che per definizione esegue senza conferme.
  - Un'approvazione data per l'esecuzione nella sandbox non sblocca mai quella locale: se nel frattempo la sandbox è giù, compare una seconda card specifica.
  - Anche il timeout della microVM (codice lento o in loop) passa ora dall'approvazione, invece di rieseguire il codice in locale.
  - Coperto da `tests/test_code_sandbox_approval.py` (9 test, incluso il flusso API in due passi).

## ISS-19
**PLAN ignorava la modalità di sicurezza scelta dall'utente** — S1 · ✅ Risolto in `0021414`

- `execute_plan_node` ([graph.py](../../backend/app/agent/graph.py)) chiamava `enforce_guardrails` senza `security_mode`, quindi i piani giravano sempre in `normal`: `safest` applicava meno controlli di quelli richiesti e `dangerous` veniva ignorato.
- Coperto da `tests/test_rollback.py` (piano in `dangerous` fino al rollback; piano in `normal` fermo all'approvazione).

## ISS-20
**Fallback del router: "ct"/"vm" cercati come sottostringhe** — S3 · ✅ Risolto in `0021414`

- Con l'LLM non disponibile, il fallback di [router.py](../../backend/app/agent/mode_router.py) classificava come ACT qualsiasi testo contenente "ct" o "vm" ("project", "select", "direct"...). Ora usa parole intere. Aggiunta anche "plan the" alle parole chiave di pianificazione esplicita.

## ISS-21
**Risoluzione template non deterministica** — S1 · ✅ Risolto in `0021414`

- [registry/automations_tool.py](../../backend/app/registry/automations_tool.py) risolveva id e alias con un confronto approssimativo ("contiene `email`") in ordine di filesystem. Con due template "email", `get_automation_details` e `create_automation_from_template` potevano restituire o **creare il template sbagliato**, anche se l'id richiesto era esatto. Su CT 125 (ordine ext4) succedeva.
- Ora c'è un unico resolver a priorità (id esatto, poi id normalizzato o nome file, poi alias solo se univoco), coperto da `tests/test_automation_templates.py`.

## ISS-22
**Modello di embedding scaricato a runtime da HuggingFace** — S2 · ✅ Risolto in `16eae3a`

- fastembed scaricava ~240 MB al primo uso dopo ogni ricreazione del container: la memoria semantica dipendeva dalla raggiungibilità di HuggingFace. Ora il modello è incluso nell'immagine (`FASTEMBED_CACHE_PATH=/opt/fastembed`); un test verifica che Dockerfile e `vector_store.EMBEDDING_MODEL` coincidano.

## ISS-23
**Il router chiama l'LLM con `requests` diretto, scavalcando i provider** — S3 · ✅ Risolto in B8

- `route_turn` ([router.py](../../backend/app/agent/mode_router.py)) costruisce il payload e chiama `config.LLAMA_CPP_URL` con `requests.post`, ignorando il provider attivo (Ollama, provider di default scelto in UI) e le sue opzioni. Usa il provider solo per `ensure_model_loaded`.
- Da allineare in Fase B: il router deve passare da `providers.get_provider().chat(...)`.
- **Fix (B8, 2026-10-27)**: `route_turn` chiama `get_provider().chat(..., reasoning_budget=0, json_mode=True)`. `json_mode` è nuovo nell'interfaccia dei provider (`response_format` per llama.cpp, `format: json` per Ollama). Il router segue il provider e il modello attivi; il caricamento del modello lo gestisce il provider. Una risposta vuota (LLM offline o timeout) porta al fallback deterministico. Prima una risposta vuota sarebbe diventata "chat" senza passare dal fallback. Rimossi anche `classify_mode` (wrapper di retrocompatibilità) e il doppione di `is_purely_visual_request` in `web_prefetch`.
- **Emerso nella verifica su CT 125**: con `LFM2.5-24B-A2B-HugeCtx`, `enable_thinking: false` non basta: il modello ragiona comunque e consuma tutto `max_tokens`, quindi il contenuto resta vuoto. Il vecchio router trasformava questa risposta vuota in "chat" senza segnalarlo. Ora il provider manda anche `reasoning_budget_tokens: 0` quando `reasoning_budget=0`. La correzione vale per tutte le chiamate senza ragionamento: router, summary, fatti salienti, sintesi post-approvazione, query visiva.

## ISS-24
**Letta non in esecuzione su CT 102** — S2 · ✅ Risolto il 2026-10-29 (Letta rimosso dal backend)

- `/v1/status` risponde `degraded`: `http://192.168.1.177:8083` non risponde. CT 102 (`memory-services`) è acceso, ma nessun processo ascolta su 8083 e non gira nessun container Docker.
- Impatto: [letta_client.py](../../backend/app/memory/letta_client.py) fallisce in modo silenzioso. La cronologia ripiega sulla trascrizione JSONL ([transcript.py](../../backend/app/memory/transcript.py)), ma la memoria archivistica Letta (fatti salienti, summary incrementali) non viene salvata e `commit_memory` non scrive nulla. Il recall semantico cross-thread usa sqlite-vec e non ne risente.
- **Causa**: i container di Letta erano fermi dal 2026-08-04 (uscita 255, nessuna politica di riavvio); nessuno se n'era accorto perché l'agente ripiegava sui file locali.
- **Decisione (2026-10-29)**: Letta era usato solo come archivio passivo, con i messaggi salvati quattro volte e una cronologia ferma ad agosto. Rimosso dal backend; la memoria è tutta in `checkpoints.db` ([ricerca](../memory/MEMORY_RESEARCH.md)). CT 102 e i suoi dati restano intatti, spenti.
- **Fix (E1)**: cronologia solo da `thread_store`; riassunto incrementale in `thread_summaries` (prima un file mai aggiornato dopo la prima generazione); eliminati `letta_client.py`, `transcript.py` (JSONL), il nodo `commit_memory`, la configurazione `LETTA_*` e il controllo di salute.

## ISS-25
**Recupero dei thread dai checkpoint a ogni apertura; `verify_api_key` triplicata** — S3 · ✅ Risolto in B10

- **Evidenza**: `GET /v1/threads/{id}` chiama `thread_store.repair_missing_web_prefetch` se una qualunque risposta non ha `web_prefetch`, cosa normale per i turni chat e act. In produzione succede per 4 thread su 10: ogni apertura rilegge l'intera storia dei checkpoint LangGraph e scrive sul DB durante una GET (40–50 ms con 51 checkpoint, cresce con la lunghezza del thread). `backfill_from_state_history` (211 righe) ricostruisce i messaggi dei thread nati prima di `thread_store`: in produzione nessun thread ne ha bisogno.
- **Causa**: funzioni di recupero introdotte per migrare i dati (agosto e settembre 2026), rimaste nel percorso di lettura.
- `verify_api_key` è definita in `api/deps.py`, `automations/router.py` e `calendar/router.py`, con un confronto `!=` invece di uno a tempo costante.
- **Effetto collaterale trovato**: anche i turni in incognito scrivono checkpoint LangGraph. La lista dei thread univa checkpoint e messaggi, quindi un thread incognito compariva nella sidebar e `backfill_from_state_history` ne salvava i turni nello store, annullando l'incognito. L'ordinamento confrontava inoltre i `rowid` di due tabelle diverse.
- **Fix (B10, 2026-10-27)**: rimosse le due funzioni di recupero (`thread_store` da 707 a 430 righe). La lista dei thread parte da `thread_messages`, la fonte di verità, con il conteggio dei checkpoint in `LEFT JOIN`; l'apertura di un thread legge solo lo store. `verify_api_key` esiste solo in [deps.py](../../backend/app/api/deps.py) con `secrets.compare_digest`, usata anche dai router di calendario e automazioni. Unificato `parse_natural_duration` in `calendar/db.py`; rimosso l'alias `SAFE_TOOLS`. Test: `test_threads_api.py`, `test_auth.py`.
- **Chiuso il 24/12/2026** ciò che restava: i turni in incognito scrivevano ancora i checkpoint di LangGraph, e lo stop di un turno in incognito salvava la sua nota, quindi la conversazione compariva nella lista. Ora girano su un grafo senza checkpointer e non scrivono niente. Trovato insieme: una conversazione eliminata mentre l'agente rispondeva ricompariva con la risposta; ora il turno si ferma e non scrive più ([agent_runner.py](../../backend/app/api/agent_runner.py), `forget_thread`). Test: `test_turn_queue.py`.

## ISS-26
**Agent loop lento sui modelli locali: prompt non riusabile dalla cache di llama.cpp e osservazioni senza limite** — S2

- **Parte infra risolta (2026-10-31)**: la lentezza residua di LFM2.5 veniva dalle cache `turbo` con head dim 64, che mandavano la flash attention sulla CPU. I preset LFM2.5 ora usano `q8_0` (circa 105 token/s in generazione, 1100 sul prompt). Dettagli nelle docs dell'homelab: `docs/services/llama-cpp/README.md`.
- **Evidenza (prova live B12, 2026-10-27, LFM2.5-24B-A2B-HugeCtx)**: "elenca i container LXC" in act. Passo 1: prompt di 7.928 token, 77 s di prompt eval (~100 token/s). `list_containers` restituisce il JSON completo di ~50 container; il passo 2 ha un prompt di ~17.000 token, elaborato a velocità decrescente (da ~400 a 57 token/s) finché il provider va in timeout, ritenta da capo e llama.cpp continua a elaborare la richiesta abbandonata. Il turno non si chiude in 10 minuti.
- **Cause lato backend**:
  - [agent_prompts.py](../../backend/app/agent/agent_prompts.py) apre ogni system prompt con data e ora al secondo: il prefisso cambia a ogni chiamata e la prompt cache di llama.cpp non viene mai riusata, quindi ogni passo rielabora da zero catalogo, regole e storico.
  - Le osservazioni (storico dei tool) stanno a metà del system prompt di selezione, prima delle regole: anche con un prefisso stabile, tutto ciò che segue va rielaborato.
  - I risultati dei tool entrano interi nel prompt di selezione; `TRUNCATION_LIMIT` (40.000 caratteri) vale solo per la sintesi finale.
  - Il retry del provider dopo un timeout di lettura riparte dall'inizio mentre il server sta ancora elaborando la richiesta precedente.
- **Causa lato infra (CT 100)**: preset `LFM2.5-24B-A2B-HugeCtx` con KV cache `turbo2` e quantizzazione IQ3_XXS su V100: l'elaborazione dei prompt rallenta molto al crescere del contesto. Da confrontare con il profilo `Balanced` (Q3_K_XL) o con una KV cache `q8_0`.
- **Proposta**: parte statica del prompt (identità, catalogo, regole) in testa e senza orario al secondo; parte variabile (memoria, prefetch, osservazioni, data) in coda; limite per osservazione nel prompt di selezione (risultato completo nella traccia); nessun retry automatico dopo un timeout di lettura.
- **Risolto lato backend (2026-10-27, `03e89ef`…`9c2c260`)**:
  - System prompt statici per modalità; data (al minuto, fissata per il turno), memoria, prefetch e storico dei tool nel messaggio utente, storico in coda: ogni passo di selezione estende il prompt del precedente.
  - Ogni risultato di tool entra nello storico di selezione accorciato a `AGENT_OBSERVATION_LIMIT` (4.000 caratteri); la sintesi riceve i risultati interi e una `final_answer` scritta su dati accorciati viene scartata. I risultati MCP che sono testo JSON vengono decodificati prima di entrare nel prompt (`list_containers`: da 22.453 caratteri con escape a 15.752).
  - `OpenAICompatProvider` è sempre in streaming con `return_progress`: llama.cpp manda un chunk per batch, un prompt lungo non fa più scattare il timeout di lettura e una disconnessione libera lo slot. Si ritenta solo un errore di connessione; un timeout o un errore HTTP solleva `LLMUnavailableError` e il turno si chiude con un messaggio, senza nuove richieste.
  - Selezione strutturata vincolata dalla grammatica JSON-schema di llama.cpp (`response_format`, tutti i campi obbligatori, `arguments` anche `null`): il modello ragiona, emette un solo oggetto valido e si ferma. Prima LFM2.5 chiudeva il JSON e continuava fino a `max_tokens` (4.096 token, 224 s) oppure passava alla sua sintassi nativa di tool call.
  - La sintesi usa un prompt ridotto senza catalogo né specifica delle automazioni e con l'indicazione che non ci sono tool: con il prompt completo LFM2.5 rispondeva con una tool call.
- **Verifica live (stessa richiesta, LFM2.5)**: il turno si chiude in 290 s (prima non si chiudeva in 10 minuti). Passo 1 a freddo: 7.884 token di prompt in 77 s, selezione valida al primo tentativo. Passo 2: 7.372 token dalla cache e 2.418 nuovi in 51 s. Sintesi: 7.596 token in 72 s, 1.815 generati, tabella dei container in italiano (qualità del riepilogo limitata dal modello).
- **Ancora aperto (infra CT 100)**: l'elaborazione dei prompt resta lenta e degrada con il contesto (circa 400 token/s all'inizio, 100 a 8.000 token, 51 token/s per 557 token aggiunti a 8.000 di contesto). È il costo dominante del turno. LFM2.5 è ibrido (convoluzioni più attention): llama.cpp riprende un prompt solo dai checkpoint, quindi il riuso funziona quando un prompt estende il precedente ma non su un prefisso comune parziale. Da valutare con l'utente: KV cache `q8_0` al posto di `turbo2` o un profilo con quantizzazione meno spinta.

## ISS-27

- **`planning/new-service`**: il caso chiede un servizio web con IP, container, DNS e proxy, e si aspetta i quattro tool separati. Da E5 Qwen3.6-35B sceglie in modo stabile il tool composito `create_service`, preceduto dal dry run, che fa lo stesso provisioning in una chiamata. Non dipende dalla memoria. Per l'utente il tool dedicato è la scelta giusta: meno token e meno errori tra un passo e l'altro, se il tool è corretto. Il caso andrà riscritto per accettarlo; nella stessa revisione va controllato che il modello passi gli argomenti giusti (`create_service` di default esegue anche il bootstrap Agy, `skip_agy=false`).
- **`rollback/ip-only`**: il piano di compensazione chiama `release_ip` senza l'indirizzo da rilasciare.
- **Quando**: con la revisione di ProxmoxMcp (bug, refactoring, nuove feature), dopo la fase E.

## ISS-28

- **Evidenza**: nella suite `multistep` con Qwen3.6-35B (2026-10-30), circa un'esecuzione su quindici, con il pensiero tra i passi acceso o spento, termina senza alcuna chiamata. La risposta all'utente è testo come ` ```docker_ps``` ` o un JSON di chiamate a tool inesistenti (`zfs_list_snapshots`).
- **Causa**: il modello restituisce `tool_needed=false` e scrive in `final_answer` le chiamate che intendeva fare. `_final_answer` in [agent_loop.py](../../backend/app/agent/agent_loop.py) accetta come risposta finale qualunque `final_answer` più lungo di 10 caratteri.
- **Direzione**: riconoscere un `final_answer` che è codice o una lista di chiamate (blocco di codice senza prosa, nomi di tool) e trattarlo come selezione non valida, con un nuovo tentativo che lo spiega al modello.
- **Soluzione**: `is_pseudo_tool_call` in [agent_loop.py](../../backend/app/agent/agent_loop.py) riconosce un `final_answer` fatto solo di codice che è un JSON con chiavi da chiamata (anche troncato) o un nome in stile funzione. Una risposta in prosa con comandi, o un blocco di comandi shell, resta valida.
  - La prima volta nel turno il modello riceve una nota con l'errore e ha un altro passo.
  - La seconda volta il testo viene scartato e la risposta passa dalla sintesi o dalla risposta diretta.
  - Il caso resta nei log come warning.

## ISS-29
**Gli step agentici delle automazioni non usano mai i tool** — S1

- **Evidenza**: [agentic.py](../../backend/app/automations/steps/agentic.py) chiama l'agent loop con `call_llm_structured_fn=None`, e senza output strutturato il loop passa a `_plain_answer`: una sola risposta di testo. La documentazione dice "catalogo tool ristretto", e il template `daily_email_briefing` chiede di usare `email_create_draft`: quella chiamata non può avvenire.
- **Limiti collegati**: il loop non conosce `allowed_tools` e `allowed_registries` dell'automazione, né `budget.max_tool_calls`; una richiesta di approvazione dentro lo step non è gestita.
- **Soluzione**: lo step esegue l'agent loop con la selezione dei tool, dentro registry e allowlist dell'automazione e al massimo `budget.max_tool_calls` chiamate. `step.tools` restringe l'allowlist per lo step (`null` = tutti, `[]` = solo testo; nell'editor è la casella "Può usare i tool"). Senza allowlist vale il catalogo dei registry, tranne i tool che gestiscono le automazioni. Se il modello non risponde lo step fallisce, invece di passare un messaggio d'errore allo step dopo.

## ISS-30
**In chat il loop non riprende dopo un'approvazione** — S1

- **Evidenza**: `_approval_result` in [agent_loop.py](../../backend/app/agent/agent_loop.py) chiude il turno. [approvals.py](../../backend/app/api/routes/approvals.py) esegue il tool e scrive una sintesi di quel solo risultato: i passi successivi del compito e lo stato del loop (osservazioni, pensiero, anti-loop) si perdono. Un rifiuto termina il turno con un messaggio fisso, anche se il modello aveva già risultati da riferire.
- **Soluzione**: alla richiesta il loop salva il suo stato con l'id della richiesta ([turn_checkpoints.py](../../backend/app/agent/turn_checkpoints.py), tabella `turn_checkpoints`, così sopravvive a un riavvio). Alla decisione riparte dal passo dopo, con i passi rimasti: il tool approvato, o il rifiuto, è il risultato del passo in attesa. La route risponde subito con `resumed: true` e il seguito arriva nella sessione di streaming del thread, in un messaggio nuovo. Risolvere una richiesta mentre il thread ha un altro turno in corso dà 409; una richiesta scaduta cancella lo stato.

## ISS-31
**Nei piani un'approvazione è trattata come un errore e annulla i passi fatti** — S1

- **Evidenza**: in `execute_plan` ([execution_log.py](../../backend/app/agent/execution_log.py)) `approval_required` imposta `has_error=True`: il piano si ferma e parte il rollback dei passi già eseguiti, mentre la richiesta di approvazione resta pendente. Approvarla esegue un tool isolato, fuori dal piano e dopo il rollback.
- **Soluzione**: il piano si sospende sul passo, senza rollback, e riprende da lì con le variabili dei passi precedenti (`_PlanRun`). Un rifiuto conta come errore del passo: annulla i passi già eseguiti.

## ISS-32
**Nelle run l'approvazione non esegue il tool, o lascia la run ferma** — S1

- **Step con `requires_approval` e un tool**: `resume_run` in [runner.py](../../backend/app/automations/runner.py) segna lo step completato con `{"approval": "granted"}` e passa al successivo. Il tool non viene mai eseguito, e gli step dopo ricevono quell'output.
- **Tool che chiede conferma al guardrail**: la richiesta nasce con `run_id` uguale al thread o a `chat_session`, quindi la route la tratta come approvazione di chat: il tool viene eseguito, ma la run resta in `waiting_approval` per sempre. La scadenza è di 5 minuti anche per le run programmate di notte.
- **Route asincrona** (`sync=false`): risolve la richiesta e rilancia `execute_run`, che riesegue lo step in attesa e crea una nuova approvazione.
- **Soluzione**: la run riparte dallo step in attesa (`execute_run(run_id, resume=...)`). Un gate puro è finito; uno step con un tool lo esegue, con l'approvazione già data. Le richieste del guardrail vengono legate alla run con scadenza di 24 ore (`approvals.bind_to_run`), anche se risolte da `/v1/approvals`. Il rifiuto di uno step con un tool blocca la run; dentro uno step agentico arriva al modello, che può proseguire. La UI usa la route asincrona: uno step agentico può durare minuti.

## ISS-33
**`normalize_proposal`: comportamenti dubbi fissati dai test** — S3

La divisione di `normalize_proposal` (G3) non ha cambiato il comportamento: i test di [test_normalize_proposal.py](../../backend/tests/test_normalize_proposal.py) lo fissano com'era, e segnano con `# Da rivedere` i casi che sembrano errori. Ognuno si corregge cambiando il test insieme al codice.

- **Registry predefiniti senza `calendar`**: un payload senza `allowed_registries` riceve un elenco che non lo contiene, mentre il default di `ExecutionPolicy` sì.
- **`allowed_tools`**: l'ordine viene da un insieme e può cambiare tra processi; una stringa (`"curl"`) diventa l'elenco delle sue lettere.
- **Il payload del chiamante viene modificato**: il trigger cron dedotto viene aggiunto alla lista `triggers` ricevuta.
- **Eccezioni grezze al posto di un errore di validazione** (`TypeError`, `KeyError`): `steps: None`, `workflow {"steps": 5}`, `workflow {"steps": {"a": 1}}`, uno step con `timeout: None`.
- **Passo iniziale inesistente**: con un elemento non valido in testa alla lista, `initial_step_id` punta a `step_1` che non c'è. Un workflow vuoto passa la validazione.
- **Cron dedotto dal testo**: "alle 9:30" perde i minuti; "at 25:00" dà un'ora che non esiste; "format 3.14" e "sensore 12" vengono letti come orari; senza nome viene letto l'id.
- **`triggers` come stringa**: `"@daily"` e `"webhook"` diventano un trigger manuale; `"every 5 minutes"` diventa l'espressione cron così com'è, senza controllo di sintassi.
- **Cron esplicito non riconosciuto** se scritto con `cron_expr`, `expression` o `type: "CRON"`: se ne aggiunge un secondo dedotto.
- **Istanze dei modelli dentro le liste** (`Trigger`, `WorkflowStepDefinition`): scartate in silenzio.
- **Un prompt decide il tipo di step**: batte gli alias `python`, `code`, `gate`, `approval` e rende lo step agentico.
- **Espansione dei template per sottostringa**: uno step solo con azione `"repair"` diventa l'intero template `github_issue_repair`; `"email"` ne corrisponde a due e decide l'ordine dei file; la policy dell'utente viene sostituita; gli errori di lettura del template vengono ignorati.
- **Codice mai eseguito**, lasciato com'è: i nomi di ripiego "Nuova Automazione" e "Step N".

## ISS-34
**Lo `sync` di un turno in corso manda sempre vuoti tool, traccia e piano** — S3

- **Evidenza** (trovato il 15/11/2026 leggendo il flusso per il design dei canali): `StreamSession` dichiara `tool_used`, `execution_trace`, `plan_steps` e `plan_structure` e li mette nello snapshot `sync` ([stream_session.py](../../backend/app/agent/stream_session.py)), ma nessun codice li scrive. Chi si riaggancia a un turno in corso (un altro dispositivo, dopo una ricarica) vede il testo accumulato ma non i passi già fatti.
- **Da decidere**: scriverli dal loop e dal piano man mano, oppure toglierli dallo snapshot.
- **Aggiornamento 2026-12-15 (parziale).** Dal passo T1 la sessione registra i passi: [`_record_step`](../../backend/app/agent/stream_session.py) (righe 280-296, chiamato alla riga 230 per ogni evento `step`) imposta `active_tool` (nello snapshot `tool_used`) e aggiunge a `execution_trace` ogni passo finito, con la sua nota di avanzamento; lo snapshot `sync` (`get_snapshot`, righe 319-336) li porta, insieme a `progress_note`. Contratto degli eventi in [step_events.py](../../backend/app/agent/step_events.py). **Restano vuoti `plan_steps` e `plan_structure`**: sono dichiarati (righe 61-62) e messi nello snapshot (righe 329-330), ma nessun codice li scrive. L'issue resta quindi aperta solo per il piano ([06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md), 3.1, lo diceva già).
- **Risolto 2026-12-24.** Il piano in esecuzione pubblica a ogni cambio un evento `plan` (`plan_steps` e `plan_structure.nodes`, la forma `PlanStructure` della Web UI, con lo stato di ogni passo: `pending`, `running`, `success`, `failed`, `rolled_back`; senza argomenti). La sessione lo tiene per lo `sync`, la Web UI lo applica al messaggio e al pannello laterale; vale anche per la ripresa dopo un'approvazione. Finito il turno la risposta `final` resta quella di prima: `plan_structure.steps`, che la Web UI non disegna (mostra solo `plan_steps` di un piano proposto).

## ISS-35
**La Web UI ignora gli eventi `approval_required` e `status`** — S4

- **Evidenza** (15/11/2026): il backend li emette durante il turno, ma `consumeStream` ([chat.ts](../../frontend/src/api/chat.ts)) non ha un caso per loro: la richiesta di approvazione si vede solo con `final`, e lo stato fermato/in pausa solo dalla risposta delle route di controllo.
- **Effetto**: oggi nessuno visibile, perché `final` arriva subito dopo l'approvazione; conta per un client che resta agganciato a un turno ripreso o messo in pausa da un altro dispositivo.
- **Aggiornamento 2026-12-15 (parziale).** Dal 2026-12-06 (`8c481f4`) `consumeStream` ([chat.ts](../../frontend/src/api/chat.ts)) ha un caso per `status` (riga 331, `onStatus`, usato da `useChat.ts`) e per `step` e `progress`. Non ha un caso per `approval_required`, che il backend emette ancora durante il turno (`agent_loop.py`, riga 1185): la scheda arriva solo con `final`.
- **Risolto 2026-12-24.** `consumeStream` gestisce `approval_required`: la scheda compare sul messaggio in corso e il `final`, che sostituisce il messaggio, la porta una volta sola. Lo `sync` non diceva che una richiesta aspettava: ora ha `approval` (i campi dell'evento). L'evento parte anche quando a sospendersi è un passo di un piano, che prima si annunciava solo con `final`. Resta una finestra di pochi millisecondi tra la scheda e la chiusura del turno in cui una decisione risponde 409 (turno in corso).

## ISS-36
**Le sessioni di streaming finite restano in memoria** — S3

- **Evidenza** (15/11/2026, durante C0): una `StreamSession` finita resta nel dizionario delle sessioni attive ([stream_session.py](../../backend/app/agent/stream_session.py)) finché lo stesso thread non avvia un turno nuovo: il dizionario cresce con il numero di conversazioni, con il testo accumulato di ognuna.
- **Da fare**: togliere la sessione qualche minuto dopo la fine (serve ancora a chi si riaggancia subito).
- **Controllo 2026-12-15**: ancora aperto. `remove_session` ([stream_session.py](../../backend/app/agent/stream_session.py), riga 400) è chiamato solo dai turni sincroni (`api/agent_runner.py`, riga 366) e dai lavoratori dei task (`tasks/manager.py`, righe 325 e 338); una sessione di un turno in streaming resta in `_active_sessions` finché lo stesso thread non ne avvia un'altra. Confermato anche da [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md) (3.1).
- **Risolto 2026-12-23**: `create_session` toglie le sessioni finite da più di 10 minuti (`FINISHED_KEEP_SECONDS`); chi si riaggancia dopo rilegge la conversazione dal database.

## ISS-37
**`POST /v1/chat/stop` su un turno già finito salva comunque "interrotta"** — S4

- **Evidenza** (15/11/2026): la route salva "[Esecuzione interrotta dall'utente]" anche se la sessione è già finita. Il comando `/stop` dei canali controlla prima che il turno sia attivo; la route no.

## ISS-38
**La ricerca web non porta nel contesto i prodotti che Bing non indicizza** — S2

- **Evidenza** (20/11/2026, uso reale con `PXQN-Qwen3.8-27B-OneCard-MTP`): nella chat `thread_1794673120151` il confronto dei display, tra gli altri di Brilliant Labs Halo, si chiude con «Non ho trovato informazioni specifiche sul display di questo modello nelle fonti recuperate». Il prefetch aveva una sola fonte, una pagina Amazon di un altro prodotto RayNeo. La scheda hardware di Halo è pubblica (`docs.brilliant.xyz`). Il 20/11 la stessa pipeline, rieseguita nel backend in esecuzione, non restituisce nulla sulle query puntate a Halo, mentre «RayNeo X2 specs» restituisce dieci pagine. Dettaglio, riproduzione e piano: [05-USAGE-2026-11-20.md](05-USAGE-2026-11-20.md).
- **Fatto il 26/11/2026** (`4ed4ae8`..`2825225`, su CT 125): quando un motore è sospeso, bloccato da un captcha o in errore, il testo dato al modello lo dice e chiede di non concludere che il prodotto non esista; una domanda che elenca più prodotti diventa una ricerca per prodotto (al massimo 8 per chiamata, nuovi tentativi compresi), e un nome che non compare nelle sue fonti viene cercato da solo; il filtro di rilevanza accetta il plurale semplice ("lab" e "labs"). Prova dal vivo con la domanda del 14/11: avviso di ricerca degradata, 8 ricerche, 8 fonti (prima 1).
- **Resta**: un motore che indicizzi Halo in SearXNG (configurazione del servizio, non di questo repo); il budget di 3 pagine lette, che con 7 prodotti lascia ai restanti solo gli snippet; da osservare se 8 ricerche di fila fanno sospendere altri motori.

## ISS-39
**Un'immagine sul modello Vision esaurisce la VRAM, chiude il modello e in chat compare HTTP 502** — S1

- **Evidenza** (7, 14 e 15/11/2026, `PXQN-Qwen3.8-27B-Vision`): ogni turno con un'immagine allegata finisce con «Il modello non ha completato la richiesta (HTTP 502)» e il modello sparisce dalla GPU. Il journal di llama-swap di quelle richieste è un `cudaMalloc` fallito (594 MiB per il grafo dell'immagine, pochi MiB liberi sulla scheda da 16 GB) seguito da «upstream process exited unexpectedly». Le chiamate di solo testo allo stesso modello, anche da decine di migliaia di token, vanno a buon fine. Dettaglio e piano: [05-USAGE-2026-11-20.md](05-USAGE-2026-11-20.md).
- **Fatto il 26/11/2026** (`ccfce54`..`95cf311`, su CT 125): un 502 del server locale su una richiesta con un'immagine diventa «L'immagine non è entrata nella memoria della GPU e il modello è stato chiuso» (il provider cloud no); l'immagine va solo alle chiamate che la guardano (risposte, piano, query del prefetch visivo), non alla selezione dei tool né al titolo; ogni immagine viene ridimensionata (lato lungo al massimo 1920) prima dell'invio.
- **Preset cambiato il 26/11/2026** su CT 100 (decisione del maintainer): contesto 128K e proiettore sulla CPU (`no-mmproj-offload`), circa 5 s per immagine; da provare con un'immagine vera.
- **Resta**: il titolo che parte in parallelo alla risposta con immagine e produce un secondo 502 nel log quando il processo muore.

## ISS-40
**Un'approvazione di chat scaduta risponde 404, oppure viene accettata dopo i 5 minuti** — S1

- **Evidenza** (18/11/2026): `apr_fdedb771433c` è `minecraft-rcon__mc_list_players`, una lettura. Creata alle 22:33:31Z con scadenza a 300 secondi, risulta `denied` alle 22:47:51Z, quattordici minuti dopo. In chat il messaggio è «Richiesta '…' non trovata o già risolta». La conferma non nasce dal guardrail di scrittura: `minecraft-rcon` e `minecraft-bot` non sono classificati, e il default li tratta come un'uscita pubblica, quindi ogni tool chiede conferma appena il turno ha richiamato memoria privata. Dettaglio e piano: [05-USAGE-2026-11-20.md](05-USAGE-2026-11-20.md). La scheda in sé arriva con l'evento `final`; [ISS-35](#iss-35) riguarda chi si riaggancia a un turno già in pausa.
- **Fatto il 26/11/2026** (`c5a68e5`..`ef97269`, su CT 125): il ripristino dal database usa la scadenza vera della riga; ogni percorso di risoluzione (chat, run, route delle automazioni) risponde con lo stesso contratto: 404 `not_found`, 409 `already_resolved` (con l'azione registrata), 410 `expired`; nessuna decisione viene registrata dopo `expires_at` (prima un click tardivo finiva salvato come rifiuto); la pulizia in memoria scrive `expired` anche sul database; la scadenza di chat passa da 5 a 30 minuti e la scheda la mostra ("Scade alle …"), si chiude da sola alla scadenza e, se chiusa, disabilita i pulsanti e dice perché. Verifica dal vivo: `apr_fdedb771433c` risponde 409, `apr_88fd0cd1ae11` 410 e la scheda si chiude con "Richiesta scaduta il 16 nov alle 02:38".
- **Limite noto**: le schede salvate prima del 26/11 non hanno la scadenza, quindi mostrano i pulsanti attivi finché un click non riceve 410.
- **Resta, al maintainer**: classificare `minecraft-rcon` e `minecraft-bot` in Impostazioni > MCP > "Sensibilità dei dati per server" (risultati `internal`, può ricevere `private`, come `proxmox-mcp`). È una scelta sul livello dei dati, quindi non la fa un agente.
- **Proposta, non fatta**: quando la destinazione è un server MCP non classificato, il motivo della conferma lo dica ("non è classificato: vale come un'uscita pubblica, classificalo in Impostazioni > MCP").

## ISS-41
**Un messaggio mandato mentre un turno lavora viene salvato ma non elaborato; Telegram lo scarta** — S2

- **Evidenza** (lettura del codice, 30/11/2026): `start_turn` salva il messaggio dell'utente ([agent_runner.py:292](../../backend/app/api/agent_runner.py)), poi trova una sessione attiva sul thread e restituisce quella (`:300-302`): il secondo messaggio resta nella cronologia senza risposta. Controllo e creazione della sessione non sono atomici (`:300` e `:304`). Le route sincrone (`/v1/invoke`, `/v1/act`, `/v1/plan`, `run_agent_flow`) non controllano affatto e sovrascrivono la sessione nel registro. Telegram risponde "c'è già un turno in corso" e scarta il messaggio ([channels/hub.py:150-156](../../backend/app/channels/hub.py)). La Web UI disattiva la casella di testo mentre il turno lavora ([ChatComposer.tsx](../../frontend/src/components/chat/ChatComposer.tsx)).
- **Proposta**: una coda per thread (strategia `enqueue`) con creazione atomica della sessione; Web UI e Telegram mettono il messaggio in coda. È il passo T0 di [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md#8-ordine-di-costruzione-proposto).

## ISS-42
**Lo stop non ferma il piano e il grafo arriva comunque in fondo; `timeout_seconds` delle modalità non è letto** — S3

- **Evidenza** (lettura del codice, 30/11/2026): `_PlanRun.advance` ([execution_log.py:332](../../backend/app/agent/execution_log.py)) esegue i passi senza controllare lo stop della sessione: un piano in esecuzione continua fino alla fine. Nel loop lo stop è controllato prima di ogni passo e di ogni chiamata al modello, ma il grafo prosegue fino a `respond` con chiamate che restituiscono vuoto. Un tool già partito non viene interrotto. `ModePolicy.timeout_seconds` (15/30/120/300 s, [mode_policy.py](../../backend/app/agent/mode_policy.py)) non è usato da nessuna parte.
- **Proposta**: controllo dello stop prima di ogni passo del piano; dopo lo stop il grafo salta a una chiusura breve; `timeout_seconds` applicato o tolto.
- **Fatto il 30/11/2026**: `_PlanRun.advance` controlla stop e pausa della sessione prima di ogni passo. Fermato, il piano non esegue altri passi, **non** fa il rollback (fermare non è annullare) e il riepilogo dice quanti passi già eseguiti restano. Restano la chiusura breve del grafo dopo lo stop e `timeout_seconds`.
- **Fatto il 24/12/2026**: dopo lo stop il grafo va da ogni nodo a `respond` (`_unless_stopped` in `graph.py`); i nodi in corso non fanno altre chiamate al modello, ricerche o tool (router, prefetch, giudice del richiamo, compattazione, piano, loop dell'agente, chiamate strutturate, rollback, `distill`). Il testo già prodotto resta la risposta; senza testo la risposta è "[Esecuzione interrotta dall'utente]". `ModePolicy.timeout_seconds` è stato tolto. Corretti insieme: `create_session` non lega più la sessione al contesto di chi chiama (un thread di un canale restava legato a una sessione fermata), e `intake` azzera i risultati del turno precedente salvati nel checkpoint (approvazione, tracce).
- **Restano**: un tool già partito arriva in fondo, con le chiamate al modello che fa al suo interno.

## ISS-43
**Il rollback del piano chiama il client MCP direttamente, senza registry, controlli e audit** — S2

- **Evidenza** (lettura del codice, 30/11/2026): i passi del piano passano dal `ToolRegistryManager`, ma il rollback dichiarativo chiama `get_mcp_hub().call_tool` ([execution_log.py:176](../../backend/app/agent/execution_log.py)): niente guardrail, controllo delle uscite di dati né audit per un'azione che modifica qualcosa. Le dichiarazioni di rollback esistono solo per i tool di Proxmox ([tool_catalog.py](../../backend/app/agent/tool_catalog.py)).
- **Proposta**: rollback tramite il registry, come i passi; dichiarazioni di inversa anche per i tool interni (calendario). Passo T3 di [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md#55-precisare-fermare-annullare-tornare-indietro).
- **Fatto il 30/11/2026**: `execute_rollback_for_step` riceve chi esegue la compensazione, e il piano gli passa `ToolRegistryManager.execute_tool` con il task `Rollback: …`, la modalità di sicurezza e l'etichetta del piano. Guardrail, impostazioni dei tool, controllo delle uscite e audit valgono anche per le compensazioni. Una compensazione che chiederebbe una conferma non si esegue: la richiesta viene chiusa (`resolved_by = system:rollback`) e il passo finisce tra quelli "da annullare a mano", con il piano del modello. Un tool bloccato nelle impostazioni resta bloccato anche nel rollback. I test lo hanno mostrato: `test_mcp_hub` lasciava `stop_container` bloccato nel database dei test, e prima il rollback lo eseguiva lo stesso. Restano da fare le inverse dei tool interni (T3).

## ISS-44
**Una run annullata durante l'ultimo step finisce `completed`; nessun pulsante per annullare una run** — S3

- **Evidenza** (lettura del codice, 30/11/2026): il runner legge pausa e annullamento dal database solo prima di ogni step ([runner.py:202-213](../../backend/app/automations/runner.py)); finito l'ultimo step scrive `COMPLETED` senza rileggere lo stato (`:264-270`), quindi un `POST /v1/automations/runs/{id}/cancel` arrivato durante l'ultimo step viene sovrascritto. La Web UI usa pausa e ripresa (`useRunActions.ts`) ma non chiama mai l'annullamento.
- **Proposta**: rileggere lo stato prima di scrivere quello finale (o un `cancel_requested` separato, come in [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md#4-i-concetti)); pulsante "Annulla" accanto a "Pausa".
- **Fatto il 30/11/2026**: il runner rilegge lo stato prima di scrivere `completed`; l'annullamento vale solo per una run non finita (altrimenti 409 `not_cancellable`, prima sovrascriveva anche una run completata) e nega le approvazioni in attesa della run; pulsante "Annulla" con la conferma nella scheda dell'automazione e nello storico delle run.

## ISS-45
**`trigger_automation_run` esegue la run dentro il turno della chat** — S3

- **Evidenza** (lettura del codice, 30/11/2026): il tool chiama `runner.execute_run` in modo sincrono ([automations_tool.py:631-646](../../backend/app/registry/automations_tool.py)): la chat resta bloccata per tutta la run, e la run eredita i contextvars del turno, quindi uno stop della chat svuota le chiamate al modello dello step. Le route avviano invece le run in background (`BackgroundTasks`, [routes/definitions.py](../../backend/app/automations/routes/definitions.py)).
- **Proposta**: il tool avvia la run in background e restituisce subito il `run_id`; il risultato arriva come notifica. Passo T1 di [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md#8-ordine-di-costruzione-proposto).
- **Fatto il 30/11/2026**: il tool crea la run e la esegue in un thread con un contesto vuoto, restituendo subito `status: started` e il `run_id`; uno stop della chat non tocca più la run. La notifica a fine run arriva con C3.

## ISS-46
**Un piano vecchio della conversazione veniva rieseguito da ogni turno `act` con `execute`** — S1

- **Evidenza** (trovata dal worker di T1 e verificata nel codice il 30/11/2026): `plan_structure` resta nello stato che il checkpointer di LangGraph salva per conversazione, e lo stato iniziale di un turno non lo azzera. `act_graph_node` esegue il piano se c'è un `plan_structure` e `execute` è acceso, e la Web UI manda `execute` acceso di base: in una conversazione che aveva avuto un piano, ogni richiesta che il router mandava in `act` rieseguiva quel piano (sempre con guardrail e approvazioni, ma senza che l'utente lo chiedesse).
- **Fatto il 30/11/2026**: `intake_node` tiene il piano solo se l'ultima risposta dell'agente nella conversazione è quel piano e non è ancora stato eseguito (nessuna traccia di esecuzione); altrimenti azzera `plan_structure`. Test in `tests/test_stale_plan.py`; i test del rollback e dei task ora mostrano il piano prima di eseguirlo.

## ISS-47 … ISS-61
Evidenze, cause con file e righe, correzioni proposte e piano (F1-F10): [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md).

## ISS-78
**Uno step di automazione eseguiva qualunque file `.py`; un artefatto poteva indicare qualunque file** — S2 · ✅ Risolto

- **Evidenza** (lettura del codice, 24/12/2026): uno step di codice girava lo script indicato da `script_path`, qualunque fosse. Il processo è separato ma vede i file e la rete del backend, `.env` compreso, e l'analisi del codice vieta solo poche chiamate. L'agente può scrivere un file `.py` con `save_artifact` e proporre un'automazione che lo esegue: la conferma mostrava il percorso, non il codice. Era una via attorno a [ISS-18](#iss-18). Inoltre il percorso di un artefatto creato da uno script non era controllato: da lì si poteva scaricare, o cancellare, un file qualunque. Nessuna automazione dell'istanza in uso aveva step di codice.
- **Fatto**: si eseguono solo gli script del programma (`app/automations/loops`) e quelli in `<DATA_DIR>/automation_scripts`, che nessun tool scrive ([code_runner.py](../../backend/app/automations/code_runner.py), `script_file`); i file degli artefatti si leggono, scaricano e cancellano solo dentro la loro directory ([artifacts.py](../../backend/app/automations/db/artifacts.py), `stored_file`). Collegamenti simbolici e `..` compresi. Il nome della funzione da chiamare (`entrypoint`) entrava nel sorgente del processo che esegue lo script, quindi poteva essere codice: ora nome e percorso arrivano come dati. Test: `tests/test_automation_files.py`.
- **Resta**: uno script dell'installazione gira ancora senza isolamento; per eseguire codice del modello c'è la sandbox (ISS-73).

## ISS-79
**Un errore del server a metà dello stream passava per una risposta intera** — S1 · ✅ Risolto

- **Evidenza** (log dell'istanza in uso, due giorni): 16 volte su circa 3.600 richieste il server dei modelli risponde 200, comincia lo stream e lo chiude con un evento `{"error": ...}` al posto delle `choices`: 15 su chiamate piccole a output strutturato (router, controllo dell'ascolto), una su un turno con il tool calling nativo. La stessa richiesta a temperatura 0 tende a fallire ancora; la causa probabile è la generazione vincolata, dentro il server.
- **Causa**: `_consume_stream` in [providers.py](../../backend/app/llm/providers.py) leggeva solo `usage`, `timings` e `choices`. Quanto ricevuto tornava come risultato completo: risposta troncata mostrata e salvata come finita, JSON a metà che diventava un errore di validazione, chiamata a tool troncata eseguita o persa.
- **Fatto**:
  - L'evento di errore (oggetto o stringa, con o senza `choices`) e `finish_reason: "error"` fanno fallire la chiamata con `error_kind` `server_error`; un `code` 4xx nell'evento è un errore della richiesta e tiene la sua classe. Con llama.cpp vale lo stesso per uno stream chiuso senza `finish_reason` né `[DONE]`. Del messaggio del server restano solo `type` e `code`: può citare il testo generato.
  - Dopo un `server_error` il provider fa un solo nuovo tentativo, se l'utente non ha ancora visto del testo (il solo ragionamento non conta) e non ha fermato il turno. Le chiamate strutturate lo fanno senza `response_format`, e senza restano i tentativi di validazione successivi. Timeout, problemi di connessione ed errori HTTP non si ripetono. Metriche e costo contano i due tentativi.
  - Il testo già mostrato resta nel messaggio, seguito dall'errore (`isError`); il risultato fallito non porta né `content` né chiamate di tool. Test: `tests/test_stream_errors.py`.
- **Resta**: per gli altri server (vLLM, LM Studio, i cloud, Bedrock) uno stream chiuso senza una fine vale ancora come completo, perché non è verificato cosa mandano. Se la connessione cade o scade a metà, il testo già mostrato viene ancora sostituito dal messaggio d'errore. L'adapter di Ollama ignora gli errori.
