# T4a — I progetti: contratto

**Data:** 1° dicembre 2026. Passo T4a di [T5_DESIGN.md](T5_DESIGN.md#6-ordine-di-costruzione) e [TASKS_DESIGN 5.7](TASKS_DESIGN.md#57-i-progetti), sopra T5a ([T5A_CONTRACT.md](T5A_CONTRACT.md)).
**Stato:** costruito e verificato dal vivo il 1° dicembre 2026 (merge `743d780`, `2b4d751`, `e77175c`, correzioni fino a `c8ede43`): esito nella [sezione 10](#10-esito-della-verifica-1122026).

Un **progetto** è un lavoro lungo con un obiettivo, un contesto e un piano.
- **Il contesto** è una cartella di file di testo, `<slug>/`, nel repository dei progetti del runner. Gli agenti esterni la leggono, l'utente la apre dal PC, e ogni modifica è un commit con push.
- **Lo stato** (fase, repository di codice collegato, task) sta nel database dell'agente.

T4a costruisce la cartella, i file attraverso il runner, le fasi, i tool dell'agente e la sezione "Progetti" della Web UI. Restano fuori il grafo dei task con le dipendenze e le fasi che avanzano da sole: sono T4b (punto 9).

Le scelte di questo contratto:
1. Il runner fa push **solo** nel repository dei progetti, che si configura sulla macchina. Il codice non ha un modo per fare push altrove.
2. I file sono solo testo, con percorsi stretti: niente nascosti, niente `..`, niente link simbolici, una lista di estensioni.
3. La fase `approved` la dà solo l'utente, dalla Web UI. Il tool dell'agente non può impostare `approved`, `running` e `done`.
4. **La cartella è una destinazione di dati** `projects`, con livello `internal` come `executor:*` (decisione 4 di T5_DESIGN).
   - Scriverci passa dal controllo delle uscite.
   - Leggere dà dati `internal` marcati non attendibili, perché i file possono averli scritti gli agenti esterni.

---

## 1. Il runner (R2)

### 1.1 Configurazione

Nuove chiavi in `config.toml`:

| Chiave | Default | Regola |
| :--- | :--- | :--- |
| `projects_repo` | assente | Percorso relativo a `workspace_root`. Deve essere la radice di un repository git, dentro `workspace_root` e non sotto `work/`. Senza di essa le route `/projects` rispondono `404 projects_disabled` |
| `projects_branch` | `"main"` | Il ramo su cui si fanno commit e push. Il checkout del repository deve stare su questo ramo: se no, ogni scrittura risponde `409 projects_wrong_branch` |
| `projects_push` | `true` | Con `false` si fa il commit senza push. Serve ai test e a una macchina senza rete |

Il limite di dimensione `projects_max_file_kib` va in `[limits]`, con default 512.

`GET /info` aggiunge `"projects_repo": "<percorso>" | null`.

### 1.2 Regole dei nomi

- **slug:** `^[a-z0-9][a-z0-9-]{1,62}$`.
- **Percorso di un file:**
  - relativo alla cartella del progetto;
  - da 1 a 6 segmenti, separati da `/`;
  - ogni segmento è `^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$`, quindi niente segmenti che cominciano con `.`, e niente `..`;
  - estensione fra `.md .txt .json .yaml .yml .toml .csv`;
  - il percorso risolto resta dentro `<projects_repo>/<slug>/`;
  - nessun componente esistente è un link simbolico.
  - Un percorso che viola una regola dà `422 bad_path`.
- **Contenuto:** testo UTF-8 senza byte NUL, al massimo `projects_max_file_kib`. Un contenuto che non rispetta questo dà `422 bad_content`, un file troppo grande `413 too_large`.
- **AGENTS.md:** un file chiamato `AGENTS.md` (in qualsiasi cartella) non si scrive da qui, e dà `422 bad_path`. È la stessa regola dei job (`touches_agents_md`).

### 1.3 Route (tutte con `X-Runner-Token`)

| Route | Risposta |
| :--- | :--- |
| `GET /projects` | `{"repo": "<projects_repo>", "projects": [{"slug", "title", "updated_at", "files"}]}`. `title` è la prima riga `# ` di `README.md`, oppure lo slug. `updated_at` è la data dell'ultimo commit che tocca la cartella (ISO), `files` il numero di file. Sono ordinati per `updated_at`, i più recenti prima |
| `POST /projects` `{"slug", "title", "goal"}` | `201 {"slug", "commit", "pushed", "push_error"}`. Crea `README.md` (`# {title}\n\n{goal}\n`), `brief.md` (`# Brief\n`) e `plan.md` (`# Piano\n`), con un solo commit `project {slug}: create`. Errori: `409 project_exists`, `422 bad_slug`; `title` va da 1 a 200 caratteri e `goal` da 0 a 20.000 |
| `GET /projects/{slug}/files` | `{"slug", "files": [{"path", "size", "etag"}]}`, ricorsivo, ordinato per percorso, senza i file che non rispettano 1.2. Se il progetto non esiste dà `404 project_not_found` |
| `GET /projects/{slug}/files/{path:path}` | `{"path", "content", "size", "etag"}`. Errori: `404 file_not_found`, `422 bad_path` |
| `PUT /projects/{slug}/files/{path:path}` `{"content", "message"?, "etag"?}` | `200 {"path", "etag", "commit", "created", "pushed", "push_error"}` |

Dettagli della `PUT`:
- **Concorrenza:** se `etag` è dato e il file è cambiato (o non esiste più) risponde `409 conflict`, con l'`etag` attuale nel `detail`. `"etag": null` vuol dire "il file non deve esistere" (`409 conflict` se esiste).
- **Commit:** il messaggio è `project {slug}: {message o "update {path}"}`, e il commit contiene solo quel file.
- **File invariato:** se il contenuto è identico non fa nessun commit, e risponde con `"commit": null`.

`etag` è lo sha256 esadecimale del contenuto in byte.

### 1.4 Git

- **Lock:** ogni operazione del repository dei progetti prende `runner.lock(projects_repo)`, lo stesso dei job che aprono una worktree lì.
- **Prima di scrivere:** `git pull --ff-only origin <branch>`, con un timeout di 20 s.
  - Se il pull fallisce per la rete si va avanti, e il motivo finisce nel log.
  - Se il ramo non può avanzare in fast-forward risponde `409 projects_diverged`: lo sistema una persona.
- **Il commit** usa `git add -- <file>` e `git commit -m <msg> -- <file>`, con l'identità git configurata nel repository.
- **Il push:** `git push origin <branch>`, con un timeout di 30 s, in una sola funzione (`push_projects`) che conosce solo `projects_repo`.
  - Un push che fallisce non annulla il commit: dà `"pushed": false` con il motivo, e la scrittura successiva prova di nuovo.
  - Un job in quel repository resta com'era: il suo ramo `agent/<id>` non va in push (T5b).
- **Mai** `--force`, mai `reset`, mai checkout di altri rami nel checkout principale.

### 1.5 Test

Ogni test usa un repository temporaneo con un remoto `--bare` locale:
- regole dei nomi: slug, percorsi, link simbolici, `AGENTS.md`, estensioni;
- creazione e `project_exists`;
- lettura, scrittura, `etag` e conflitto;
- contenuto identico senza commit;
- il push arriva al remoto bare;
- un push che fallisce dà `pushed: false` e il commit resta;
- `projects_disabled`, `projects_wrong_branch`, `projects_diverged`;
- il lock condiviso con i job;
- `/info` con `projects_repo`.

## 2. L'agente: dati

**Tabella `projects`** in `tasks.db`:

| Colonna | Tipo |
| :--- | :--- |
| `slug` | TEXT PRIMARY KEY |
| `title` | TEXT |
| `phase` | TEXT |
| `code_repo` | TEXT NULL |
| `code_branch` | TEXT NULL |
| `created_at` | TEXT |
| `updated_at` | TEXT |

**Tabella `project_events`**: `id`, `slug`, `ts`, `type`, `data` JSON. I tipi sono:
- `created`;
- `phase`, con `{from, to, by}`, dove `by` vale `user` o `agent`;
- `file`, con `{path, commit, by}`;
- `linked`, con `{code_repo, code_branch}`.

**Colonna `project`** (TEXT NULL) in `tasks`. `TaskSummary` ha in più `project`.

**Le fasi**, nell'ordine: `draft`, `research`, `context`, `plan`, `approved`, `running`, `verify`, `done`. Le etichette italiane sono Bozza, Ricerca, Contesto, Piano, Approvato, In esecuzione, Verifica, Fatto.
- **Dalla Web UI** si va a qualsiasi fase.
- **Il tool dell'agente** va solo in `draft`, `research`, `context`, `plan` e `verify`.
- `approved` si raggiunge solo da `POST /v1/projects/{slug}/approve`, che la Web UI chiama dopo una conferma.

**`ProjectSummary`:** `{slug, title, phase, code_repo, code_branch, created_at, updated_at, tasks: {total, active}}`.

## 3. L'agente: la destinazione

`flows.projects_destination()` restituisce `Destination("projects:files", "projects", PROJECTS_CLEARANCE)`, con `PROJECTS_CLEARANCE = Label.INTERNAL`.

| Tool | ToolFlow |
| :--- | :--- |
| `project_write_file`, `project_create` | `ToolFlow(Label.INTERNAL, exit="projects")` |
| `project_list`, `project_read` | `ToolFlow(Label.INTERNAL, untrusted=True)` |
| `project_set_phase` | `ToolFlow(Label.PUBLIC)` |
| `project_restore_file` | `ToolFlow(Label.INTERNAL, note="interno: solo il ritorno indietro")` |

`destination_for_tool` con `exit == "projects"` restituisce `projects_destination()`.

Dalla Web UI, scrivere un file o creare un progetto passa dallo stesso controllo di `POST /v1/tasks/external`:
- **Etichetta:** si usa `_input_tag`, unito al rilevatore di segreti.
- **Segreto:** dà `409 flow_denied` con `can_override: false`.
- **Sopra `internal`:** dà `409 flow_denied` con `can_override: true`, oppure passa con `allow_exit: true`, e allora si registra `exit_confirmed` negli eventi del progetto.

## 4. L'agente: API (`/v1/projects`, con la chiave API)

**Quando non sono disponibili:**
- `409 projects_unavailable` se la sezione `executors` non è pronta, o se il runner non ha `projects_repo` (lo si legge da `/info`);
- `502 runner_unreachable` se il runner non risponde.

| Route | Comportamento |
| :--- | :--- |
| `GET /v1/projects` | `{"available": bool, "reason": str|null, "projects": [ProjectSummary]}`. Le righe vengono dal database. Una cartella del runner che il database non conosce si importa come `draft`, con il titolo del runner. Con `available` falso le righe ci sono lo stesso, e i file no |
| `POST /v1/projects` `{"title", "slug"?, "goal", "code_repo"?, "code_branch"?, "allow_exit"?}` | `201 ProjectSummary`. Lo slug si ricava dal titolo se manca: minuscole, accenti tolti, tutto il resto diventa `-`, al massimo 40 caratteri. `code_repo` deve essere fra quelli di `GET /v1/executors/repos` (`422 unknown_repo`). Se lo slug c'è già: `409 project_exists` |
| `GET /v1/projects/{slug}` | `{...ProjectSummary, "files": [...] | null, "files_error": str|null, "tasks": [TaskSummary], "events": [...ultimi 50]}` |
| `PATCH /v1/projects/{slug}` `{"title"?, "phase"?, "code_repo"?, "code_branch"?}` | La Web UI, con `by: user`. Con `phase: "approved"` risponde `422 use_approve` |
| `POST /v1/projects/{slug}/approve` | Porta la fase ad `approved` da qualsiasi fase precedente ad `approved`. Se è già `approved` o oltre risponde `409 already_approved` |
| `GET /v1/projects/{slug}/files/{path:path}` | Il file dal runner |
| `PUT /v1/projects/{slug}/files/{path:path}` `{"content", "etag"?, "allow_exit"?}` | Dalla Web UI, con il controllo del punto 3. Gli errori del runner passano con lo stesso status e lo stesso `code` |

Gli errori hanno la forma `{"detail": {"code", "message", ...}}`, con i messaggi in italiano, come in T5a.

## 5. L'agente: tool (registry `projects`)

Il registry è nelle modalità che hanno `executors` (act, plan). `project_list` e `project_read` vanno anche in `ask`.

| Tool | Argomenti | Note |
| :--- | :--- | :--- |
| `project_list` | — | Le righe. È in `VIEW_TOOLS` |
| `project_read` | `slug`, `path`? | Senza `path` dà lo stato, i file, i task e gli ultimi eventi; con `path` il contenuto. È in `VIEW_TOOLS` |
| `project_create` | `title`, `goal`, `code_repo`?, `code_branch`? | Chiede l'approvazione in modalità normale |
| `project_write_file` | `slug`, `path`, `content`, `message`? | Chiede l'approvazione. È reversibile: lo snapshot legge il contenuto di prima, e l'inversa è `project_restore_file` con quel contenuto. Un file nuovo non ha inversa e si annulla a mano |
| `project_set_phase` | `slug`, `phase` | Solo le fasi ammesse all'agente; le altre danno `{"error", "code": "phase_needs_user"}`. Chiede l'approvazione |
| `project_restore_file` | `slug`, `path`, `content` | Interno, solo per il ritorno indietro dei task |

Le categorie sono `projects.read`, `projects.write` e `projects.phase`.

Il motivo dell'approvazione in `policy.py` è chiaro, per esempio "Scrive `<path>` nel progetto `<slug>` (commit e push nel repository dei progetti)".

## 6. Task esterni in un progetto

- **Il parametro `project`.** `POST /v1/tasks/external` e il tool `start_external_task` hanno in più `project` (uno slug, facoltativo). Il progetto deve esistere (`422 unknown_project`), e il task salva `project`.
- **Il brief.** Al footer si aggiunge: `Progetto: {slug}. Il contesto è nella cartella {projects_repo}/{slug}/ del workspace: leggi README.md, brief.md e plan.md prima di cominciare.` `projects_repo` viene da `/info`.
- **I file del task.** Il lavoratore scrive nel progetto, attraverso il runner, ma non con i tool:
  - `tasks/<task_id>/brief.md`, con il brief mandato, quando il job viene creato;
  - `tasks/<task_id>/report.md`, con il messaggio finale, quando il task finisce in qualsiasi modo.

  Un errore qui finisce nel log e non fa fallire il task. Queste scritture non hanno un controllo delle uscite proprio: il brief è già passato dal controllo verso `executor:*`, che ha lo stesso livello.
- **Il repository di lavoro.** Se il task non indica `repo` e il progetto ha `code_repo`, la Web UI lo propone. Il backend non lo sceglie da solo: `repo` resta obbligatorio.

## 7. La Web UI

- **La vista.** Una vista nuova, `projects`, con lo slug di percorso `progetti`: `/progetti` è l'elenco, `/progetti/<slug>` il progetto. Nella navigazione si chiama "Progetti".
- **Elenco:**
  - una scheda per progetto, con titolo, fase (badge), repository di codice e data;
  - il pulsante "Nuovo progetto" apre un modulo con titolo, slug (proposto dal titolo, modificabile), obiettivo e repository di codice facoltativo (dall'elenco del runner);
  - `flow_denied` si gestisce come in `ExternalTaskForm`.
- **Non disponibile:** un messaggio che rimanda a Impostazioni › Task. Le righe già nel database restano visibili.
- **Progetto:**
  - **Intestazione:** titolo modificabile in linea e repository collegato.
  - **Fasi:** una barra con le 8 fasi, la corrente evidenziata, e i pulsanti "Fase precedente" e "Fase successiva". Quando la successiva è `approved` il pulsante si chiama "Approva il piano", chiede conferma e chiama `/approve`.
  - **File:** un elenco ad albero piatto. Il file aperto si legge in Markdown. "Modifica" apre una textarea con "Salva", che manda l'`etag`. Un `409 conflict` dice "Il file è cambiato nel frattempo: ricarica" e non perde il testo scritto. "Nuovo file" chiede un percorso che rispetti 1.2, controllato prima di inviare. `pushed: false` mostra un avviso discreto: "Salvato, push non riuscito: riprovo alla prossima scrittura".
  - **Task:** le righe del pannello Attività, riusate con il loro componente, e "Nuovo lavoro esterno". Il modulo è `ExternalTaskForm` con il progetto preimpostato, e come repository propone `code_repo` del progetto o, se manca, il repository dei progetti.
  - **Eventi:** gli ultimi eventi in una lista compatta.
- **Layout:** a 390 px gli elenchi e il file si dispongono uno sotto l'altro, senza scorrimento orizzontale. axe a 0. Tutti i testi in italiano.

## 8. Verifica (orchestratore)

- **Gate:** `make test`, `make lint`, `npm run build`, e i test del runner.
- **Dal vivo:**
  - il runner sulla macchina del workspace, con `projects_repo` configurato;
  - creare un progetto dalla Web UI, e verificare il commit e il push su GitHub;
  - modificare `brief.md` dalla Web UI, compreso un conflitto;
  - un lavoro esterno nel progetto che scrive `tasks/<id>/brief.md` e `report.md`;
  - dalla chat, `project_read` e `project_write_file` con approvazione, poi il ritorno indietro del task che ripristina il file;
  - le fasi fino ad "Approva il piano";
  - la Web UI a 1280 e 390 px.

## 9. Fuori da T4a (T4b e oltre)

- **Fasi automatiche:** la ricerca con task `ask` per ogni domanda aperta, il piano che genera i task con `depends_on`, e lo scheduler che li avvia per dipendenza.
- **Task locali nel progetto:** con la cartella come contesto, che leggono i file dal runner.
- **Le richieste da altri canali:** "a che punto è il progetto?" e le notifiche.
- **Cancellare** file o progetti.
- **Pubblicare** i rami dei job (T5b).

## 10. Esito della verifica (1/12/2026)

- **Gate:** backend 1720 test, runner 172, frontend 1047. Lint e build sono puliti.
- **Creazione:** un progetto creato dall'API della Web UI. Il commit di `README.md`, `brief.md` e `plan.md`, con autore `agent-runner`, è arrivato su GitHub: il ramo remoto coincide con quello locale.
- **Modifica e conflitto:** `brief.md` modificato con l'`etag` giusto (commit e push). Una seconda scrittura con l'`etag` vecchio ha dato `409 conflict` con l'`etag` attuale.
- **Fasi:**
  - `PATCH` a `plan` funziona;
  - `PATCH` ad `approved` dà `422 use_approve`;
  - `/approve` porta ad `approved`;
  - un secondo `/approve` dà `409 already_approved`.
- **Lavoro esterno nel progetto:**
  - Claude Code ha letto il README del progetto, come chiede il footer del brief, e ha scritto la nota sul ramo del job.
  - `tasks/<id>/brief.md` e `report.md` sono comparsi nella cartella del progetto.
- **Dalla conversazione:**
  - Un turno act è diventato un task, che ha usato `project_read` e poi `project_write_file`.
  - Il task ha chiesto due approvazioni:
    - quella dell'azione, con il motivo chiaro e l'avviso che il testo veniva da `project_read`, non attendibile;
    - quella dell'uscita dei dati, perché la conversazione era `private` per un episodio della memoria.
  - Il ritorno indietro del task ha riportato `plan.md` al contenuto di prima con `project_restore_file`.
- **Web UI a 1280 e 390 px:** elenco, pagina del progetto e file aperto in Markdown. axe 0 e nessuno scorrimento orizzontale.
- **Corretto durante la verifica:**
  - **L'identità dei commit.** La macchina del runner non aveva un'identità git: i commit dei progetti ora usano quella fissa del runner, come i job.
  - **Gli errori del runner.** Un errore suo con un codice (`commit_failed`) arrivava come `runner_unreachable`, e ora mantiene il codice.
  - **Un test di T1** che dipendeva dai tempi: `test_the_stream_of_a_running_task_starts_with_a_sync`.
  - **Il repository proposto.** Senza un repository di codice, la Web UI propone il repository dei progetti, che `GET /v1/projects` ora restituisce come `repo`.
- **Resta aperto, per T4b:**
  - un task locale nato da una conversazione non è collegato al progetto che usa;
  - dalla Web UI la fase si può portare a `running` o `done` senza passare da `approved`: lo scheduler di T4b dovrà richiedere l'approvazione;
  - progetti e file non si cancellano.
