# T0 — Nessun messaggio perso: contratto

**Data:** 30 novembre 2026. Contratto tra backend e frontend per il passo T0 di [TASKS_DESIGN.md](TASKS_DESIGN.md#8-ordine-di-costruzione-proposto). Copre [ISS-41](../status/02-ISSUES.md#iss-41), [ISS-37](../status/02-ISSUES.md#iss-37) e [ISS-44](../status/02-ISSUES.md#iss-44).

## Comportamento

- Un messaggio mandato su un thread che ha un turno attivo **va in coda** e parte quando il turno in corso finisce. Con il messaggio si conservano le opzioni con cui è stato mandato (modalità, modello, provider, ricerca web, immagini, sicurezza, livello).
- **Il messaggio in coda non si salva nella conversazione finché il suo turno non parte**: così la cronologia resta in ordine (utente 1, agente 1, utente 2, agente 2), sia per chi la legge sia per il modello.
- **Nessun messaggio scavalca la coda.** Il passaggio da un turno finito al primo della coda avviene sotto il lock del thread: un messaggio che arriva in quel momento trova il turno nuovo già attivo e si mette in fondo.
- **Ogni percorso che esegue un turno su un thread chiude con la stessa funzione**, che avvia il prossimo della coda: il turno di `start_turn`, la ripresa dopo un'approvazione (`start_turn_resume`) e il turno sincrono (`run_agent_flow`).
- Le route sincrone (`/v1/invoke`, `/v1/act`, `/v1/plan`) su un thread occupato rispondono **409** `{"detail": {"code": "thread_busy"}}` invece di accodare.
- La coda sta **in memoria** e ha al massimo 5 messaggi per thread. Oltre, la risposta è **429** `{"detail": {"code": "queue_full"}}`. Con un riavvio del backend la coda si perde, insieme al turno in corso. Prima di riavviare si controlla che non ci siano turni né code: `GET /v1/threads` dice `is_active` e `queued`. La coda durevole arriva con i task (T1).
- **Stop** (`POST /v1/chat/stop`, `/stop` su Telegram) ferma solo il turno in corso: i messaggi in coda restano e partono. Lo stop su un turno già finito non salva nulla e risponde `{"stopped": false}` (ISS-37).

## API

| Cosa | Contratto |
| :--- | :--- |
| `POST /v1/invoke_stream` su un thread occupato | Risposta SSE con **un solo evento** `{"type": "queued", "thread_id", "queue_id", "position"}` (posizione da 1), poi lo stream si chiude |
| Evento `final` | Campo in più: `"queued_next": true` se un turno della coda parte subito dopo questo |
| `GET /v1/threads/{id}` | Campo in più: `"queued": [{"queue_id", "task", "created_at", "images": <numero>}]`, nell'ordine della coda |
| `GET /v1/threads` | Ogni thread ha in più `"queued": <numero>` |
| `DELETE /v1/threads/{id}/queue/{queue_id}` | Toglie un messaggio dalla coda: **204**. **404** `{"detail": {"code": "not_queued"}}` se non c'è più (già partito o tolto) |
| `POST /v1/chat/stop` | Su un turno attivo `{"stopped": true}`; altrimenti `{"stopped": false}` senza scrivere nella conversazione |
| `POST /v1/automations/runs/{id}/cancel` | Invariato. Il runner rilegge lo stato della run prima di scrivere `completed`: una run annullata durante l'ultimo step resta `cancelled` (ISS-44) |

## Backend: interfaccia interna

- `submit_turn(...)` in `api/agent_runner.py`, con gli stessi argomenti di `start_turn`. Restituisce un `Submission` con `session` (turno partito subito) **oppure** `queued` (un `QueuedTurn`).
- `QueuedTurn` ha `queue_id`, `position` e `wait_started(timeout) -> Optional[StreamSession]`. Quest'ultimo blocca fino alla partenza del turno; restituisce `None` se il messaggio è stato tolto dalla coda o se scade il timeout.
- `start_turn` resta la partenza vera di un turno, usata da `submit_turn` e da chi svuota la coda.
- **Telegram** (`channels/hub.py`): al posto di `BUSY_TEXT` usa `submit_turn`.
  - Se il messaggio è in coda risponde "In coda (n. N): rispondo appena finisce il turno in corso.".
  - Poi aspetta con `wait_started` (fino a 30 minuti) e consegna la risposta come per un turno normale.
  - `/stop` risponde "Fermato." oppure "Fermato. In coda restano N messaggi.".

## Frontend

- **Casella di testo e allegati restano attivi** mentre un turno lavora. Con del testo scritto compare "Invia" accanto a Pausa e Stop; Invio manda il messaggio, che va in coda.
- **Un messaggio in coda** compare sotto la conversazione come bolla dell'utente con la scritta "In coda" e un pulsante per toglierlo (`DELETE`, nome accessibile "Togli dalla coda"). Dopo una ricarica la Web UI rilegge le bolle da `queued` di `GET /v1/threads/{id}`.
- **Quando arriva `final` con `queued_next`**, la Web UI si ricollega al thread. Rilegge la cronologia e si aggancia al turno nuovo, riprovando per circa 3 s finché `is_active` non è vero. La bolla "In coda" diventa il messaggio normale salvato dal backend.
- **Rigenera e modifica** restano bloccati mentre un turno lavora o la coda non è vuota.
- **Automazioni:** pulsante "Annulla" per una run `running`, `paused` o `waiting_approval`, con la conferma (`ConfirmDialog`), che chiama `POST /v1/automations/runs/{id}/cancel` e aggiorna la vista (ISS-44).
