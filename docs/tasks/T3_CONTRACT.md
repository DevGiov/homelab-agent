# T3 — Effetti e ritorno indietro: contratto

**Data:** 30 novembre 2026. Passo T3 di [TASKS_DESIGN.md](TASKS_DESIGN.md#55-precisare-fermare-annullare-tornare-indietro), sopra T1 e T2.

## 1. Effetti

- **Effetto.** Ogni chiamata a un tool che modifica qualcosa, fatta da un task (agent loop o piano) e riuscita, diventa un **effetto**: un evento `effect` del task con `{"tool", "args", "summary", "inverse": {"tool", "args"} | null, "reversible": bool, "note"}`.
  - `inverse` è calcolata subito, mentre si esegue: dagli argomenti, dal risultato e, dove serve, dallo stato di prima.
  - `summary` è come quello dei passi: al massimo 160 caratteri, controllato per la Web UI.
- **Lo stato di prima.** Per i tool che cambiano o cancellano, il registry legge lo stato di prima **prima** di eseguire, con una funzione dichiarata dal tool, `snapshot(args)`. Per il calendario è l'evento intero (`calendar_db.get_event`).
- **Dichiarazioni.** Un solo posto, accanto alle dichiarazioni di rollback di oggi (`agent/tool_catalog.py`): per ogni tool, `reversible` più una funzione `inverse(args, result, before) -> list[{"tool", "args"}]`.
  - Le dichiarazioni di Proxmox già presenti diventano di questo tipo, senza cambiare cosa fanno.
  - Il piano (`execution_log.py`) usa le stesse dichiarazioni per il suo rollback.

| Tool | Inversa |
| :--- | :--- |
| `calendar_create_event`, evento singolo | `calendar_delete_event` con l'uid creato |
| `calendar_create_event`, lotto | Un `calendar_delete_event` per ogni evento **creato**. Gli eventi riconosciuti come duplicati (`duplicate: true`) esistevano già e non si toccano |
| `calendar_update_event` | `calendar_update_event` con i campi di prima: titolo, inizio, fine, luogo, descrizione, categoria, stato |
| `calendar_delete_event` | Ricreare l'evento di prima con lo stesso uid. Tool interno `calendar_restore_event`, non esposto al modello: lo usa solo il ritorno indietro |
| `trip_to_calendar` | `calendar_delete_event` se l'evento è nuovo, `calendar_update_event` con i campi di prima se c'era già |
| Tool di sola lettura | Nessun effetto |
| Tool che modificano senza dichiarazione (MCP non dichiarati, codice, ...) | Effetto con `reversible: false` e la nota "da annullare a mano" |

## 2. Tornare indietro

- `POST /v1/tasks/{id}/revert`, solo su un task finito (`completed`, `failed`, `canceled`).
  - **Risposte di errore:** **409** `task_active` se il task non è finito, **409** `already_reverted` se lo è già stato, **409** `nothing_to_revert` se non ha effetti reversibili.
  - **Esecuzione:** risponde subito 202 con il `TaskSummary` ed esegue in background, con un lavoratore come un task.
- **Ordine.** Le inverse si eseguono dall'ultima alla prima e passano dal registry (guardrail, impostazioni dei tool, controllo delle uscite, audit), con il task marcato `Annulla: <richiesta>`.
  - Un'inversa che chiederebbe una conferma non si esegue: la richiesta si chiude, come per il rollback dei piani ([ISS-43](../status/02-ISSUES.md#iss-43)), e l'effetto finisce tra quelli "da annullare a mano".
  - Un'inversa che trova l'oggetto già sparito ("non trovato") conta come annullata.
- **Esito.**
  - Eventi `revert` del task, uno per effetto: `{"tool", "ok", "error"}`.
  - Un messaggio dell'agente nella conversazione di partenza, con `task_id`: "Ho annullato quello che il task aveva fatto:" con l'elenco degli annullati, poi "Da sistemare a mano:" con gli altri, se ce ne sono.
  - Se il task è nato da un canale, la stessa notifica arriva anche lì.
- **Stato.** Il task resta nel suo stato finale; `TaskSummary` ha in più `reverted_at` e `effects: {"total", "reversible"}`.

### 2.1 Come è stato costruito (30/11/2026)

- **La conferma dell'utente vale come approvazione delle inverse.** Così com'era scritto, in modalità normale il ritorno indietro del calendario non annullava nulla: `calendar_delete_event` chiede conferma, e un'inversa che chiede conferma finiva "da annullare a mano".
  - Ora le inverse girano con le conferme dei guardrail già date, perché l'utente ha chiesto il ritorno indietro e lo ha confermato vedendo l'elenco delle modifiche: nella Web UI, e su Telegram se il livello del task lo permette.
  - **Restano attivi:** i tool bloccati nelle impostazioni e le approvazioni per le uscite di dati, che nessuna modalità salta. Un'inversa fermata da uno dei due finisce "da annullare a mano".
  - Le inverse le calcola il codice dagli effetti registrati, non il modello.
  - **Il rollback automatico dei piani non cambia.** Lo chiede il codice e non l'utente, quindi un'inversa che chiede conferma resta da annullare a mano.
- **`reverted_at` e `revert_done`.** `reverted_at` si scrive quando il ritorno indietro parte, e blocca un secondo clic; `revert_done` dice quando è finito (evento `revert_done`). La Web UI segue il task fino a `revert_done`.
- **Le dichiarazioni** sono in `agent/tool_catalog.py` (`REVERSALS`), usate dal ritorno indietro e dal rollback dei piani.
- **Lo stato di prima e l'effetto** li registra `ToolRegistryManager.execute_tool`, solo dentro un task.

## 3. Interfaccia

- **Web UI.** Nella scheda di un task finito con almeno un effetto reversibile c'è il pulsante **"Annulla quello che ha fatto"**, con `ConfirmDialog`: "Annullo le N modifiche del task? Quelle senza un'inversa restano: te le elenco.". Gli effetti compaiono nell'elenco dei passi come "Modifica: <summary>", con l'indicazione "annullabile" o "da annullare a mano".
- **Telegram.** La notifica di fine task con effetti reversibili ha il pulsante **Annulla le modifiche**, con la stessa conferma in due tocchi di "Annulla" e `callback_data` `task:revert:<task_id>` / `task:revert_yes:<task_id>`.

## 4. Fuori da T3

- Il riconoscimento di "annulla quello che hai fatto" scritto in chat (punto 2 di TASKS_DESIGN 5.5).
- **Inverse per altri tool interni:** automazioni, memoria, knowledge base. Si aggiungono con lo stesso schema quando servono.
- **Il ritorno indietro dei turni fuori dai task**, cioè i turni sincroni e gli step delle automazioni.
