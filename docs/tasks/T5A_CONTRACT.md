# T5a — L'esecutore esterno: contratto

**Data:** 30 novembre 2026. Passo T5a di [T5_DESIGN.md](T5_DESIGN.md#6-ordine-di-costruzione), sopra T1–T3 e il runner (R1).
**Stato:** costruito e verificato dal vivo il 1° dicembre 2026 (merge `54e4274` e `0ef2d5c`, correzioni fino a `2caf7de`): esito nella [sezione 11](#11-esito-della-verifica-1122026).

Un task può essere eseguito da **Claude Code, agy o Grok** sulla macchina del workspace, con gli abbonamenti dell'utente, attraverso il runner (`runner/`, [T5_DESIGN 3](T5_DESIGN.md#3-il-runner)). Il task segue il job: stato, passi, note, annullamento, risultato con diff e test, ritorno indietro (il ramo si elimina).

## 1. Il runner: due letture in più

Le aggiunge l'orchestratore prima dei worker. Entrambe con il token (`X-Runner-Token`).

| Endpoint | Risposta |
| :--- | :--- |
| `GET /info` | `{"clis": ["claude", "agy", "grok"], "limits": {"max_parallel_total", "max_parallel_per_cli", "max_jobs_per_day_per_cli", "max_minutes_per_job"}, "jobs_today": {"claude": 0, ...}}`. `clis`: quelle con un wrapper configurato. `limits`: i tetti della macchina |
| `GET /repos` | `{"repos": [{"path": "progetti/agent-projects", "branch": "main", "kind": "own"}, ...]}`, dal `workspace.toml` della radice del workspace: tipi `own`, `tooling`, `team`, `work`, mai `clone`; sotto `work/` solo i repository in `allow_work`; solo cartelle presenti con `.git`. In ordine di percorso |

### 1.1 Da dove parte un job (T7.0)

Il checkout sulla macchina del runner può essere vecchio di settimane. Per questo, prima di creare la worktree, il runner legge il remoto.

- `git fetch --prune origin`, sotto il lock del repository, con un timeout di 60 s. Nessuna richiesta di credenziali.
- Il checkout non si tocca: niente `pull`, niente `merge`. Il ramo estratto, i rami locali e i file restano com'erano.
- Senza `base_ref` il job parte da `origin/<ramo dichiarato in workspace.toml>`. Se quel ramo non c'è, parte da `origin/<ramo di default del remoto>`. Senza remoto parte da `HEAD`. Un ramo dichiarato che esiste solo in locale si usa com'è.
- Con `base_ref` uguale al nome di un ramo, la versione di `origin` vince su quella locale. Un ramo solo locale, un tag e un commit si usano come sono.
- Se il ramo locale ha commit che il remoto non ha, il job parte dal remoto. I commit rimasti fuori si contano.
- Se il `fetch` fallisce, il job gira con quello che c'è. Il runner registra l'evento `fetch_failed` (`reason`, senza credenziali).

L'evento `worktree` e il job (`GET /jobs/{id}`) hanno in più:

| Campo | Cosa |
| :--- | :--- |
| `base_used` | Il riferimento usato, per esempio `origin/dev` |
| `base_sha` | Il commit |
| `base_date` | La data del commit (ISO 8601) |
| `fetched` | `false` se il `fetch` è fallito |
| `fetch_error` | Il motivo, o `null` |
| `left_out` | I commit locali rimasti fuori |

I job di prima hanno questi campi a `null`: si leggono come allora.

## 2. Le impostazioni: sezione `executors`

Modulo `app/executors/config.py`, aggiunto a `SECTION_MODULES`. Si leggono e si cambiano con le route generiche (`GET`/`PATCH /v1/settings/executors`, `POST /v1/settings/executors/reset`). Tutto vale subito.

| Campo | Tipo e limiti | Default | `.env` |
| :--- | :--- | :--- | :--- |
| `enabled` | sì/no | `false` | `EXECUTORS_ENABLED` |
| `runner_url` | URL `http(s)://...` senza percorso, o vuoto | `""` | `EXECUTORS_RUNNER_URL` |
| `claude`, `agy`, `grok` | sì/no: la CLI si può usare | `true` | — |
| `max_parallel_total` | intero 1–4 | 2 | — |
| `max_parallel_per_cli` | intero 1–3 | 1 | — |
| `max_jobs_per_day_per_cli` | intero 1–100 | 10 | — |
| `max_minutes_per_job` | intero 5–240 | 45 | — |
| credenziale `runner_token` | testo, almeno 16 caratteri | — | `EXECUTORS_RUNNER_TOKEN` |

- **`status`** della sezione: `{"runner": {"reachable": bool, "error": str | null, "clis": [...], "limits": {...}, "jobs_today": {...}}}` da `GET /info` (timeout 3 s). Senza URL o token: `reachable: false` e il motivo in `error`. I limiti del runner sono il tetto vero: la UI li mostra accanto ai campi.
- **Pronto** vuol dire: `enabled`, `runner_url` e `runner_token` impostati.

## 3. I dati

- **`tasks.db`**: tre colonne nuove in `tasks`, aggiunte con `ALTER TABLE` se mancano: `executor TEXT` (`claude` | `agy` | `grok`, `NULL` per i task del nostro loop), `repo TEXT`, `job_id TEXT`.
- **`TaskSummary`** ha in più:
  - `executor: "claude" | "agy" | "grok" | null`;
  - `repo: string | null`;
  - `external: null | {"job_id", "branch", "diff_stat", "changed_paths": [...], "commit", "tests": null | {"command": [...], "exit_code", "timed_out"}, "seconds", "branch_deleted"}`. È `null` finché il runner non ha dato un job; i campi del risultato sono `null` finché il job non è finito.
- **Nomi per l'utente**: `claude` → "Claude Code", `agy` → "agy (Gemini)", `grok` → "Grok". Una costante nel backend (`CLI_NAMES`) e una nel frontend.

## 4. La destinazione dei dati

- `flows.executor_destination(cli)` → `Destination(f"executor:{cli}", "executor", Label.INTERNAL)`. Il livello `internal` è la decisione 4 di T5_DESIGN, in una costante (`EXECUTOR_CLEARANCE`).
- Il brief è un'uscita di dati: prima di inviarlo si controlla `can_flow(tag, executor_destination(cli))`. Un segreto non esce mai.

## 5. Come nasce un task esterno

### 5.1 Dalla Web UI: `POST /v1/tasks/external`

Corpo `{"thread_id": str | null, "cli": str, "repo": str, "request": str (1–8000), "allow_exit": bool = false}`.

- `thread_id` null: il backend crea una conversazione nuova, con titolo `"<Nome CLI>: <primi 60 caratteri della richiesta>"`.
- Salva nella conversazione il messaggio dell'utente `"[<Nome CLI> · <repo>] <richiesta>"`, con il `task_id` e l'etichetta del messaggio (`agent_runner._input_tag`, come una nota).
- Crea il task: `mode: "act"`, `provider: null`, `executor`, `repo`, il tag del messaggio. Poi `schedule()`.
- Risposta **201** con il `TaskSummary`.

| Errore | Quando |
| :--- | :--- |
| 409 `executors_disabled` | La sezione non è pronta (2) |
| 422 `unknown_cli` / 422 `cli_disabled` | CLI sconosciuta, o spenta nelle impostazioni |
| 422 `unknown_repo` | Il repository non è in `GET /repos` del runner |
| 502 `runner_unreachable` | Il runner non risponde (controllo del repository) |
| 429 `daily_limit` | Già `max_jobs_per_day_per_cli` task di quella CLI creati oggi (giorno locale del servizio) |
| 409 `flow_denied` | Il tag non può andare a `executor:<cli>` e `allow_exit` è falso. `detail`: `{"code", "message", "label", "destination", "can_override"}`; `can_override` è falso per un segreto, e allora anche `allow_exit: true` riceve 409 |

`allow_exit: true` è la conferma dell'utente che ha visto l'avviso: il task parte e l'evento `exit_confirmed` del task registra etichetta e destinazione.

### 5.2 Dalla conversazione: il tool `start_external_task`

- Registry nuovo `executors` (`app/registry/executors_tool.py`), aggiunto agli `allowed_registries` delle due modalità che hanno `email` (act). Non nelle modalità senza azioni.
- Argomenti: `cli` (enum delle tre), `repo` (string), `request` (string: il brief completo, che il modello scrive con il contesto della conversazione).
- È un tool che agisce (non di sola lettura): in modalità normale chiede l'approvazione, come gli altri.
- `_TOOL_FLOWS["start_external_task"] = ToolFlow(Label.INTERNAL, exit="executor")`. `destination_for_tool` con `exit == "executor"` restituisce `executor_destination(args["cli"])`: il controllo delle uscite del registry vale così anche qui.
- Crea il task come 5.1, con la stessa validazione e gli stessi codici d'errore restituiti come `{"error": ...}`. La conversazione è il `context_thread_id` se il tool gira dentro un task, altrimenti il `thread_id`. Il tag è quello della chiamata (`flows.current_call_tag()`). Non salva un messaggio dell'utente.
- Risultato: `{"task_id", "status", "message": "Ho affidato il lavoro a <Nome CLI> su <repo>: ti scrivo qui quando ha finito."}`.

## 6. L'esecuzione

### 6.1 Lo scheduler

Un task esterno non occupa i posti del locale né del cloud. Parte se i task esterni attivi sono meno di `max_parallel_total` e quelli della stessa CLI meno di `max_parallel_per_cli`. Gli altri restano `submitted`, in ordine di creazione.

### 6.2 Il lavoratore

È un lavoratore diverso da quello del grafo, nello stesso `TaskManager` e con la stessa `StreamSession` sulla chiave `task:<id>`. Non chiama nessun modello.

1. **Il brief.** La richiesta, con le note arrivate mentre era in coda (`NOTE_IN_REQUEST`), più:

   ```
   Repository: <repo>. Lavori in una worktree, su un ramo solo tuo: il runner fa il commit e riporta il diff.
   Alla fine scrivi un rapporto breve: cosa hai cambiato, cosa hai verificato, cosa non hai potuto fare.
   ```

2. **Il controllo dell'uscita** (4) sul tag del task, salvo se l'evento `exit_confirmed` c'è già. Se non passa, il task finisce `failed` con il motivo.
3. **L'invio.** `POST /jobs` con `minutes = max_minutes_per_job`. Salva `job_id` e manda un passo "Inviato a <Nome CLI>".
4. **Il follow.** `GET /jobs/{id}` ogni `POLL_SECONDS` (3, modificabile nei test). Gli eventi nuovi del runner diventano passi con `sess.put({"type": "step", "phase": "start" | "end", "index", "tool": <cli>, "summary", "ok"})`: così li registra `on_step` come quelli del grafo.

   | Evento del runner | Passo |
   | :--- | :--- |
   | `worktree` | "Worktree pronta sul ramo agent/<id>. Parte da origin/dev, commit abc1234 del 24/12/2026." Poi gli avvisi, se ci sono. Senza i campi di 1.1 resta solo la prima frase, senza punto |
   | `invocation` | start: "<Nome CLI> al lavoro" ("... riprende con la nota" se `kind` è una nota) |
   | `invocation_end` | end: "Finito in <s> s", `ok` se `exit_code == 0` |
   | `tests` | start: "Test: <comando>" |
   | `tests_end` | end: "Test passati" / "Test falliti (codice N)" / "Test oltre il tempo" |

   Un errore di rete con il runner non chiude il task: riprova al giro dopo. Dopo 5 minuti senza risposta il task finisce `failed` ("runner irraggiungibile").
5. **Le note.** `add_note` su un task esterno con il job avviato inoltra subito la nota a `POST /jobs/{id}/notes` e la segna letta. Prima che il job parta, resta nel registro ed entra nel brief.
6. **La pausa.** Non c'è: `pause` su un task esterno risponde 409 `not_pausable`.
7. **L'annullamento.** `cancel` chiama `POST /jobs/{id}/cancel` (anche il lavoratore lo fa, se vede la sessione fermata). Il lavoratore aspetta lo stato finale del job (al massimo 60 s), poi `_end_canceled`.
8. **La fine.**
   - **Job `completed`**: un messaggio dell'agente nella conversazione, con `task_id`:

     ```
     **<Nome CLI>** ha finito su `<repo>` in <durata>.

     <rapporto>

     **Modifiche** sul ramo `agent/<id>`, non pubblicato:
     <diff_stat in un blocco di codice>
     **Test:** passati | falliti (codice N) | oltre il tempo | non eseguiti
     ```

     Dopo la prima riga il messaggio dice da dove è partito il lavoro ("Parte da ..., commit ... del ...") e ripete gli avvisi (1.1):

     - "Attenzione: il runner non ha potuto aggiornare il repository dal remoto, il codice può essere vecchio (<motivo>)."
     - "Attenzione: N commit locali non sono sul remoto e sono rimasti fuori."

     Senza modifiche, al posto della sezione: "Nessun file cambiato." L'etichetta del messaggio è `join(tag del task, tag_of(INTERNAL, "agente esterno", untrusted=True))`. Poi le note non lette, come oggi, e la notifica al canale.
   - **Job `failed`**: `_end_with_error` con il `reason` del runner.
   - **Job `canceled`**: `_end_canceled`.
9. **L'effetto.** Un job con `commit` e file cambiati registra un evento `effect`: `{"tool": "start_external_task", "args": {"job_id"}, "summary": "Ramo agent/<id> in <repo> (<n> file)", "inverse": {"tool": "external_delete_branch", "args": {"job_id"}}, "reversible": true, "note": ""}`.
   - Il ritorno indietro (T3) lo annulla con il tool interno `external_delete_branch`, che il modello non vede (come `calendar_restore_event`). Chiama `DELETE /jobs/{id}/branch`; un 404 vale "non trovato", cioè già annullato. `ToolFlow(Label.INTERNAL)`, senza uscita.
10. **Il riavvio** (`recover`). Un task esterno `working` con `job_id` riprende a seguire il job, perché il job continua sul runner; senza `job_id` finisce `failed` come oggi.

## 7. Le letture per la Web UI

| Endpoint | Risposta |
| :--- | :--- |
| `GET /v1/executors` | `{"ready": bool, "clis": [{"id", "name", "enabled", "available", "running", "today"}], "limits": {i 4 limiti effettivi}, "runner": {"reachable", "error"}}`. `available`: il runner ha il wrapper. Con la sezione non pronta: `ready: false` e niente chiamate al runner |
| `GET /v1/executors/repos` | `{"repos": [...]}` come il runner. 409 `executors_disabled`, 502 `runner_unreachable` |

## 8. La Web UI

- **Impostazioni, scheda nuova "Task".**
  - Sezione `tasks`: `enabled` ("Affida i lavori lunghi a un task") e `cloud_parallel` ("Task insieme sui provider cloud").
  - Scheda "Agenti esterni" (sezione `executors`): `enabled`, `runner_url`, il token come le credenziali di Telegram (scritto, mai mostrato), le tre CLI, i quattro limiti, e lo stato del runner (raggiungibile, CLI disponibili, tetti della macchina, job di oggi).
  - Stesso stile e stesso comportamento delle schede esistenti (salvataggio, ripristino, errori).
- **Pannello dei task.**
  - Pulsante "Nuovo lavoro esterno", visibile se `GET /v1/executors` dice `ready`. Apre un modulo con: agente (le CLI `enabled` e `available`), repository (da `GET /v1/executors/repos`, con ricerca), richiesta. L'invio usa `thread_id` della conversazione aperta, se c'è.
  - **409 `flow_denied`** con `can_override`: conferma con il messaggio, poi si reinvia con `allow_exit: true`. Senza `can_override`: solo il messaggio.
  - **Gli altri errori**: messaggio in italiano accanto al modulo.
- **La riga di un task esterno.**
  - Etichetta con il nome della CLI e il repository.
  - Quando c'è `external`: il ramo, il `diff_stat` (richiudibile), l'esito dei test.
  - Niente pulsante di pausa.
  - Il ritorno indietro si chiama "Elimina il ramo", con la conferma di T3.
- Testo italiano; a 1280 e 390 px senza scorrimento orizzontale.

## 9. Fuori da T5a

- Pubblicare il ramo (T5b).
- I progetti (T4) e il push di `agent-projects`.
- Le approvazioni delle CLI (`--permission-prompt-tool`).
- La scelta dell'esecutore dal testo senza il tool.

## 10. Verifica (orchestratore)

- Gate: `make test`, `make lint`, `npm run build` e i test del frontend.
- Dal vivo, sull'installazione:
  - un job vero di Claude Code su `agent-projects`, lanciato dalla Web UI e uno dalla conversazione (tool, con approvazione);
  - una nota a metà lavoro;
  - un annullamento;
  - il ritorno indietro che elimina il ramo;
  - Web UI a 1280 e 390 px.

## 11. Esito della verifica (1/12/2026)

- **Gate:** backend 1640 test, runner 44, frontend 921; lint e build puliti. Gli stessi 1640 passano nel container di test dell'installazione.
- **Dalla Web UI (API `POST /v1/tasks/external`):** Claude Code su `agent-projects`, finito in 19 s. Il messaggio finale ha il rapporto, il diff stat e la riga dei test. Una nota mandata subito dopo l'avvio è arrivata al job: seconda invocazione, e la funzione chiesta è nel commit.
- **Annullamento:** un job di Grok annullato a metà. Il task e il job sono `canceled` e sulla macchina del runner non resta nessun processo. La pausa risponde 409.
- **Ritorno indietro:** il ramo del primo job è eliminato sul runner, e il task ha `branch_deleted` e `revert_done`.
- **Dalla conversazione:** il modello locale ha scelto `start_external_task` con argomenti giusti. Sono arrivate due approvazioni, entrambe come previsto:
  - quella dell'azione;
  - quella dell'uscita dei dati, perché la conversazione era `private` per un fatto della memoria richiamato e `executor:*` ammette `internal`.
  Dopo le due approvazioni il job è finito in 9 s e il risultato è arrivato nella stessa conversazione.
- **Web UI a 1280 e 390 px:**
  - la scheda Task mostra lo stato del runner, le CLI e i limiti;
  - il token è un campo password vuoto;
  - il pannello Attività ha le righe esterne con ramo, diff e "Elimina il ramo";
  - il modulo carica i repository del runner;
  - axe dà 0 violazioni nel pannello e nel modulo.
- **Corretto durante la verifica:**
  - il motivo dell'approvazione del tool (prima diceva "stato dell'infrastruttura");
  - il diff stat, che perdeva il rientro della prima riga;
  - le etichette dei pulsanti "Ripristina il .env";
  - il modulo, che non sceglie più un repository a caso: la prima volta si sceglie, poi ricorda l'ultimo;
  - la riga di un task esterno annullato, che ora dice "Ramo eliminato il".
- **Resta aperto:**
  - axe segnala `label-content-name-mismatch` sul pulsante "torna al .env" dei campi di impostazione: è il componente condiviso, ed è uguale nelle altre schede;
  - nella conversazione il risultato di un job molto breve può arrivare prima della risposta del modello che l'ha affidato.
