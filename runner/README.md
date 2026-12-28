# agent-runner

Un piccolo servizio HTTP che esegue **job delegati** sulla macchina del workspace: ogni job fa lavorare una CLI di coding (quelle [configurate](#le-cli), per esempio Claude Code, Antigravity/agy, Grok CLI) in una git worktree, attraverso i wrapper del workspace, e restituisce il rapporto della CLI, il diff e l'esito vero dei test. Per l'agente è l'esecutore `external` ([T5_DESIGN.md](../docs/tasks/T5_DESIGN.md#3-il-runner), passo R1).

Il runner non fa deploy e non fa push da solo di un job: lascia un ramo locale `agent/<job_id>`, che va sul remoto solo con `POST /jobs/{id}/publish`. L'unico push automatico è quello del repository dei progetti ([sotto](#i-progetti)).

## Come lavora un job

1. `POST /jobs` controlla il token, il repository, il comando di test, i limiti e il tetto giornaliero, poi mette il job in coda (`submitted`).
2. Quando i tetti di parallelismo lo permettono (FIFO per CLI: una CLI al suo tetto non blocca le altre), il job passa a `working`. Il runner aggiorna il repository dal remoto, sceglie il [commit di partenza](#da-dove-parte-un-job) e crea la worktree:
   `git worktree add -b agent/<job_id> <data_dir>/runs/<job_id> <commit di partenza>`.
3. Il runner lancia il wrapper della CLI con `--dir <worktree> --timeout <minuti>m` (più le opzioni che dipendono da `output` e `resume`, [sotto](#le-cli)), passa il brief sullo **stdin** (`-`), in un **gruppo di processi suo**. Ogni riga di stderr diventa un evento `output`; lo stdout è il rapporto.
4. Alla fine: `git add --all` nella worktree, `git diff --stat` e la patch rispetto al commit di base (patch troncata a 200 KB). Se il diff tocca un `AGENTS.md` (in qualunque cartella) il job è `failed` con il motivo, i test non girano e il ramo resta sul commit di base.
5. Se la richiesta ha un `test_command`, gira nella worktree come argv (mai una shell), con un timeout; il runner conserva codice d'uscita e coda dell'output (8 KB). Un test che fallisce non fa fallire il job: è l'esito che l'agente riporta.
6. **Il ramo porta le modifiche:** il runner fa un commit di quanto aveva messo in stage (prima dei test: i file creati dai test restano fuori) sul ramo `agent/<job_id>`, con l'autore fisso `agent-runner <agent-runner@localhost>`, senza hook e senza firma. La CLI non fa commit; il commit è del runner, perché la worktree viene rimossa e il ramo deve conservare il lavoro.
7. La worktree viene rimossa; il ramo resta. `DELETE /jobs/{id}/branch` lo cancella (l'inversa per T3).

Il risultato è `{report, session_id, diff_stat, patch, patch_truncated, changed_paths, tests, commit, seconds, invocations}`; ogni invocazione riporta durata, codice d'uscita e, dove la CLI lo dice, il consumo (`usage` del JSON di una CLI con `output = "json"`, la riga `GROK_USAGE` di grok-delegate).

### Da dove parte un job

Prima di scegliere, sotto il lock del repository: `git fetch --prune origin` (60 s al massimo, nessuna richiesta di credenziali). Il checkout non si tocca: niente `pull`, niente `merge`, i rami locali e i file restano com'erano.

| Richiesta | Parte da |
| :--- | :--- |
| Senza `base_ref` | `origin/<ramo dichiarato in workspace.toml>`; se non c'è, `origin/<ramo di default del remoto>`; senza remoto, `HEAD` |
| `base_ref` è un ramo | `origin/<ramo>`, anche se quello locale è indietro |
| Ramo solo locale, tag, commit | Così com'è |

- Se il ramo locale ha commit che il remoto non ha, il job parte comunque dal remoto e `left_out` li conta.
- Se il `fetch` fallisce il job parte da quello che c'è: evento `fetch_failed` con il motivo (senza credenziali), `fetched: false`.
- Il job e l'evento `worktree` portano `base_used` (il riferimento usato), `base_sha`, `base_date`, `fetched`, `fetch_error`, `left_out`. Per i job di prima questi campi sono `null`.

### Note

- **CLI con `resume = true`:** l'id della sessione lo sceglie il runner prima della prima invocazione (`--session-id`), quindi una nota ferma subito l'invocazione in corso, anche la prima (SIGINT al gruppo, SIGTERM dopo `stop_grace_seconds`), e la riprende con `--resume <session_id>` e la nota come prompt, nella stessa worktree. Una CLI con `output = "json"` che risponde con un altro `session_id` viene ripresa con quello.
- **Le altre CLI:** la nota si accoda; finita l'invocazione corrente ne parte una seconda con il prompt `Nota dell'utente arrivata durante il lavoro: <testo>`, seguito dal brief originale come contesto.
- Le note inviate mentre il job è ancora in coda si aggiungono al brief. Durante diff e test (`job_finishing`) e a job finito (`job_finished`) la risposta è 409.

### Annullare

`POST /jobs/{id}/cancel`: un job in coda passa subito a `canceled`; uno in lavoro riceve SIGINT al gruppo di processi, SIGTERM dopo `stop_grace_seconds`, SIGKILL dopo altrettanti. Lo stato diventa `canceled` e il diff parziale viene comunque riportato (e messo sul ramo).

### Riavvio

All'avvio i job rimasti `working` diventano `failed` con il motivo "interrotto dal riavvio" (la worktree viene rimossa, il ramo resta); i job `submitted` ripartono nell'ordine in cui erano arrivati. La configurazione si legge solo all'avvio: un job in coda di una CLI che non c'è più diventa `failed` con il motivo, e quelli finiti si leggono come prima.

## Configurazione

Un file TOML: il percorso è in `AGENT_RUNNER_CONFIG`, altrimenti `~/.config/agent-runner/config.toml`. L'esempio commentato è [`config.example.toml`](config.example.toml).

| Chiave | Significato |
| :--- | :--- |
| `workspace_root` | Radice del workspace. I repository delle richieste sono percorsi relativi a questa cartella |
| `data_dir` | Database SQLite (`runner.sqlite3`) e worktree dei job (`runs/<job_id>`) |
| `token_file` | File con il token condiviso, almeno 16 caratteri |
| `host`, `port` | Indirizzo d'ascolto, default `127.0.0.1:8095` |
| `[clis.<id>]` | Le CLI, una tabella ciascuna, almeno una ([sotto](#le-cli)) |
| `[limits]` | Tetti: `max_parallel_total` (2), `max_parallel_per_cli` (1), `max_jobs_per_day_per_cli` (10, giorno locale della macchina), `max_minutes_per_job` (45), `stop_grace_seconds` (10), `test_timeout_seconds` (900), `projects_max_file_kib` (512) |
| `projects_repo`, `projects_branch`, `projects_push` | Il repository dei progetti ([sotto](#i-progetti)): percorso relativo a `workspace_root` (radice di un repository git, non sotto `work/`), ramo (default `main`), push sì/no (default sì). Senza `projects_repo` le route `/projects` rispondono 404 `projects_disabled` |
| `allow_work` | Repository sotto `work/` autorizzati; per gli altri `work/` è rifiutato |
| `[test_commands]` | Per repository, i comandi di test ammessi come argv |

I tetti sono rigidi: una richiesta può chiedere meno minuti, mai di più. I limiti che l'utente cambia dalla Web UI dell'agente stanno sotto questi.

### Le CLI

L'`id` della tabella (`^[a-z][a-z0-9-]{0,30}$`) è il `cli` delle richieste; `GET /info` le elenca nell'ordine del file. La vecchia tabella `[wrappers]` è rifiutata all'avvio.

| Chiave | Tipo, default | Cosa |
| :--- | :--- | :--- |
| `name` | testo, obbligatorio | Il nome per l'utente (da 1 a 40 caratteri) |
| `wrapper` | percorso assoluto, obbligatorio | L'eseguibile (nel workspace: `scripts/claude-delegate`, `scripts/agy-call`, `scripts/grok-delegate`) |
| `output` | `text` o `json`, `text` | Come si legge lo stdout. `json`: un oggetto con `result` e `session_id`, e al wrapper si passa `--json`. `text`: lo stdout è il rapporto |
| `resume` | sì/no, `false` | Il wrapper accetta `--session-id` e `--resume`, e una nota può interrompere il lavoro ([sopra](#note)) |
| `sandbox` | sì/no, `false` | Il lavoro gira nell'area protetta e la CLI può eseguire comandi ([T7_4_CONTRACT](../docs/tasks/T7_4_CONTRACT.md)). A un wrapper così non si passa `--allow-work` |
| `local` | sì/no, `false` | Il modello è in casa. Vuole `sandbox = true` |
| `paths` | percorsi assoluti, `[]` | Cartelle in sola lettura da mostrare nell'area protetta (per esempio il binario della CLI) |

### L'area protetta

I comandi di una CLI con `sandbox = true`, e i comandi di test di tutte, girano in un'area chiusa ([T7_4_CONTRACT](../docs/tasks/T7_4_CONTRACT.md)): niente home, niente rete, niente altri repository. Servono `bubblewrap` e `systemd-run --user`; se l'area non si apre il runner non parte e dice perché.

| Tabella | Chiave | Default | Significato |
| :--- | :--- | :--- | :--- |
| `[sandbox]` | `memory_mib`, `max_processes` | 2048, 512 | Tetti di ogni comando |
| | `domains` | PyPI, npm | Host da cui si scaricano pacchetti: nomi completi, porta 443 |
| | `paths` | `[]` | Cartelle di programmi, in sola lettura e nel `PATH`, per tutti (per esempio Node o uv fuori da `/usr`) |
| `[model]` | `url`, `name` | – | Il modello delle CLI con `local = true`: l'indirizzo fino a `/v1`, e il nome da usare quando non se ne [sceglie un altro](#il-modello-di-un-job) |
| | `context`, `max_output` | –, 32000 | I limiti che la CLI conosce. `context` vale per il modello `name`, se il server non ne dichiara uno; `max_output` non supera mai un quarto del contesto del modello usato |
| | `follow_loaded`, `min_context` | `true`, 32768 | [Il modello di un job](#il-modello-di-un-job) |

#### Il modello di un job

Un server come llama-swap tiene caricato un modello grande alla volta: un job che ne chiede un altro scarica quello che qualcuno sta usando. All'inizio di un job di una CLI con `local = true` il runner sceglie, una volta sola:

1. quello chiesto dal job (`model` di `POST /jobs`);
2. altrimenti, con `follow_loaded`, quello che il server ha caricato adesso (`GET <radice>/running` di llama-swap, radice = `url` senza `/v1`; stato `ready` o `starting`), se è adatto: è in `GET <url>/models`, il suo contesto si conosce ed è di almeno `min_context`, e non è un modello di servizio che resta accanto agli altri (`meta.llamaswap.watchdog.persistent`, o con una scheda sua, `watchdog.gpu`) né uno che il server inoltra ad altri (`peer`: non compare mai nell'elenco). Fra più adatti, `name`; altrimenti uno `ready` prima di uno `starting`;
3. altrimenti `name`. È anche il caso di un server senza `/running`, o che non risponde in 3 secondi.

Il contesto è `context_length` o `context_window` della voce in `/models`; se manca e il modello è caricato, si legge dal comando con cui è partito (`cmd` di `/running`: `-c`, diviso per `-np`); altrimenti vale `context` per il modello `name`, e `min_context` per un altro chiesto dal job. Il nome scelto è nel campo `model` del job, passa all'area (`MODEL_NAME`, `MODEL_CONTEXT`, `MODEL_MAX_OUTPUT`) e il passaggio verso il modello lo scrive in ogni richiesta. Un job ripreso da una nota tiene il suo.

**OpenCode** gira con `wrappers/opencode-run`:

```toml
[clis.opencode]
name = "OpenCode"
wrapper = "<RUNNER_CHECKOUT>/runner/wrappers/opencode-run"
output = "json"
resume = true
sandbox = true
local = true
paths = ["/opt/opencode/bin"]
```

Un job si ferma anche se il disco scende sotto 1 GB, e fallisce se le modifiche pesano più di 100 MB: di solito sono file scaricati che mancano in `.gitignore`. In `data_dir`: `areas/<job_id>` vive quanto il job, `cache/` tiene i pacchetti scaricati, per repository (un job `offline` non la usa).

## API

Tutte le rotte tranne `/health` vogliono il token nell'header `X-Runner-Token` (confronto a tempo costante; altrimenti 401). Gli errori hanno la forma `{"detail": {"code": "...", "message": "..."}}`.

| Rotta | Funzione |
| :--- | :--- |
| `GET /health` | `{ok, version}`, senza token |
| `GET /info` | `{clis: [{id, name, commands, resume, local, available}], limits, jobs_today, projects_repo}`. `commands` è `sandbox`; `available` è `false` se il wrapper non è un file eseguibile |
| `GET /repos` | `{repos: [{path, branch, kind}]}` da `workspace.toml`: mai i `clone`, sotto `work/` solo quelli in `allow_work` |
| `GET /branches?repo=` | I [rami di lavoro](#i-rami-di-lavoro) di un repository |
| `GET /models` | I modelli che un job di una CLI con `local` può chiedere: `{models: [{name, context, loaded, configured}], default, in_use}`, i caricati per primi. `default` è quello di un job senza `model` adesso, `in_use` il modello grande caricato (o `null`). Senza `[model]` l'elenco è vuoto; 503 `models_unavailable` se il server non risponde |
| `POST /jobs` | `{cli, repo, brief, base_ref?, test_command?, limits?: {minutes}, project?, offline?, model?}` → 202 `{job_id, status}` |
| `GET /jobs?status=` | Elenco dei job (i più recenti prima) |
| `GET /jobs/{id}` | Riepilogo, brief, risultato, note ed eventi |
| `GET /jobs/{id}/stream` | Eventi SSE (`id:` è l'id dell'evento; `Last-Event-ID` riprende da lì). Alla fine un evento `job` con il riepilogo, poi la chiusura; un job già finito manda solo quello |
| `POST /jobs/{id}/notes` | `{text}` → 202 `{note_id, mode}` (`interrupt` o `queued`); 409 `job_finished` / `job_finishing` |
| `POST /jobs/{id}/cancel` | 202; 409 `job_finished` |
| `POST /jobs/{id}/publish` | Push del solo ramo `agent/<id>` su `origin`, mai forzato → `{job_id, branch, remote, compare_url, published_at}`; 409 `job_running` / `nothing_to_publish` / `no_remote` / `publish_rejected`, 404 `branch_not_found`, 502 `publish_failed` |
| `DELETE /jobs/{id}/branch` | Cancella il ramo `agent/<id>` di un job finito, anche quello remoto se era pubblicato; 409 `job_running`, 404 `branch_not_found` |

Controlli di `POST /jobs`:

- `repo` deve risolversi (link simbolici compresi) **dentro** `workspace_root`, non coincidere con la radice ed essere la radice di un repository git: altrimenti 422 `repo_outside_root` / `repo_not_git`.
- Un repository sotto `work/` non elencato in `allow_work` riceve 403 `work_not_allowed`; uno elencato fa passare al wrapper `--allow-work`.
- `test_command` deve essere identico a uno dei comandi configurati per quel repository (422 `test_command_not_allowed`).
- `base_ref` deve essere un ramo (locale o di `origin`), un tag o un commit del repository; se non si trova, il runner fa un `fetch` e ricontrolla (422 `bad_base_ref`); `limits.minutes` oltre il tetto dà 422 `limit_too_high`; una CLI non configurata 422 `unknown_cli`, una con il wrapper non eseguibile 422 `cli_unavailable`.
- `project` è lo slug di un [progetto](#i-progetti): la sua cartella deve esserci (422 `project_not_found`, anche senza `projects_repo`). L'area protetta la mostra in sola lettura.
- `offline` (default `false`): nell'area protetta, niente rete tranne il modello. Per una CLI senza `sandbox`: 422 `offline_unsupported`.
- `model` solo per una CLI con `local` (altrimenti 422 `model_unsupported`). Il modello `name` della configurazione è sempre accettato; un altro deve essere in `GET /models`: 422 `unknown_model` se il server non l'ha, 422 `model_not_usable` se è di servizio o sotto `min_context`, 503 `models_unavailable` se il server non risponde.
- `project`, `offline` e `model` compaiono nel riepilogo del job (`model` è `null` per una CLI non `local`, e finché un job senza richiesta è in coda).
- Oltre il tetto giornaliero della CLI: 429 `daily_limit`. I job oltre i tetti di parallelismo restano `submitted`.

Stati: `submitted`, `working`, `completed`, `failed`, `canceled`. Eventi: `status`, `fetch_failed`, `worktree`, `invocation`, `output`, `invocation_end`, `note`, `cancel`, `tests`, `tests_end`, `published`, `branch_deleted`.

### I rami di lavoro

`GET /branches?repo=<percorso>` risponde `{repo, default, fetched, fetch_error, branches: [{name, sha, date, subject, ahead, behind}]}`.

- Il repository si controlla come in `POST /jobs`, con gli stessi codici d'errore.
- Prima un `fetch` come per un job ([sopra](#da-dove-parte-un-job)), sotto il lock del repository. Se fallisce risponde con ciò che c'è, `fetched: false` e il motivo.
- Solo i rami di `origin` che cominciano per `wip/` o `agent/`, i più recenti prima, al massimo 50.
- `ahead` e `behind` sono rispetto a `default`: il ramo dichiarato in `workspace.toml`, o quello di default del remoto. Se non c'è né l'uno né l'altro, `default`, `ahead` e `behind` sono `null`.

## I progetti

Un progetto è una cartella `<slug>/` di file di testo nel repository `projects_repo` ([T4A_CONTRACT](../docs/tasks/T4A_CONTRACT.md#1-il-runner-r2)). Le route stanno dietro il token, e `GET /info` riporta `projects_repo` (o `null`).

| Rotta | Funzione |
| :--- | :--- |
| `GET /projects` | `{repo, projects: [{slug, title, updated_at, files}]}`, i più recenti prima |
| `POST /projects` | `{slug, title, goal}` → 201 `{slug, commit, pushed, push_error}`; crea `README.md`, `brief.md`, `plan.md` in un commit; 409 `project_exists`, 422 `bad_slug` |
| `GET /projects/{slug}/files` | `{slug, files: [{path, size, etag}]}`; 404 `project_not_found` |
| `GET /projects/{slug}/files/{path}?fresh=` | `{path, content, size, etag}`; 404 `file_not_found`, 422 `bad_path` |
| `PUT /projects/{slug}/files/{path}` | `{content, message?, etag?}` → `{path, etag, commit, created, pushed, push_error}` |
| `DELETE /projects/{slug}` | [Elimina il progetto](#eliminare-un-progetto) → `{slug, commit, pushed, push_error}`; 404 `project_not_found`, 409 `project_uncommitted` |

- **Nomi:** slug `^[a-z0-9][a-z0-9-]{1,62}$`; percorso da 1 a 6 segmenti `^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$` (niente nascosti né `..`), estensione `.md .txt .json .yaml .yml .toml .csv`; nessun componente esistente è un link simbolico; un file `AGENTS.md` (in qualsiasi cartella) non si scrive. Violazione: 422 `bad_path`. Contenuto: UTF-8 senza NUL (422 `bad_content`), al massimo `projects_max_file_kib` (413 `too_large`).
- **Concorrenza:** `etag` è lo sha256 esadecimale dei byte. Se `etag` è dato e non corrisponde, 409 `conflict` con l'`etag` attuale nel `detail`; `"etag": null` vuol dire "il file non deve esistere". Contenuto identico: nessun commit, `commit: null`. Un `PUT` su un progetto che non esiste dà 404 `project_not_found` (i progetti si creano con `POST`).
- **Git:** ogni operazione prende `runner.lock(projects_repo)`, lo stesso dei job. Prima di scrivere: il checkout deve stare su `projects_branch` (409 `projects_wrong_branch`), poi `git pull --ff-only origin <ramo>` (20 s; un errore di rete va nel log e si continua; un ramo divergente dà 409 `projects_diverged`). Il commit contiene solo quel file (`git commit -m ... -- <file>`, con la stessa identità `agent-runner` dei commit dei job). Il push (`push_projects`, 30 s) manda solo `projects_repo` a `origin <ramo>`: se fallisce il commit resta, la risposta ha `pushed: false` e `push_error`, e la scrittura successiva riprova. Mai `--force`, `reset` o checkout di altri rami. Con `projects_push = false` la risposta ha `pushed: false` senza errore.

### Eliminare un progetto

`DELETE /projects/{slug}` toglie la cartella con un commit e un push, con le stesse regole delle scritture (lock, ramo giusto, `pull --ff-only`). Il commit contiene solo quella cartella, e la storia di git conserva i file. Un link simbolico si toglie come link: ciò che indica non si tocca.

- Se nella cartella c'è qualcosa che git non conserva così com'è (un file modificato, nuovo o ignorato, per esempio scritto a mano sulla macchina del runner), non si toglie niente: 409 `project_uncommitted`.
- Una cartella senza file si toglie senza commit (`commit: null`).
- Se il commit fallisce la cartella resta com'era (500 `commit_failed`).

## Sicurezza

- **Il token** sta in un file con permessi `600`, letto all'avvio; l'agente lo conserva fra le sue credenziali. Senza token valido il servizio non parte.
- **In ascolto su `127.0.0.1`** per default. Per raggiungerlo dall'agente serve l'indirizzo della rete locale: limitalo con un firewall al solo host dell'agente. Il traffico non è cifrato; non esporlo fuori dalla rete locale.
- **Le regole delle CLI stanno nei wrapper:** nessun terminale per agy, niente shell né MCP per Grok, Claude Code con `--restricted` e `--strict-mcp-config`, mai `--yolo` o `--dangerously-skip-permissions`. Il runner non aggiunge permessi.
- **I comandi scritti da un modello** girano solo nell'[area protetta](#larea-protetta). Dopo un job il runner toglie i repository annidati dalla worktree, e i suoi comandi git non leggono nessuna configurazione da lì.
- **Nessuna shell nel runner:** git, wrapper e test partono come argv; il brief e le note passano sullo stdin del wrapper, mai sulla riga di comando.
- **Confini:** worktree solo in `data_dir/runs`, repository solo dentro `workspace_root`, `work/` solo se autorizzato, diff che toccano un `AGENTS.md` rifiutati, push di un ramo di job solo su richiesta e mai forzato.
- **Un utente senza privilegi:** il servizio gira come utente normale (unità systemd utente), senza `sudo` e senza credenziali dell'infrastruttura sulla macchina. Le CLI usano gli abbonamenti scritti dal loro login interattivo.

## Avvio

```bash
cd runner
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
mkdir -p ~/.config/agent-runner && install -m 600 /dev/null ~/.config/agent-runner/token
openssl rand -hex 32 > ~/.config/agent-runner/token
cp config.example.toml ~/.config/agent-runner/config.toml   # poi sostituisci i segnaposto
.venv/bin/python -m agent_runner
```

Il runner gira da un **clone separato** del repository dell'agente, non da quello in cui lavorano gli agenti (decisione 6).

### Unità systemd utente

[`deploy/agent-runner.service`](deploy/agent-runner.service) è un modello: sostituisci `<RUNNER_CHECKOUT>` con il percorso del clone e controlla il `PATH`, che deve trovare `git` e le CLI.

```bash
mkdir -p ~/.config/systemd/user
cp deploy/agent-runner.service ~/.config/systemd/user/   # poi sostituisci i segnaposto
systemctl --user daemon-reload
systemctl --user enable --now agent-runner
loginctl enable-linger "$USER"   # perché giri anche senza una sessione aperta
journalctl --user -u agent-runner -f
```

Allo stop il runner ferma i processi dei job in corso; al riavvio quei job risultano `failed` ("interrotto dal riavvio").

## Test

```bash
backend/.venv/bin/python -m pytest runner/tests -q
backend/.venv/bin/python -m ruff check runner
```

Sono offline: repository git temporanei e wrapper finti (`tests/fake_wrapper.py`) al posto di quelli veri. Nessun test avvia `claude`, `agy` o `grok`.
