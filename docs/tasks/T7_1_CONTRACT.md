# T7.1, T7.2, T7.5 — Il lavoro che passa di mano: contratto

**Data:** 25 dicembre 2026. Passi T7.1, T7.2 e T7.5 di [T7_DESIGN.md](T7_DESIGN.md), sopra T4a, T5a e T5b. L'area protetta ha un contratto suo: [T7_4_CONTRACT.md](T7_4_CONTRACT.md).
**Stato:** costruito il 25 dicembre 2026 e provato con un [giro intero](#6-verifica) PC → server → PC.

Un progetto ha una **scheda** e un **ramo**. Li lascio dal PC, li continua un agente sul server, li riprendo dal PC.

## 1. Le decisioni dell'utente (25/12/2026)

1. Tra le macchine passa **git**: rami e schede. Nessuna cartella condivisa.
2. Il server pubblica **solo rami `agent/*`**, e solo quando l'utente lo autorizza. Fanno eccezione i repository in un elenco di **repository approvati**: lì il ramo si pubblica da solo. Mai il ramo principale, mai `--force`.
3. L'agente **non avvia da solo** un agente di programmazione: lo propone, e l'utente avvia. Vale già: `start_external_task` è in una classe bloccata (`external_agent`), che nessun revisore automatico approva. Un test lo deve tenere fermo.
4. OpenCode usa il modello locale e può ricevere dati `private`.

## 2. Il runner

### 2.1 Le CLI sono configurazione

La tabella `[wrappers]` sparisce. Ogni CLI è una tabella `[clis.<id>]`; l'id è `^[a-z][a-z0-9-]{0,30}$`.

```toml
[clis.claude]
name = "Claude Code"
wrapper = "/path/to/workspace/scripts/claude-delegate"
output = "json"       # json: stdout è un oggetto con `result` e `session_id`; text (default): stdout è il rapporto
resume = true         # accetta --session-id e --resume; una nota può interrompere il lavoro
```

| Chiave | Tipo, default | Cosa |
| :--- | :--- | :--- |
| `name` | testo, obbligatorio | Il nome per l'utente (1–40 caratteri) |
| `wrapper` | percorso, obbligatorio | L'eseguibile |
| `output` | `text` \| `json`, `text` | Come si legge lo stdout |
| `resume` | sì/no, `false` | Vedi sopra. Senza, una nota aspetta la fine e riparte con il brief |
| `sandbox` | sì/no, `false` | Il lavoro gira nell'area protetta, e la CLI può eseguire comandi ([T7_4](T7_4_CONTRACT.md)) |
| `local` | sì/no, `false` | Il modello è in casa. Vuole `sandbox = true` |
| `paths` | lista di percorsi, `[]` | Cartelle in sola lettura da mostrare nell'area protetta (il binario della CLI) |

Dove il codice guarda `cli == "claude"` guarda ora `output` e `resume` della CLI. `--allow-work` resta com'è, e non si passa a una CLI con `sandbox`.

`GET /info`: `clis` diventa una lista di oggetti `{"id", "name", "commands", "resume", "local", "available"}`, in ordine di configurazione. `commands` è `sandbox`; `available` è falso se il wrapper non è eseguibile.

### 2.2 I job

`POST /jobs` accetta in più:

| Campo | Cosa |
| :--- | :--- |
| `project` | Lo slug di un progetto, o assente. 422 `project_not_found` se la cartella non c'è. Serve all'area protetta, che ne mostra la cartella in sola lettura |
| `offline` | sì/no, `false`. Nell'area protetta, niente rete tranne il modello. Per una CLI senza `sandbox`: 422 `offline_unsupported` |
| `model` | Il modello, o assente. Solo per una CLI `local` (422 `model_unsupported`); 422 `unknown_model` o `model_not_usable`, 503 `models_unavailable` ([T7_4](T7_4_CONTRACT.md#41-quale-modello-28122026)) |

Tutti e tre compaiono nel riepilogo del job; `model` è quello usato, scelto dal runner all'avvio se il job non lo chiede.

`GET /models`: `{"models": [{"name", "context", "loaded", "configured"}], "default", "in_use"}`, i modelli che un job di una CLI `local` può chiedere, i caricati per primi.

### 2.3 I rami di un repository

`GET /branches?repo=<percorso>`: `{"repo", "default", "fetched", "fetch_error", "branches": [{"name", "sha", "date", "subject", "ahead", "behind"}]}`.

- Prima un `fetch` come per un job (T5A 1.1), sotto il lock del repository. Se fallisce risponde con ciò che c'è e `fetched: false`.
- Solo i rami di `origin` che cominciano per `wip/` o `agent/`, i più recenti prima, al massimo 50. `ahead` e `behind` rispetto a `default` (il ramo dichiarato in `workspace.toml`, o quello di default del remoto).
- Il repository si controlla come in `POST /jobs`: stessi codici d'errore.

### 2.4 Eliminare un progetto

`DELETE /projects/{slug}`: toglie la cartella con un commit e un push, con le stesse regole delle scritture (lock, `pull --ff-only`, ramo giusto). Risponde `{"slug", "commit", "pushed", "push_error"}`; 404 `project_not_found`. La storia di git conserva i file.

## 3. Il backend

### 3.1 Le CLI

- `CLIS` e `CLI_NAMES` spariscono. L'elenco viene dal runner (`/info`), con una copia nel database per quando il runner non risponde e per i nomi dei task vecchi. Un modulo solo lo dà a tutti: `app/executors/clis.py`.
- Le impostazioni `claude`, `agy`, `grok` diventano un campo solo: `disabled_clis` (lista di id, default `[]`). I valori di prima si convertono una volta.
- Il tool `start_external_task`, il piano di un progetto e i nomi nei messaggi leggono l'elenco. Con il runner spento il tool accetta gli id della copia.

### 3.2 Dove possono andare i dati

- `executor_destination(cli)`: `private` se la CLI è `local`, altrimenti `internal`. `secret` non esce mai. Una CLI sconosciuta vale `internal`.
- Un lavoro con etichetta sopra `internal` si manda con `offline: true`.
- **I file del progetto stanno su un remoto**: brief, rapporto e scheda si scrivono solo se l'etichetta può andare a `projects:files`. Altrimenti il file non si scrive, e la scheda riceve solo la riga di storia senza contenuto ("lavoro privato: l'esito è nella conversazione").

### 3.3 Avviare un lavoro

`POST /v1/tasks/external` accetta in più:

| Campo | Cosa |
| :--- | :--- |
| `base_ref` | Il ramo da cui partire, o assente. 422 `bad_base_ref` dal runner |
| `publish` | sì/no: l'autorizzazione dell'utente a pubblicare il ramo alla fine |
| `model` | Il modello di una CLI `local`, o assente: lo sceglie il runner ([T7_4](T7_4_CONTRACT.md#41-quale-modello-28122026)) |

- `tasks` ha le colonne nuove `base_ref`, `publish`, `model` (quello chiesto).
- `model` per una CLI non `local`: 422 `model_unsupported`; un nome oltre 200 caratteri o con caratteri di controllo: 422 `bad_model`. Che il modello ci sia lo dice il runner: un nome che non ha fa fallire il task con il suo motivo. Il tool `start_external_task` non lo sceglie.
- Il modello usato è in `external.model` del `TaskSummary`, nel messaggio finale («con il modello `…`») e nella riga di storia della scheda.
- `GET /v1/executors/models`: l'elenco del runner più `reason`. Non è mai un errore: con il runner spento o senza server dei modelli l'elenco è vuoto e `reason` dice perché.
- Di `base_ref` qui si controlla solo la forma. Un ramo che non esiste fa fallire il task con il motivo del runner.
- **Pubblicazione alla fine.** Il lavoratore pubblica il ramo da solo se c'è un commit, l'etichetta del task non supera `internal`, e una di queste è vera: `publish`, oppure il repository è fra gli approvati. Usa la stessa strada di `POST /v1/tasks/{id}/publish`. Se fallisce il task resta `completed` e il messaggio lo dice.
- **Mai da solo se il ramo cambia i file della CI** (`.github/` e simili): il sito li eseguirebbe con i segreti del repository. Il messaggio lo dice, e lo pubblica l'utente.
- Il messaggio finale dice «pubblicato» con il collegamento al confronto, oppure «non pubblicato».
- Impostazione nuova `approved_repos` (lista di percorsi, default `[]`): ognuno deve essere fra quelli del runner quando si salva.
- Il tool `start_external_task` accetta `base_ref`, non `publish`.
- **Doppio lavoro.** Se c'è già un task esterno attivo sullo stesso repository e sullo stesso `base_ref`, o sullo stesso progetto: 409 `already_working` con `can_override: true`. Si conferma con `allow_double: true`.

`GET /v1/executors/branches?repo=`: come il runner.

### 3.4 La scheda

Un file `scheda.md` nella cartella del progetto, nel repository dei progetti: privato, e già letto e scritto da qui. **Mai nel repository di codice**, che può essere pubblico.

```markdown
---
repo: progetti/esempio
branch: wip/studio/notifiche
holder: studio
since: 2026-12-25T05:10:00+01:00
updated: 2026-12-25T05:10:00+01:00
updated_by: studio
---
# Titolo del progetto

## Obiettivo

## Stato

## Prossimi passi

## Decisioni

## Verifica

## Trappole

## Storia
- 2026-12-25 05:10, studio: lasciato su wip/studio/notifiche (abc1234).
```

- `holder` è il nome della macchina che ha il lavoro in mano, `server` per un agente, vuoto se è libero.
- La testata è `chiave: valore`, una per riga: niente YAML. Chiavi sconosciute e sezioni sconosciute si conservano. Una scheda senza testata si legge lo stesso.
- `app/projects/card.py`: `parse(text) -> Card`, `render(card) -> str`, e funzioni pure per ogni cambio. `parse` e `render` sono inversi su una scheda scritta da `render`.

| Quando | Cosa cambia |
| :--- | :--- |
| Il progetto non ha una scheda e serve | Nasce dal titolo, dall'obiettivo di `brief.md` e dal repository collegato |
| Parte un lavoro del progetto | `holder: server`, `since`; una riga di storia |
| Finisce | `holder` vuoto; `branch` è `agent/<id>` se c'è un commit; «Stato» e «Prossimi passi» presi dal rapporto, se ci sono; le decisioni del rapporto si aggiungono; una riga di storia con esito, commit e test |
| Fallisce o si annulla | `holder` vuoto; il ramo resta quello di prima; una riga di storia |

Le scritture usano l'`etag`: con un conflitto si rilegge e si riprova, fino a 3 volte. Un errore va nel log e non fa fallire il lavoro.

**Il brief** di un lavoro di un progetto contiene la scheda intera. Chiede che il rapporto finisca con le sezioni `## Stato`, `## Prossimi passi`, `## Decisioni`.

### 3.5 I progetti

- `GET /v1/projects/{slug}` ha in più `card`: `null`, oppure `{"holder", "since", "branch", "repo", "updated", "updated_by", "text"}`.
- `POST /v1/projects/{slug}/continue` con `{"cli", "request"?, "base_ref"?, "publish"?, "allow_exit"?, "allow_double"?, "model"?}`: un lavoro esterno sul `code_repo` del progetto, nella conversazione del progetto. Senza `request`: «Continua dai prossimi passi della scheda.» Senza `base_ref`: il ramo della scheda se il runner lo trova, altrimenti il ramo collegato. 201 con il `TaskSummary`; 409 `no_code_repo`; gli altri errori come 3.3.
- `DELETE /v1/projects/{slug}`: 409 `items_running` con lavori o task attivi. Elimina la cartella dal runner, poi il progetto, il piano e gli eventi. I task e la conversazione restano, senza progetto. Se il runner non risponde non si elimina niente (502).

### 3.6 Telegram

- `/projects`: i progetti non finiti (al massimo 8), un pulsante per ciascuno.
- Il pulsante apre lo stato: fase, chi ha il lavoro, ramo, le prime righe di «Stato» e «Prossimi passi». Sotto, un pulsante «Continua con <nome>» per ogni CLI attiva e disponibile. Premerlo avvia il lavoro come 3.5, senza altre conferme.
- `flow_denied`, `already_working` e gli altri rifiuti si dicono con il loro motivo e il collegamento alla Web UI.
- Valgono le regole di oggi per l'etichetta di ciò che si manda su Telegram.

## 4. La Web UI

- **Impostazioni › Task.** Un interruttore per ogni CLI del runner, con il nome, «esegue comandi» e «modello locale». Sotto, «Repository approvati»: l'elenco dei repository del runner con una casella, e una frase che dice cosa comporta.
- **Modello.** In «Nuovo lavoro esterno» e in «Continua con un agente», solo per una CLI `local`: «Quello caricato adesso (nome)», o «Quello predefinito (nome)» se non è caricato, poi l'elenco con il contesto («128K»). Se il modello scelto non è quello in uso: «Caricarlo scarica quello in uso: circa un minuto.»
- **Nuovo lavoro esterno.** Le CLI dall'elenco. In più «Parti da» (il ramo dichiarato, o uno dei rami di 3.3) e la casella «Pubblica il ramo alla fine», che per un repository approvato è una frase: «Si pubblica da solo: il repository è fra quelli approvati».
- **Pagina del progetto.**
  - In alto, chi ha il lavoro e il ramo, e il pulsante **«Continua con un agente»**: apre una finestra già compilata (ultima CLI usata, richiesta, ramo), e un secondo tocco avvia.
  - Scheda nuova «Scheda»: il testo della scheda, modificabile come gli altri file. Se non c'è: «Crea la scheda».
  - I rami `wip/` e `agent/` del repository collegato, con data e differenza dal ramo principale; da ognuno si continua.
  - «Elimina il progetto», con una conferma che dice cosa sparisce e cosa resta.
- `already_working`: conferma, poi `allow_double: true`.
- Testo italiano; a 1280 e 360 px senza scorrimento orizzontale; axe 0 violazioni.

## 5. Dal PC

`tools/handover.py`, un file solo, Python 3.11 e nessuna dipendenza. Legge e scrive la scheda con lo stesso formato di 3.4.

| Comando | Cosa fa |
| :--- | :--- |
| `status` | I progetti con una scheda: chi li ha, da quando, su quale ramo |
| `leave <slug> [-m testo] [--next testo] [--yes]` | Mostra i file cambiati e chiede conferma. Crea o usa il ramo `wip/<macchina>/<slug>`, fa il commit, pubblica. Aggiorna la scheda (`holder` vuoto, ramo, stato, prossimi passi, storia) e pubblica anche quella |
| `take <slug>` | Aggiorna, porta il checkout sul ramo della scheda, scrive `holder: <macchina>`. Si ferma se la copia di lavoro ha modifiche |

- La radice del workspace viene da `--workspace` o `HANDOVER_WORKSPACE`; il repository dei progetti da `--projects-repo` o `HANDOVER_PROJECTS_REPO`; il nome della macchina da `--machine`, `HANDOVER_MACHINE` o l'hostname.
- I tre comandi aggiornano le schede prima di cercare il progetto: può essere nato altrove. Se il remoto non risponde, `status` mostra la copia locale e lo dice; gli altri due si fermano.
- Una scheda che nasce da `leave` prende l'obiettivo da `brief.md`, o dal README se il brief è vuoto.
- Mai `--force`, mai un commit sul ramo principale, mai `reset`. Se il ramo remoto è andato avanti si ferma e lo dice.
- `leave` si ferma se fra i file nuovi c'è un nome da segreto (`.env`, `*.pem`, `*.key`, `id_*`): si aggiunge a `.gitignore` o si toglie.
- Se `holder` è un'altra macchina, `take` e `leave` lo dicono e chiedono conferma.

## 6. Verifica (orchestratore)

- **Gate:** suite del backend, del runner e della Web UI, lint, build.
- **Dal vivo (25/12/2026),** su questo repository e con un lavoro vero: sul PC i test, sul server il codice (agy, senza comandi).
  - `leave` con tre test che falliscono; «Continua» parte dal ramo lasciato e legge la scheda; 79 secondi dopo il codice c'è e la scheda ha stato, passi e storia. Il ramo resta sul server.
  - `take` prima della pubblicazione si rifiuta; dopo «Pubblica il ramo» riprende il lavoro, e i test passano tutti.
  - Secondo giro con «Pubblica il ramo alla fine»: 33 secondi, ramo su origin. Un secondo lavoro sullo stesso ramo è rifiutato (`already_working`). Progetto eliminato.
  - **Trovati e corretti:** il runner aggiornava le schede solo prima di scrivere, quindi un lavoro partiva da una scheda vecchia (ora legge una copia di 30 secondi al massimo, e all'avvio sempre quella del remoto: `?fresh=true`); lo script del PC non vedeva un progetto appena nato; due rifiuti non dicevano come uscirne.
- **Provato solo dai test:** OpenCode sul server (là il modello locale non si raggiunge ancora), la pubblicazione da sola di un repository approvato (l'elenco lo riempie l'utente), i pulsanti di Telegram da un telefono.
