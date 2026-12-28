# T7.4 — L'area protetta: contratto

**Data:** 25 dicembre 2026. Passo T7.4 di [T7_DESIGN.md](T7_DESIGN.md), approvato dall'utente lo stesso giorno.
**Stato:** costruito il 25 dicembre 2026, corretto dopo una [revisione indipendente](#7-esito-della-revisione).

Un agente di programmazione che prova ciò che scrive deve eseguire comandi. I comandi li decide un modello che ha letto file di altri, quindi si trattano come codice ostile: girano in un'area dove non c'è niente da rubare e niente da rompere.

## 1. Cosa protegge

| Fuori dall'area | Perché non si raggiunge |
| :--- | :--- |
| La home, le chiavi SSH, i login delle CLI, il token e il database del runner | Non sono montati |
| Gli altri repository e il checkout da cui nasce la worktree | Non sono montati. Del repository c'è solo ciò che git legge (oggetti, riferimenti), in sola lettura: niente configurazione, hook, sottomoduli, altre worktree |
| La rete di casa | Nessuna interfaccia di rete. Si esce solo da due socket che apre il runner |
| Gli altri modelli e i comandi di llama-swap | Il passaggio verso il modello accetta due richieste sole e decide lui il modello |
| La macchina | Memoria e numero di processi hanno un tetto, un livello sopra a dove il job può scrivere; un filtro toglie le chiamate di sistema che non servono (namespace, mount, portachiavi); alla fine del job non resta nessun processo |
| Il runner | Dimensioni, tempi, connessioni e righe hanno un limite; un disco quasi pieno ferma il job |

Fuori dall'ambito: ciò che il job vede può uscire verso i registri dei pacchetti ammessi (basta pubblicare un pacchetto). Dentro un'area aperta c'è solo codice `internal`: un lavoro `private` gira con `offline: true`.

## 2. Come è fatta

`bubblewrap` senza privilegi, dentro uno scope di `systemd-run --user` per i tetti.

- **Namespace:** tutti (`--unshare-all`), `--die-with-parent`. L'ambiente è vuoto già prima di `bwrap`, che dentro l'area resta visibile come processo 1.
- **Tetti:** il processo scende in un gruppo figlio dello scope prima di aprire l'area. Se il tetto di memoria non è attivo davvero, il comando non parte.
- **Filtro** (`seccomp.py`): niente user namespace, mount, portachiavi, `bpf`, `io_uring` e simili.
- **Sola lettura:** `/usr`, le voci di `/etc` che servono (certificati, `ld.so.cache`, `alternatives`, fuso orario), `paths` della CLI, il wrapper, la cartella `<projects_repo>/<slug>` se il job ha un progetto (il suo percorso è in `PROJECT_DIR`, e `opencode-run` lo dice al modello), `objects` e `refs` del repository.
- **Scrittura:** la worktree; `/home/agent`, che vive quanto il job; `/home/agent/.cache`, che resta per repository (oltre 2 GB si butta; un job `offline` non la usa).
- **`.git` della worktree** è montato sopra se stesso in sola lettura: non si può sostituire. Prima di ogni comando il runner controlla che sia quello che ha creato.
- **Ambiente:** `PATH`, `HOME`, `LANG`, `TERM`, `GIT_OPTIONAL_LOCKS=0`, `CI=1`, le variabili del proxy se non è `offline`, l'indirizzo e il nome del modello.
- **SIGINT** arriva al comando e non a `bwrap`: un agente interrotto da una nota può salvare la sua sessione.
- Anche i **comandi di test** girano qui, per ogni CLI: eseguono codice scritto da un agente.

### 2.1 Dopo il lavoro

**Il git del runner non entra mai nella worktree:** un agente può averci lasciato un repository con un programma da eseguire. Vale per tutte le CLI.

1. `collect.py` gira in **un'area sua**, senza rete e con una home mai toccata dal job. Riapre le cartelle chiuse, toglie i repository annidati e i file speciali, fa `git add` in un repository provvisorio e consegna un commit come pacchetto di oggetti.
2. `harvest.py`, fuori, lo tratta come il push di uno sconosciuto. Lo legge in quarantena con `index-pack --strict` e limiti di memoria e tempo.
3. Lo accetta solo se è un commit solo, sopra il commit di partenza, senza `AGENTS.md`, senza sottomoduli cambiati, sotto i 100 MB. Solo allora gli oggetti entrano nel repository e il ramo si sposta.

I test partono dopo il commit: ciò che creano ne resta fuori.

## 3. Le due uscite

Socket Unix in una cartella del job, montata su `/run/job`. Dentro l'area un piccolo programma (`relay.py`) ascolta su `127.0.0.1` e passa i byte ai socket.

**Il modello** (`127.0.0.1:8080`). Accetta `GET /v1/models` e `POST /v1/chat/completions`. Il campo `model` lo scrive il runner. Una richiesta alla volta per job, così resta un posto per l'agente. Passano solo i campi noti e le immagini incluse nella richiesta: con un indirizzo le scaricherebbe il server, dalla rete di casa. Corpo al massimo 8 MB. Tutto il resto: 403. Il modello si carica prima che la CLI parta.

**I pacchetti** (`127.0.0.1:3128`). Solo `CONNECT <host>:443`, solo verso gli host configurati, solo se l'indirizzo risolto è pubblico e il nome chiesto dentro TLS è lo stesso. Tutto il resto: 403. Con `offline` non esiste.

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
follow_loaded = true         # un lavoro prende il modello caricato adesso, se è adatto
min_context = 32768
```

- L'area serve a ogni job, anche solo per leggere le modifiche: se non si apre, il runner non parte e dice perché.
- Una CLI con `local = true` vuole `[model]`.

### 4.1 Quale modello (28/12/2026)

L'utente: in OpenCode deve essere usato il profilo caricato in quel momento, salvo scelta diversa. Il server tiene un modello grande alla volta, quindi chiederne un altro scarica quello con cui si sta parlando.

- Si sceglie all'inizio del job, una volta: quello chiesto (`model` di `POST /jobs`), altrimenti quello caricato (con `follow_loaded`), altrimenti `name`. Le regole di quando un modello è adatto e da dove viene il suo contesto sono nel [README del runner](../../runner/README.md#il-modello-di-un-job).
- Il passaggio verso il modello continua a decidere il nome: è quello scelto per il job, e l'area non ne può chiedere un altro. `max_output` non supera un quarto del contesto.
- Con un server che non dice cosa ha caricato (nessuna route `/running`) vale `name`, come prima.

## 5. OpenCode

`runner/wrappers/opencode-run`: lo stesso protocollo degli altri wrapper (`--dir`, `--timeout`, `--session-id`, `--resume`, prompt su stdin, JSON con `result` e `session_id`). Gira **dentro** l'area.

- Scrive la configurazione di OpenCode nella home del job: un solo provider, il modello di `127.0.0.1:8080`; permessi `edit` e `bash` consentiti, `external_directory` e `webfetch` negati; niente condivisione, aggiornamenti, MCP, LSP, snapshot.
- Non usa `--auto`.
- Legge gli eventi JSON di `opencode run --format json`: il rapporto è l'ultimo messaggio di testo. Ogni strumento usato diventa una riga di stderr, quindi un evento `output`.

## 6. Verifica

- **Test con bwrap vero** (saltati dove manca): la home non si vede; una scrittura fuori dalla worktree fallisce; la rete diretta non c'è; il proxy rifiuta un host non ammesso, un indirizzo privato e un metodo diverso da `CONNECT`; il modello rifiuta un percorso diverso e riscrive il nome; `.git` non si sostituisce; un `.git` annidato con `core.fsmonitor` non esegue niente fuori; la memoria oltre il tetto ferma il job e non il runner; un annullamento non lascia processi.
- **Revisione indipendente** prima di metterla in funzione.
- **Dal vivo:** un lavoro vero di OpenCode che scrive codice, installa una dipendenza, lancia i test e li corregge.

## 7. Esito della revisione

Un revisore indipendente ha provato a uscire dalla prima versione. Ogni voce è ora un test.

| Trovato | Rimedio |
| :--- | :--- |
| Un repository lasciato in una cartella non leggibile eseguiva un programma **fuori dall'area**, durante il `git add` del runner | 2.1: git legge la worktree solo in un'area, il risultato si verifica |
| L'ambiente del runner si leggeva da `/proc/1/environ` | Ambiente vuoto prima di `bwrap` |
| I tetti si toglievano dall'interno, con due namespace annidati | Tetti un livello sopra, filtro sulle chiamate |
| Un file speciale o uno enorme bloccava il runner; cartelle molto profonde ne impedivano il riavvio | `collect.py` con un tempo massimo; rimozione senza ricorsione |
| Richieste grandi, connessioni ferme, righe lunghissime, testo non valido fermavano l'API o rendevano illeggibile un job | Limiti su corpo, connessioni e righe; testo ripulito prima del database |
| Dal vivo, 28/12/2026: all'avvio OpenCode installava da npm una libreria per i plugin (166 secondi di CPU piena sul server) e teneva aperte tutte le 16 connessioni ai registri: `uv` e `pip` erano rifiutati | Il wrapper la dà per presente; quando i posti finiscono si chiude la connessione ferma da più tempo |

Resta aperto: la cache di un repository passa da un job al successivo dello stesso repository.
