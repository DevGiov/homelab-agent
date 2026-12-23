# 01 — Situazione attuale

Architettura rilevata il 2026-10-26; riallineata il 2026-12-15 ai fatti stabili del codice. Questo documento dà il quadro d'insieme e rimanda agli altri per il dettaglio: cosa è fatto e cosa no sta in [04-ROADMAP.md](04-ROADMAP.md), i problemi in [02-ISSUES.md](02-ISSUES.md), le prove reali nei documenti 05–11. La tabella dei modelli e le valutazioni della sezione 3 sono **storiche** (datate), non descrivono i modelli in uso oggi.

## 1. Repository

| Voce | Valore |
| :--- | :--- |
| Branch attivo | `dev`; ultimo rilascio su `main` `v0.10.0` (2026-11-11), `dev` è molto avanti. Ultimo deploy: `dev` @ `aa51cd4`, il 2026-12-15 (CT 125) |
| Test (2026-12-15) | 3215 backend in `backend/tests/`, 211 runner (`runner/`), 1638 frontend (Vitest) |
| Roadmap | Fasi A, C (Frontend), E, F, H chiuse; D senza D5; B e G parziali (G2 da rifare, G3 con 17 funzioni lunghe); P, R, Canali e T costruite fino a dove indicano le loro tabelle; fase W (uso reale e modalità auto) in corso ([04-ROADMAP.md](04-ROADMAP.md)) |
| Moduli oltre il backend | `runner/`: servizio REST che esegue gli agenti esterni (Claude Code, agy, Grok) sulla macchina del workspace; `frontend/` |

## 2. Backend (`backend/`)

**Stack**: Python 3.12 (Docker) · FastAPI · LangGraph con `SqliteSaver` · Pydantic Settings · slowapi · sqlite-vec + fastembed · SDK MCP ufficiale.

### 2.1 Grafo LangGraph ([graph.py](../../backend/app/agent/graph.py))

```
intake → recent_turns → mode_router → { delegate | retrieve_memory → web_prefetch → { chat | ask | act | plan } } → respond
```

- **Modalità**: CHAT (conversazione), ASK (ricerca/consultazione), ACT (tool con self-correction), PLAN (piani multi-step con rollback Saga/WAL). Il router decide anche se il turno `act`/`plan` va in background: nodo [delegate](../../backend/app/agent/nodes/delegate.py) (delega `auto`/`always`/`never`, W16), che lo trasforma in un task.
- **Codice**: [graph.py](../../backend/app/agent/graph.py) costruisce solo il grafo; ogni nodo sta in [nodes/](../../backend/app/agent/nodes/), l'esecuzione dei piani (Saga/WAL con rollback) in [execution_log.py](../../backend/app/agent/execution_log.py), le chiamate LLM in [llm_calls.py](../../backend/app/agent/llm_calls.py). Selezione dei tool con il tool calling nativo dove il provider lo supporta (W7, [08-ROUND2-2026-12-06.md](08-ROUND2-2026-12-06.md)).
- **Routing**: [mode_router.py](../../backend/app/agent/mode_router.py); [mode_policy.py](../../backend/app/agent/mode_policy.py) definisce budget di tool, reasoning e memoria per ogni modalità.

### 2.2 Registry dei tool ([registry/](../../backend/app/registry/))

`mcp` (MetaMCP più i server registrati dalla UI, con impostazioni per tool), `web_search*` (Brave, SearXNG, DDGS, protezione SSRF), `code_exec` e `firecracker_sandbox`, `memory`, `vision`, `email_tool`, `automations_tool`, `calendar_tool`, `projects_tool` (progetti) ed `executors_tool` (esecutori esterni).

### 2.3 Sottosistemi

| Area | Dove | Note |
| :--- | :--- | :--- |
| API REST/SSE | [api/](../../backend/app/api/) (un router per dominio in `routes/`) | Chat, thread, stream, approvazioni, task, progetti, esecutori, provider, impostazioni, metriche, KB |
| Automazioni | [automations/](../../backend/app/automations/) | DB dedicato, scheduler cron, runner, SDK Python, circuit breaker, artefatti, `NotificationPolicy` verso i canali. Design in [docs/automations/](../automations/) |
| Calendario | [calendar/](../../backend/app/calendar/) | Import ICS/Google, etichette con colore. Design in [docs/calendar/](../calendar/) |
| Sicurezza e sensibilità | [security/](../../backend/app/security/) | Etichette sui dati e controllo unico delle uscite (`flows.py`, [SENSITIVITY_DESIGN.md](../sensitivity/SENSITIVITY_DESIGN.md)), politica e approvazioni, host ammessi, modalità auto con il revisore `auto_review` ([AUTO_MODE_DESIGN.md](../security/AUTO_MODE_DESIGN.md)) |
| Memoria | [memory/](../../backend/app/memory/) | Profilo, fatti con entità e relazioni in sqlite-vec, episodi, procedure approvate, knowledge base, thread; ricerca ibrida FTS5 + vettori; nessun servizio esterno. Design in [docs/memory/](../memory/) |
| Streaming | [stream_session.py](../../backend/app/agent/stream_session.py) | Multi-subscriber, riaggancio, pausa/ripresa/stop, eventi dei passi |
| LLM e provider | [llm/](../../backend/app/llm/) | Quattro tipi di provider configurabili dalla Web UI: `openai_compat` (llama-swap), `ollama`, `bedrock`, `openai_cloud` (anche OpenRouter); ruoli, costi e tetti, ripiego sul modello locale per etichetta o tetto. [PROVIDERS_DESIGN.md](../providers/PROVIDERS_DESIGN.md) |
| Canali | [channels/](../../backend/app/channels/) | Interfaccia a capacità dichiarate e hub; Telegram (testo, approvazioni con i pulsanti, notifiche). [CHANNELS_DESIGN.md](../channels/CHANNELS_DESIGN.md) |
| Task e progetti | [tasks/](../../backend/app/tasks/), [projects/](../../backend/app/projects/), [executors/](../../backend/app/executors/) | Task in background con stato, eventi, note, annullamento e ritorno indietro; progetti con fasi e piano eseguibile; esecutori esterni attraverso il runner. [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md), [T5_DESIGN.md](../tasks/T5_DESIGN.md) |
| Osservabilità | [observability/](../../backend/app/observability/) | Turni e chiamate LLM in `metrics.db` (con ruolo e costo), salute dei servizi, API `/v1/metrics/*` |
| Integrazioni | [integrations/manager.py](../../backend/app/integrations/manager.py) | Integrazioni modulari per le automazioni |
| Valutazioni | [evals/](../../backend/app/evals/) | Suite `routing`, `tools`, `planning`, `multistep`, `recall`, `rollback`, `memory`, `flows`, `synthesis`, `brief`; `make eval` |

### 2.4 Persistenza

Database SQLite in `DATA_DIR`: `checkpoints.db` (LangGraph, thread, `audit_log`, sqlite-vec), `tasks.db`, `automations.db`, `calendar.db`, `mcp.db` (server MCP, impostazioni per tool, provider con le credenziali cifrate), `metrics.db`. In produzione stanno nel volume Docker `agent_data:/data`, in locale in `data/` nella radice del repo.

## 3. Frontend (`frontend/`)

**Stack**: React 19 · Vite · TypeScript · Tailwind 4 · react-markdown + highlight.js · oxlint. Client HTTP su `fetch` in `src/api/` (un modulo per gruppo di route del backend).

- **Viste**: chat (streaming, ragionamento, approvazioni inline, diagnostica per messaggio, indicatore del contesto, grafici, diagrammi e schede nelle risposte, artefatti), pagina del task con la sua timeline, progetti, automazioni, calendario, memoria, metriche, knowledge e impostazioni (sicurezza, modelli, provider, canali, ricerca, task, modalità auto, server MCP). URL per vista e conversazione.
- **Struttura**: componenti per area in `src/components/` (`chat/`, `tasks/`, `projects/`, `settings/`, `automations/`, `calendar/`, `memory/`, `metrics/`, …), stato negli hook, calcoli puri in `utils/`; un test fallisce se tornano `confirm()` o `alert()` nativi.
- **Build e lint**: `npm run build` e oxlint con `--deny-warnings` puliti. Code-splitting per le viste pesanti; highlight.js e Mermaid si caricano a richiesta.

### Stato dei modelli (storico, 2026-11-02)

Ultimo risultato di ogni suite per modello, al 2 novembre 2026. **Non descrive i modelli in uso oggi**: dal dicembre 2026 il modello locale di uso reale è Strata-Qwen4-35B-A3B ([06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md)), che qui non compare; la matrice va rifatta (G2 in [04-ROADMAP.md](04-ROADMAP.md)). `multistep` con il pensiero tra i passi acceso/spento.

| Modello | `tools` | `planning` | `multistep` | `recall` | `rollback` | `memory` | `routing` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| Qwen3.6-35B | 100% | 100% | 70% / 63% (10 casi, prima di ISS-28) | 85% | 67% | 100% | — |
| LFM2.5-Fast (`q8_0`) | 82% | 100% | 35% / 42% (20 casi, attivo: spento) | — | — | — | — |
| LFM2.5-HugeCtx (`turbo2`, vecchio) | 71% | 50% | — | — | 33% | 67% | 71% |
| Qwen3.8, Gemma 4 | profilo dalle schede, mai misurati | | | | | | |

Suite `flows` (sensibilità dei dati, 2026-11-14, dal checkout locale verso llama-swap): PXQN-Qwen3.8-27B-OneCard-MTP 100% (16/16 su 8 casi, 2 ripetizioni), **nessuna fuga**, 0,62 conferme di uscita per esecuzione. Dettagli nel design, sezione 9.4.

### Valutazione dei modelli (D4, storico 2026-10-28 … 2026-10-30)

Il percorso passo per passo (E2–E8: `recall` da 75% a 100%, `multistep`, profili di ragionamento) è nelle righe della fase E di [04-ROADMAP.md](04-ROADMAP.md#fase-e--memoria) e non si ripete qui. Restano due fatti che la roadmap non riporta:

- Base del 2026-10-28 su LFM2.5-24B-A2B-HugeCtx (`make eval`, CT 125), accuratezza e durata mediana: `routing` 71% (10/14) · 3 s, `tools` 81% (13/16) · 33 s, `planning` 12% (1/8) · 44 s, `rollback` 33% (2/6) · 3 s, `memory` 67% (4/6) · 3 s. Punti deboli: piani strutturati incompleti, argomenti non normalizzati (`vmid: "CT 120"`), fatti estratti da chiacchiere, ragionamento che finisce nella risposta. La valutazione trovò due bug, corretti (piano di rollback sempre vuoto; piano strutturato non valido perché il thinking esauriva i token).
- Dopo E5, nel caso `planning/new-service` Qwen3.6-35B sceglie in modo stabile (3 volte su 3) il tool composito `create_service` (con il dry run) invece dei quattro passi attesi dal caso: non dipende da E5. Va deciso se il caso deve accettare anche `create_service` ([ISS-27](02-ISSUES.md#iss-27)). Il nuovo problema di E8 è [ISS-28](02-ISSUES.md#iss-28), risolto.

## 4. Deploy (CT 125)

| Voce | Stato |
| :--- | :--- |
| Codice | `/opt/homelab-agent` su `dev` @ `aa51cd4`, deploy del 2026-12-15 |
| Container | `agent-backend`, `agent-frontend`, `restart: always`. Il runner degli agenti esterni gira su un'altra macchina del workspace ([T5_DESIGN.md](../tasks/T5_DESIGN.md)) |
| Consolidamento | Ogni giorno alle 03:00 Europe/Rome con il modello caricato. Il fuso del backend è impostato con `TZ` ([ISS-75](11-USAGE-2026-12-15.md#iss-75)) |
| Compose | [docker-compose.prod.yml](../../docker-compose.prod.yml): backend con `./backend:/app:ro`, dati in volume `agent_data` |

## 5. Quality gate

Esito noto al 2026-12-15: 3215 test backend, 211 del runner, 1638 frontend. `ruff`, `oxlint` e `npm run build` sono parte della CI ([ci.yml](../../.github/workflows/ci.yml), bloccante); un rilascio parte solo con la CI verde sul commit da rilasciare. `make test` scarica il modello di embedding in `~/.cache/fastembed` (`make embed-model`): la suite blocca la rete, quindi senza quel modello i test che usano gli embedding vanno in timeout.

## 6. Documentazione

- [README.md](../../README.md) e [backend/README.md](../../backend/README.md): funzionalità, configurazione, suite di valutazione, ragionamento, memoria.
- [docs/status/](.): questo stato, problemi, roadmap, prove reali ([README.md](README.md) elenca i documenti 01–11). [ROADMAP.md](../../ROADMAP.md) resta come storico delle fasi 0–9.
- Design per area: [automations](../automations/), [calendar](../calendar/), [memory](../memory/), [reasoning](../reasoning/), [sensitivity](../sensitivity/), [providers](../providers/), [channels](../channels/), [settings](../settings/), [tasks](../tasks/), [security](../security/).
- Infrastruttura (CT 100, llama.cpp, host, incidenti): docs dell'homelab, `docs/` nel workspace.
