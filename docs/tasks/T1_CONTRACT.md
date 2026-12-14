# T1 — Task del nostro loop: contratto

**Data:** 30 novembre 2026. Contratto tra backend e frontend per il passo T1 di [TASKS_DESIGN.md](TASKS_DESIGN.md#8-ordine-di-costruzione-proposto), sopra T0 ([T0_CONTRACT.md](T0_CONTRACT.md)). Decisioni del maintainer: [TASKS_DESIGN.md, sezione 9](TASKS_DESIGN.md#decisioni-prese).

## Comportamento

1. **Quando nasce un task.** Un turno in streaming della Web UI o di un canale, dopo il router, va in `act` o in `plan`: invece di eseguire, il grafo crea un task e chiude il turno con una risposta fissa, senza chiamare il modello: "Ci penso io: ti scrivo qui quando ho finito." La conversazione è subito libera.
   - **Non diventano task:**
     - i turni sincroni (`/v1/invoke`, `/v1/act`, `/v1/plan`), che vogliono il risultato nella risposta;
     - gli step agentici delle automazioni;
     - la ripresa di un turno dopo un'approvazione;
     - un turno con `execute` che esegue un piano già mostrato (è la conferma dell'utente, la vuole vedere subito);
     - tutto, quando la scelta di delegazione del turno è `never`;
     - in `auto`, un turno `act` che il router giudica breve (`effort: quick`).
   - **Scelta (W16).** `delegation`: `auto | always | never`. Vale quella del messaggio (`ChatRequest.delegation`) o, senza, il default del canale: impostazioni a runtime `tasks.delegation_web`, `tasks.delegation_telegram` (default `auto`) e `tasks.delegation_other` (default `always`), come quelle dei canali ([RUNTIME_SETTINGS_DESIGN.md](../settings/RUNTIME_SETTINGS_DESIGN.md)). `never`: mai; `always`: ogni `act` e `plan`; `auto`: un `plan` delega, un `act` delega se il router dice `effort: long` e resta nel turno se dice `quick`; senza risposta del modello resta nel turno sulla Web UI e delega su ogni canale. Dettagli in [10-USAGE-2026-12-14.md](../status/10-USAGE-2026-12-14.md#iss-62).
2. **Dove gira il task.**
   - Il task esegue lo stesso grafo con la modalità già decisa (`force_mode`), quindi senza una seconda chiamata al router.
   - Il grafo usa una chiave sua, `task:<task_id>`, sia per il checkpointer di LangGraph sia per la `StreamSession`: un task e un turno della stessa conversazione non si scrivono mai lo stato a vicenda.
   - La cronologia, il riassunto e la memoria vengono dalla conversazione di partenza: nuovo campo dello stato `context_thread_id`, letto da `recent_turns_node` e `retrieve_memory_node` al posto di `thread_id` quando c'è.
3. **Quanti alla volta.** Un task alla volta per provider locale (quello di ripiego, per esempio `llamacpp`). Sui provider cloud girano fino a `tasks.cloud_parallel` (default 2). Gli altri restano `submitted`, in coda nel database, e partono in ordine di creazione.
4. **Precedenza alla conversazione** (TASKS_DESIGN 5.2, opzione A).
   - Ogni chiamata a un provider locale passa da un semaforo con due classi: **interattiva** (un turno di conversazione) e **di task** (variabile di contesto `task_id_var` impostata dal lavoratore del task).
   - Prima di ogni chiamata, un task aspetta finché c'è una chiamata interattiva in corso o in attesa. La chiamata già in corso del task non si interrompe: la conversazione aspetta al massimo la sua fine.
   - Le chiamate ai provider cloud non passano dal semaforo.
5. **Eventi dei passi.**
   - L'agent loop e il piano emettono sulla sessione un evento `step`: `{"type": "step", "phase": "start"|"end", "index", "tool", "summary", "ok"}`. `summary` è al massimo di 160 caratteri e passa lo stesso controllo dei canali, con il livello della Web UI. Se il modello ha scritto del testo insieme alle chiamate di quel passo, l'evento porta anche `note` (W18, ISS-64: evento `progress` della sessione, al massimo 300 caratteri), che il lavoratore salva con gli altri campi.
   - La sessione aggiorna anche `active_tool` ed `execution_trace`, che oggi nessuno scrive ([ISS-34](../status/02-ISSUES.md#iss-34)).
   - Il lavoratore del task salva in `task_events` gli eventi `step`, i cambi di stato e le approvazioni.
6. **Approvazioni dentro un task.**
   - Il loop si sospende come oggi, con il checkpoint e la richiesta. Il checkpoint porta `task_id` nel suo `meta`.
   - Il task passa a `input_required`, e nella conversazione di partenza compare un messaggio dell'agente con la scheda di approvazione: gli stessi campi di oggi (`approval_required`, `request_id`, …) più `task_id`.
   - `POST /v1/approvals/{id}/resolve` su un checkpoint con `task_id` riprende **il task**, nel suo lavoratore e con la sua sessione, e non un turno della conversazione. Lo stesso vale per il rifiuto.
7. **Fine del task.**
   - Il risultato si salva come messaggio dell'agente nella conversazione di partenza, con `task_id`, la sua etichetta di sensibilità e le metriche, e il task passa a `completed`. Se il risultato è un'approvazione, vale il punto 6.
   - Un errore porta a `failed`, con il messaggio "Il task non è andato a buon fine: …".
   - Se il task è nato da un canale, il canale riceve una notifica con il risultato: `ChannelHub.notify(channel, chat, text, tag)`, con lo stesso controllo della risposta di un turno. Se il livello non lo permette, la notifica dice solo che il task è finito, con il link.
8. **Comandi** (in T1 solo dall'API e dalla Web UI; precisare e Telegram arrivano con T2).
   - **Pausa e ripresa:** usano la pausa della sessione del task. La pausa vale solo per un task `working`: in ogni altro stato (in coda, in attesa di un'approvazione, già in pausa, in annullamento) risponde `409 not_working` e non cambia nulla; un task esterno risponde `409 not_pausable`.
   - **Annulla:** imposta `cancel_requested`, ferma la sessione e, se il task è ancora `submitted`, lo toglie dalla coda. Lo stato finale `canceled` lo scrive il lavoratore quando si ferma davvero. Nella conversazione arriva "Task annullato. Ciò che aveva già fatto resta: …" con l'elenco dei passi eseguiti, presi dagli eventi `step` `end` con `ok`.
9. **Riavvio del backend.** All'avvio:
   - i task `working`, `paused` o `input_required` senza checkpoint diventano `failed` con "interrotto dal riavvio del servizio";
   - quelli `input_required` con un checkpoint e un'approvazione ancora valida restano in attesa; se l'utente la approva dopo il riavvio, il task riparte dal checkpoint (stessa ripresa di un turno di chat);
   - quelli `input_required` con l'approvazione scaduta diventano `failed` con "approvazione scaduta";
   - quelli `submitted` ripartono in ordine.
   - **Scadenza.** Un'approvazione di chat o di task dura un'ora (le run, 24 ore). Un task che la aspetta passa a `failed` con "approvazione scaduta" appena scade (un controllo ogni 30 secondi, oltre al clic su una scheda scaduta): messaggio nella conversazione, notifica al canale e progetto avvisato, come per un task finito.
10. **Metriche.** Ogni esecuzione di un task è un turno con `source="task"` e chiave `task:<task_id>` (`observe_turn`).

## Dati

Nuovo database `tasks.db` nella directory dei dati, inizializzato all'avvio come gli altri (`app/startup.py`).

| Tabella | Colonne |
| :--- | :--- |
| `tasks` | `task_id` (`tsk_` + 12 hex), `thread_id` (conversazione di partenza), `origin_channel`, `origin_chat`, `request` (il testo dell'utente), `mode` (`act`/`plan`), `options_json` (gli argomenti del turno: provider, modello, ricerca web, immagini, sicurezza, livello), `provider` (risolto), `status`, `cancel_requested` (0/1), `status_reason`, `tag_json`, `result_message_id`, `created_at`, `started_at`, `finished_at` |
| `task_events` | `id`, `task_id`, `ts`, `type` (`status`, `step`, `approval`, `note`), `data_json` |

Stati: `submitted`, `working`, `paused`, `input_required`, `completed`, `failed`, `canceled`. `rejected` resta riservato agli esecutori esterni (T5).

## API

| Cosa | Contratto |
| :--- | :--- |
| Evento `final` e `ChatResponse` | Campo in più `task: {"task_id", "status", "request"}` quando il turno ha creato un task; `mode` vale `"task"` |
| Messaggi salvati | Un messaggio dell'agente nato da un task ha `task_id` (anche nella cronologia di `GET /v1/threads/{id}`) |
| `GET /v1/threads/{id}` | Campo in più `tasks`: i task della conversazione non finiti, quelli finiti nell'ultima ora e quelli di cui la cronologia ha un messaggio (la scheda, un'approvazione, il risultato: la chat li mostra come un blocco solo, W18), come `TaskSummary` |
| `GET /v1/tasks?status=active\|all&thread_id=` | Lista di `TaskSummary`, i più recenti prima. `active` vuol dire `submitted`, `working`, `paused` e `input_required` |
| `GET /v1/tasks/{id}` | `TaskSummary` più `events`, la lista degli eventi in ordine |
| `GET /v1/tasks/{id}/stream` | SSE della sessione del task (lo stesso generatore del turno di chat: heartbeat `: ping`, header `no-cache` e `X-Accel-Buffering: no`, chiusura solo dopo il `final`): `sync`, `step`, `content`, `reasoning`, `status`, `final`. Se il task non è in esecuzione, un solo evento `task` con il `TaskSummary`, poi la chiusura |
| `POST /v1/tasks/{id}/pause`, `/resume`, `/cancel` | 200 con il `TaskSummary`. **409** `{"detail": {"code": "task_finished"}}` su un task finito; **409** `not_paused` per `resume` su un task che non è in pausa |
| `TaskSummary` | `{"task_id", "thread_id", "request", "mode", "status", "status_reason", "cancel_requested", "provider", "created_at", "started_at", "finished_at", "steps_done", "current_step", "approvals"}`. `current_step` è il `summary` dell'ultimo `step` `start` non chiuso, oppure null. `approvals` (W18): le richieste di approvazione del task in ordine, `{"request_id", "message_id", "decision"}`, con `message_id` il messaggio che la porta nella conversazione e `decision` `approved`, `denied`, `expired`, `canceled` o null finché aspetta |

## Frontend

- **Scheda del task nella conversazione.** Un messaggio con `task` (la risposta immediata) mostra una scheda del task invece del solo testo:
  - richiesta, stato con colore e testo, passo in corso, numero di passi fatti;
  - pulsanti **Pausa**/**Riprendi** e **Annulla**, quest'ultimo con `ConfirmDialog`;
  - dettaglio espandibile dei passi, da `GET /v1/tasks/{id}`.

  Mentre il task è attivo la scheda segue `GET /v1/tasks/{id}/stream`, oppure interroga ogni 3 s se lo stream non è disponibile.
- **Fine del task.** Quando la scheda vede uno stato finale, la conversazione rilegge la cronologia: il messaggio con il risultato compare sotto, al suo posto in ordine di tempo.
- **Pannello "Attività".** Un pulsante nell'intestazione con il numero di task attivi (`GET /v1/tasks?status=active`, ogni 5 s finché ce n'è almeno uno, e all'apertura della vista) apre un pannello con i task attivi e quelli finiti di recente. Ogni voce porta alla sua conversazione (`/c/<thread_id>`) e ha gli stessi pulsanti della scheda.
- **Regole della UI:**
  - testi in italiano;
  - stati da una mappa unica, come `utils/runLabels.ts` per le run;
  - focus visibile, `can-hover:` per i controlli che compaiono al passaggio, contrasto con i token del tema;
  - funziona a 320 px;
  - nessun `confirm()` o `alert()` nativo.
