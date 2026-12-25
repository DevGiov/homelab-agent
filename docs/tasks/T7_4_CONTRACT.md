# T7.4 — L'area protetta: contratto

**Data:** 25 dicembre 2026. Passo T7.4 di [T7_DESIGN.md](T7_DESIGN.md), approvato dall'utente lo stesso giorno.
**Stato:** in costruzione.

Un agente di programmazione che prova ciò che scrive deve eseguire comandi. I comandi li decide un modello che ha letto file di altri, quindi si trattano come codice ostile: girano in un'area dove non c'è niente da rubare e niente da rompere.

## 1. Cosa protegge

| Fuori dall'area | Perché non si raggiunge |
| :--- | :--- |
| La home, le chiavi SSH, i login delle CLI, il token e il database del runner | Non sono montati |
| Gli altri repository e il checkout da cui nasce la worktree | Non sono montati. Del repository c'è solo `.git`, in sola lettura e con una configurazione ripulita |
| La rete di casa | Nessuna interfaccia di rete. Si esce solo da due socket che apre il runner |
| Gli altri modelli e i comandi di llama-swap | Il passaggio verso il modello accetta due richieste sole e decide lui il modello |
| La macchina | Memoria e numero di processi hanno un tetto; alla fine del job non resta nessun processo |

Fuori dall'ambito: il codice del repository può uscire verso i registri dei pacchetti ammessi, per esempio nel nome di un pacchetto chiesto. Per questo un lavoro `private` gira con `offline: true`.

## 2. Come è fatta

`bubblewrap` senza privilegi, dentro uno scope di `systemd-run --user` per i tetti.

- **Namespace:** tutti (`--unshare-all`), `--die-with-parent`, ambiente azzerato.
- **Sola lettura:** `/usr`, le voci di `/etc` che servono (certificati, `ld.so.cache`, `alternatives`, fuso orario), `paths` della CLI, il wrapper, la cartella `<projects_repo>/<slug>` se il job ha un progetto, il `.git` del repository.
- **Scrittura:** la worktree; `/home/agent`, che vive quanto il job; `/home/agent/.cache`, che resta per repository.
- **`.git` della worktree** è montato sopra se stesso in sola lettura: non si può sostituire.
- **Ambiente:** `PATH`, `HOME`, `LANG`, `TERM`, `GIT_OPTIONAL_LOCKS=0`, `CI=1`, le variabili del proxy se non è `offline`, l'indirizzo e il nome del modello.
- Anche i **comandi di test** girano qui, per ogni CLI: eseguono codice scritto da un agente.

### 2.1 Dopo il lavoro

Il runner tocca con git una cartella che un agente ha potuto riempire. Prima di farlo:

- elimina ogni voce `.git` annidata nella worktree;
- usa sempre `core.fsmonitor=false`, `core.hooksPath=/dev/null` e `GIT_DIR`, `GIT_WORK_TREE` espliciti;
- controlla che il `.git` della worktree sia quello che ha creato.

## 3. Le due uscite

Socket Unix in una cartella del job, montata su `/run/job`. Dentro l'area un piccolo programma (`relay.py`) ascolta su `127.0.0.1` e passa i byte ai socket.

**Il modello** (`127.0.0.1:8080`). Accetta `GET /v1/models` e `POST /v1/chat/completions`. Il campo `model` lo scrive il runner. Una richiesta alla volta per job, così resta un posto per l'agente. Corpo al massimo 32 MB. Tutto il resto: 403.

**I pacchetti** (`127.0.0.1:3128`). Solo `CONNECT <host>:443`, solo verso gli host configurati, e solo se l'indirizzo risolto è pubblico. Tutto il resto: 403. Con `offline` non esiste.

## 4. Configurazione

```toml
[sandbox]
memory_mib = 2048
max_processes = 512
domains = ["pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]
# Programmi in sola lettura per tutte le CLI (per esempio un Node o un uv fuori da /usr)
paths = []

[model]                      # il modello delle CLI con local = true
url = "http://model-server:8080/v1"
name = "nome-del-modello"
context = 131072
max_output = 32000
```

- Una CLI con `sandbox = true`, o un `test_commands`, vogliono `bwrap`: senza, il runner non parte e dice perché.
- Una CLI con `local = true` vuole `[model]`.

## 5. OpenCode

`runner/wrappers/opencode-run`: lo stesso protocollo degli altri wrapper (`--dir`, `--timeout`, `--session-id` ignorato, `--resume`, prompt su stdin, JSON con `result` e `session_id`). Gira **dentro** l'area.

- Scrive la configurazione di OpenCode nella home del job: un solo provider, il modello di `127.0.0.1:8080`; permessi `edit` e `bash` consentiti, `external_directory` e `webfetch` negati; niente condivisione, aggiornamenti, MCP, LSP, snapshot.
- Non usa `--auto`.
- Legge gli eventi JSON di `opencode run --format json`: il rapporto è l'ultimo messaggio di testo. Ogni strumento usato diventa una riga di stderr, quindi un evento `output`.

## 6. Verifica

- **Test con bwrap vero** (saltati dove manca): la home non si vede; una scrittura fuori dalla worktree fallisce; la rete diretta non c'è; il proxy rifiuta un host non ammesso, un indirizzo privato e un metodo diverso da `CONNECT`; il modello rifiuta un percorso diverso e riscrive il nome; `.git` non si sostituisce; un `.git` annidato con `core.fsmonitor` non esegue niente fuori; la memoria oltre il tetto ferma il job e non il runner; un annullamento non lascia processi.
- **Revisione indipendente** prima di metterla in funzione.
- **Dal vivo:** un lavoro vero di OpenCode che scrive codice, installa una dipendenza, lancia i test e li corregge.
