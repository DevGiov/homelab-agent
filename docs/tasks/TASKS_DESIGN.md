# Task in background e progetti: proposta

**Data:** 30 novembre 2026
**Stato:** decisioni prese dal maintainer il 30/11/2026 ([sezione 9](#9-decisioni-da-prendere)); T0 in costruzione.
**Contesto:** oggi un turno con tool blocca la conversazione finché l'agente non ha finito. L'obiettivo è separare la conversazione, che resta sempre libera su ogni canale, dall'esecuzione dei compiti, che passa a esecutori in background (il nostro loop, le automazioni, più avanti agenti esterni come Claude Code o agy). Per il lavoro lungo e di peso serve anche un "progetto", che si ricerca e si pianifica prima di eseguirlo.
**Fonti:** la ricerca con le fonti e il loro grado di affidabilità è in [TASKS_RESEARCH.md](TASKS_RESEARCH.md) (in inglese, verificata il 30/11/2026).

---

## 1. In breve

- **Tre ruoli separati:**
  - la **conversazione** (il "manager"), che risponde in pochi secondi e non esegue lavoro lungo;
  - il **task**, un compito con stato, eventi e risultato salvati nel database;
  - l'**esecutore**, che svolge il task: il nostro loop `act`/`plan`, una run di automazione o, più avanti, un agente esterno.
- **Quando un turno chiederebbe lavoro agentico**, il manager crea un task, risponde subito ("ci penso io, ti avviso") e resta libero. A fine task il risultato arriva nella conversazione di partenza e sul canale da cui è partita la richiesta.
- **Un task in corso si può:**
  - precisare: la nota arriva all'esecutore al passo successivo;
  - mettere in pausa;
  - annullare: si ferma, e ciò che ha già fatto resta;
  - tornare indietro: si eseguono le operazioni inverse dei passi fatti.

  Sono quattro operazioni distinte, perché "fermati" e "disfa" non sono la stessa cosa.
- **Il vincolo vero è la GPU.** Il server locale serve ogni modello con un solo slot (`--parallel 1`) e un solo modello alla volta. Un task in background e la conversazione si contendono quindi lo stesso modello. Senza una regola di precedenza, "libero" vorrebbe dire solo "in coda". La proposta: le chiamate della conversazione passano davanti, e il task cede tra un passo e l'altro ([5.2](#52-il-vincolo-della-gpu)).
- **I progetti** sono task grandi con fasi:
  - le fasi sono ricerca, raccolta del contesto, piano con dipendenze, approvazione dell'utente, esecuzione e verifica;
  - lo stato sta nel database, il contesto in una cartella di file (`brief.md`, `plan.md`, ricerche), così un agente esterno può lavorare dentro la stessa cartella.
- **Si costruisce per gradi:**
  - prima che nessun messaggio vada perso mentre un turno lavora;
  - poi i task del nostro loop, con notifiche e comandi;
  - poi le compensazioni;
  - poi i progetti;
  - per ultimi gli esecutori esterni, che coincidono con il runner dell'iniziativa "coding agents" del workspace.

## 2. Il problema, misurato

Sull'istanza, nei turni di novembre 2026 sul modello locale:

| Modalità | Turni | Durata mediana | p90 |
| :--- | ---: | ---: | ---: |
| `act` | 100 | 45 s | 192 s |
| `ask` | 19 | 76 s di media | |
| `chat` | 16 | 35 s di media | |
| `plan` | 12 | 42 s di media | |

Nei turni `act` una chiamata `select_tool` dura in media circa 30 s e una `answer` circa 47 s. Il lavoro vero del tool è veloce: `calendar_create_event` accetta più eventi in un'unica chiamata e scrive su SQLite in pochi millisecondi. Il tempo è quasi tutto del modello.

Cosa succede oggi mentre un turno lavora:

| Dove | Comportamento | Riferimento |
| :--- | :--- | :--- |
| Web UI | Casella di testo disattivata, al posto di "Invia" ci sono Pausa e Stop. Per scrivere bisogna aspettare o aprire una conversazione nuova, perdendo il contesto | `ChatComposer.tsx:138,157`, `useChat.ts:61` |
| Backend | Un secondo messaggio sullo stesso thread viene **salvato ma non elaborato**: `start_turn` salva il messaggio, vede la sessione attiva e si aggancia a quella. Il controllo non è atomico | `agent_runner.py:292,300-304`, [ISS-41](../status/02-ISSUES.md#iss-41) |
| Telegram | Risponde "c'è già un turno in corso: /stop per fermarlo" e scarta il messaggio | `channels/hub.py:155` |
| Automazione avviata dalla chat | `trigger_automation_run` esegue tutta la run **dentro** il turno, che resta bloccato fino alla fine | `registry/automations_tool.py:631-646`, [ISS-45](../status/02-ISSUES.md#iss-45) |

## 3. Cosa c'è già e si riusa

| Pezzo | Dove | Cosa dà al task |
| :--- | :--- | :--- |
| `StreamSession` e `_active_sessions` | `agent/stream_session.py` | Un handle con stop, pausa, più iscritti, snapshot (`sync`) e riaggancio dopo una ricarica. Oggi la chiave è il `thread_id`: per i task serve un `task_id` |
| Stop e pausa cooperativi | `agent_loop.py:498,575`, `llm_calls.py:202`, `providers.py:467,521` | Controllati prima di ogni passo e di ogni chiamata al modello. Mancano nel piano ([ISS-42](../status/02-ISSUES.md#iss-42)) |
| Checkpoint e ripresa | `turn_checkpoints`, `turn_resume.py`, `start_turn_resume` | Sospensione salvata e ripresa, già comune a loop, piano e step di automazione |
| Run delle automazioni | `automations/runner.py`, tabelle `automation_runs` e `step_runs` | Stati (`RunStatus`), step salvati prima e dopo, budget, approvazioni con scadenza di 24 h, pausa e annullamento letti dal database tra uno step e l'altro |
| Piano e saga | `agent/execution_log.py` | Passi con dipendenze, registro scritto prima di ogni tool, rollback LIFO dichiarativo. Il rollback però salta registro e controlli ([ISS-43](../status/02-ISSUES.md#iss-43)) |
| Canali | `channels/` | Adattatore, `deliver`, thread per chat. Manca la notifica avviata dall'agente (`NotificationPolicy` è dichiarata e mai letta: fase C3) |
| Metriche | `observe_turn(key, source)`, tabelle `turns` e `llm_calls` con `role` | Basta una `source="task"` |
| Episodi e procedure | `retrieve_memory.py`, `procedure_distillation.py` | Le esecuzioni passate e i piani approvati sono già il materiale per costruire un brief |

Il materiale è quasi tutto presente. Manca un oggetto "task" con una vita propria, separata dal turno che lo ha creato.

## 4. I concetti

```mermaid
flowchart LR
    U["Utente<br/>(Web UI, Telegram, voce, occhiali)"] <--> M["Conversazione<br/>(manager)"]
    M -- "crea, precisa, annulla" --> T[("Task<br/>stato + eventi")]
    T -- "brief" --> E1["Esecutore: loop act/plan"]
    T -- "brief" --> E2["Esecutore: run di automazione"]
    T -- "brief + cartella" --> E3["Esecutore esterno<br/>(runner: Claude Code, agy, OpenCode)"]
    E1 & E2 & E3 -- "eventi, risultato" --> T
    T -- "notifica" --> M
    P["Progetto<br/>fasi, dipendenze, cartella"] -- "contiene" --> T
```

| Concetto | Cosa è | Vive |
| :--- | :--- | :--- |
| **Conversazione** | Il thread di oggi. Il manager è il turno che risponde: breve, con i soli tool di lettura veloci e i comandi sui task | Come oggi |
| **Task** | Un compito delegato: richiesta, brief, esecutore, stato, eventi, effetti, risultato. Nasce da un turno, da un'automazione o da un progetto | Tabella `tasks` più un registro degli eventi |
| **Esecutore** | Chi svolge il task, dietro un'interfaccia unica: `start`, `steer`, `pause`, `cancel`, `status` | Codice del backend; il runner esterno è un altro container |
| **Effetto** | Un'azione con conseguenze fuori dal task (evento creato, file scritto, mail inviata), con la sua operazione inversa se esiste | Righe del registro del task |
| **Progetto** | Un insieme di task con dipendenze e fasi, più una cartella di contesto | Tabella `projects` più una cartella di file |

Gli stati del task ricalcano quelli di A2A ([ricerca 1.1](TASKS_RESEARCH.md#11-a2a-agent2agent)), così un esecutore remoto potrà parlare A2A senza traduzioni:

```
submitted → working ⇄ input_required (domanda o approvazione)
                   ⇄ paused
working → completed | failed | canceled | rejected
```

Con `cancel_requested` distinto da `canceled`: l'annullamento è cooperativo, e il task resta `working` finché l'esecutore non si ferma davvero. Oggi una cancellazione durante l'ultimo step di un'automazione viene sovrascritta da `completed` ([ISS-44](../status/02-ISSUES.md#iss-44)).

## 5. Il design

### 5.1 La conversazione resta libera

**Quando si delega.** Il router c'è già e decide la modalità prima di tutto il resto.

| Modalità | Oggi | Proposta |
| :--- | :--- | :--- |
| `chat`, `ask` | Nel turno | Nel turno (`ask` resta inline: le domande con ricerca sono il caso in cui si aspetta la risposta) |
| `act` | Nel turno | **Task**, tranne una lista di tool brevi e sicuri che restano inline (per esempio una sola lettura del calendario) |
| `plan` | Nel turno | **Task**: il piano diventa la prima fase del task e, se modifica qualcosa, aspetta l'approvazione |
| Automazione avviata dalla chat | Nel turno | **Task** di tipo automazione: `trigger_automation_run` restituisce subito il `run_id` |

In più il modello può delegare esplicitamente con un tool `delegate_task`, utile quando una conversazione `chat` scopre a metà che serve lavoro.

**La risposta immediata non chiama il modello.** È un testo fisso ("Ci penso io: ti scrivo quando ho finito"), con la scheda del task nella Web UI e un messaggio con i pulsanti su Telegram. Con la voce è una frase breve. Una conferma generata dal modello costerebbe 5–30 s, cioè proprio l'attesa da eliminare.

**I messaggi durante un turno non si perdono più** (anche prima dei task, passo T0):
- un messaggio sullo stesso thread mentre un turno lavora va in **coda** e parte appena il turno finisce. È la strategia `enqueue`, il default di LangGraph e di Claude Code ([ricerca 2.1–2.2](TASKS_RESEARCH.md#2-user-sends-a-new-message-while-a-run-is-in-progress));
- la Web UI lascia scrivere e mostra il messaggio come "in coda";
- Telegram fa lo stesso invece di scartarlo.

Con i task la coda serve meno, perché il turno della conversazione è breve, ma resta la regola per i turni inline.

### 5.2 Il vincolo della GPU

Il server locale carica un modello alla volta e lo serve con `--parallel 1` (verificato sulla configurazione dell'istanza il 30/11/2026). Due richieste allo stesso modello vengono servite una dopo l'altra, e una richiesta a un modello diverso lo fa scaricare. Se un task fa una chiamata `select_tool` di 30 s, la domanda dell'utente aspetta quei 30 s prima di iniziare.

| Opzione | Effetto | Costo |
| :--- | :--- | :--- |
| **A. Precedenza alla conversazione** (consigliata per partire) | Un "semaforo" nel backend davanti a ogni chiamata a un provider locale: le chiamate dei ruoli interattivi (`route`, `answer` della conversazione) passano davanti. Il task cede tra un passo e l'altro, nel punto dove oggi si controlla lo stop | Codice nel backend, nessun cambio al server. La domanda aspetta al massimo la fine della chiamata in corso del task, non tutto il task |
| B. Due slot sul modello (`--parallel 2`) | Vero parallelismo sullo stesso modello | Il contesto per slot si dimezza, oppure serve il doppio della memoria per la KV cache; la velocità di ciascuno scende. Da misurare prima di sceglierla |
| C. Esecutore su un provider cloud | Parallelismo reale: il task su Bedrock, la conversazione in locale, o il contrario | Solo per i task il cui livello lo permette (oggi Bedrock riceve solo `public`); costa crediti |
| D. Modello piccolo separato per la conversazione | Risposte rapide | Con un solo modello caricato alla volta lo scambio costa più di quanto si risparmia. Scartata finché resta `--models-max 1` |

**Misura di B, 30/11/2026.** Sul modello in uso, Qwen3.8 Flash su Strata, dal server dei modelli, con un prompt di circa 4.600 token per il task e una domanda di circa 670 token che arriva 3 s dopo:

| | 1 slot (oggi) | 2 slot |
| :--- | ---: | ---: |
| Domanda durante il task: prima parola | 12,9 s | **3,7 s** |
| Domanda durante il task: risposta completa | 13,4 s | **5,3 s** |
| Task con la domanda in parallelo: durata | 13,6 s | 19,4 s |
| Richiesta da sola: lettura del prompt | 11,0 s | 12,5 s |
| Richiesta da sola: generazione | 40 token/s | 34 token/s (Strata non usa il drafting con più slot) |
| Riuso della cache del prompt (stessa radice dopo un'altra conversazione) | 4.550 token su 4.564 | uguale |
| Memoria della GPU | 15,4 GB | uguale |

Con due slot la conversazione risponde mentre il task lavora, e il task rallenta del 40% solo finché entrambi girano. Il prezzo fisso è circa il 14% su ogni richiesta, anche quando ce n'è una sola. Finché non esistono i task (T1) le richieste non si sovrappongono mai, quindi la configurazione è tornata a uno slot dopo la prova. Proposta: passare a due slot insieme a T1, e tenere la precedenza della conversazione (A) per i modelli che non hanno slot paralleli.

**Misura estesa, 30/11/2026 (tre motori, da 1 a 4 slot).** Stesso scenario sul server dei modelli, con un prompt di circa 4.600 token per il task (circa 7.200 con il tokenizer di LFM). I casi misurati:

- la richiesta da sola;
- una domanda di circa 670 token che arriva 3 s dopo il task ("+1");
- due domande, a 3 e a 6 s ("+2").

Tempi in secondi; "prima parola" vuol dire attesa del primo token.

| Modello (motore) | Slot | Da sola: totale (token/s) | +1: prima parola della domanda | +1: durata del task | +2: prima parola delle domande | +2: durata del task |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Strata Qwen3.8 Flash (Strata, il modello in uso) | 1 | 14,5 (46) | 11,9 | 12,7 | 12,3 / 11,8 | 13,0 |
| | 2 | 17,2 (55) | 3,4 | 16,5 | 3,5 / **11,2** | 21,2 |
| | **3** | 15,7 (57) | **3,5** | 18,9 | **3,4 / 3,4** | 21,5 |
| | 4 | 17,2 (40) | 3,4 | 18,5 | 3,4 / 3,5 | 21,8 |
| PXQN Qwen3.8 27B (llama-server pxa) | 1 | 10,7 (42) | 10,2 | 11,8 | 11,3 / 10,7 | 12,9 |
| | **2** | 11,9 (34) | **2,2** | 15,1 | 2,0 / 5,7 | 16,8 |
| | 3 | 14,9 (24) | 2,2 | 17,2 | 2,5 / 1,7 | 19,9 |
| LFM2.5 24B-A2B Fast (llama-server ufficiale) | 1 | 5,6 (99) | 5,1 | 7,4 | 5,6 / 3,6 | 7,8 |
| | **2** | 5,8 (92) | **1,4** | 8,4 | 3,4 / 1,6 | 9,9 |
| | 4 | 5,8 (93) | 1,3 | 8,3 | 2,0 / 1,3 | 10,0 |
| Qwen3.8 27B Unsloth IQ4 (llama-server ufficiale) | 1 | — | — | — | — | — |

**Cosa dicono i numeri:**

- **Slot e attesa.** Con un solo slot ogni domanda aspetta la fine del task, su ogni motore. Il primo slot in più toglie quasi tutta l'attesa: la domanda parte in 1,4–3,5 s invece di 5–12 s. Con due domande insieme a Strata serve il terzo slot, altrimenti la seconda aspetta ancora (11,2 s con 2 slot).
- **Il prezzo.**
  - Il task rallenta del 30–65% mentre girano anche le domande.
  - Con più slot Strata e PXQN smettono di usare il drafting (MTP), quindi la generazione di ogni flusso cala. Per PXQN da solo si passa da 42 a 34 token/s con 2 slot e a 24 con 3; Strata da solo non mostra un calo netto.
  - Mentre il task lavora le domande generano piano, intorno ai 10–13 token/s su Strata, ma una risposta di chat è corta.
- **PXQN a 3 slot va in out of memory** sui buffer dei checkpoint per passo, e rallenta tutto: 2 è il massimo.
- **LFM2.5 Fast è da due a tre volte più veloce** di tutto il resto (circa 2.000 token/s nella lettura del prompt, circa 95 in generazione) e con 2 slot la domanda parte in 1,4 s. Ma sulle suite dell'agente era debole nella pianificazione e nei tool ([MEMORY_RESEARCH](../memory/MEMORY_RESEARCH.md)): va bene per la conversazione, non per i task. Con un solo modello caricato alla volta sul server, però, non può affiancare il modello dei task.
- **Unsloth IQ4 non funziona con il preset attuale.** Il server avverte che il modello con il contesto MTP non entra nella memoria, le richieste restano ferme con la GPU allo 0%, e la prova è scaduta due volte. È un problema del preset, da sistemare a parte.
- **Il riuso della cache del prompt di Strata** si è visto nella misura notturna (4.550 token su 4.564), ma non in queste prove, dove fra le due richieste con la stessa radice ne erano passate altre: con più conversazioni intrecciate la cache viene sostituita. LFM l'ha riusata sempre. Da tenere d'occhio nell'uso reale.

**Raccomandazione.**

| Modello | Slot consigliati | Motivo |
| :--- | ---: | :--- |
| Strata (in uso) | **3** | Un task più una conversazione dalla Web UI e una da Telegram senza attese; 4 slot non danno altro |
| PXQN 27B | **2** | Al massimo 2: con 3 va in out of memory |
| LFM2.5 Fast | **2** | Se diventerà il modello della conversazione |

La precedenza alla conversazione del semaforo (opzione A) resta comunque attiva, perché copre i modelli con un solo slot. Il cambio va fatto sul server dei modelli e lo decide il maintainer.

**Applicata il 1° dicembre 2026** (decisione del maintainer): Strata 3, PXQN 2, LFM2.5 Fast 2. Una verifica con domande contemporanee le ha servite insieme su tutti e tre.

**Proposta:** A subito, insieme al passo T1. Poi una misura di B, che è un cambio sul server dei modelli e quindi una decisione del maintainer. C viene da sé dove il livello dei dati lo consente: la scelta del provider per chiamata esiste già. Un task alla volta per provider locale: gli altri restano `submitted` in coda.

### 5.3 Il task

Tabella `tasks` (nuovo database o `mcp.db`, da decidere nel codice):

| Campo | Contenuto |
| :--- | :--- |
| `task_id`, `parent_task_id`, `project_id` | Identità; un task può avere sotto-task |
| `thread_id`, `origin_channel`, `origin_chat` | Dove è nato e dove va il risultato |
| `request` | Le parole dell'utente |
| `brief` | Il compito come lo riceve l'esecutore ([5.6](#56-il-contesto-per-lesecutore)) |
| `executor`, `provider`, `model` | Chi lo svolge e con quale modello |
| `status`, `cancel_requested`, `status_reason` | Stato A2A più il motivo |
| `tag` | L'etichetta di sensibilità che il task porta, come quella del turno |
| `budget` | Tempo, passi, token, costo massimo |
| `result` | Il riassunto finale, gli artefatti e gli effetti |
| `created_at`, `started_at`, `finished_at` | Tempi |

Più `task_events`, un registro che si aggiunge e basta:
- inizio e fine di ogni passo, con il tool e un'anteprima breve;
- domande e approvazioni;
- note dell'utente;
- cambi di stato;
- effetti, con la loro inversa.

È ciò che la Web UI mostra dal vivo, che i canali riassumono e che resta come episodio di memoria. Risolve anche [ISS-34](../status/02-ISSUES.md#iss-34) (oggi `sync` manda sempre vuoti tool e traccia), perché gli eventi dei passi finalmente esistono.

### 5.4 Gli esecutori

Un'interfaccia unica, con implementazioni diverse:

| Esecutore | Cosa fa | Quando |
| :--- | :--- | :--- |
| `local_loop` | L'`AgentLoop` di oggi in modalità `act` o `plan`, in un worker con la sua `StreamSession` indicizzata per `task_id` | T1 |
| `automation` | Una run dell'`AutomationRunner`: il task segue la run e ne riporta gli eventi | T1 |
| `external` | Un agente di programmazione nel runner del brief "coding agents" del workspace. Il protocollo comune è ACP (`session/prompt`, `session/cancel`, `session/request_permission`). Si usano i protocolli nativi dove serve modificare un lavoro in corso: Claude Agent SDK, Codex `turn/steer`, OpenCode `/interrupt` ([ricerca 1.3–1.5](TASKS_RESEARCH.md#13-acp-agent-client-protocol-zed-for-driving-coding-agents)) | T5 |
| `a2a` | Un agente remoto che parla A2A | Solo se servirà |

**Tra il manager e i nostri esecutori non serve un protocollo di rete:** stanno nello stesso processo e condividono il database. Gli stati copiati da A2A tengono aperta la porta. MCP Tasks si usa solo dove il confine è già MCP, nella forma della revisione 2026-07-28, che nel frattempo è cambiata ([ricerca 1.2](TASKS_RESEARCH.md#12-mcp-tasks-long-running-tool-calls)).

### 5.5 Precisare, fermare, annullare, tornare indietro

Le quattro cose che l'utente può chiedere su un task in corso hanno semantiche diverse. Le confondono anche i framework maturi ([ricerca 2.3](TASKS_RESEARCH.md#23-semantics-modify-restart-cancel-revert-synthesis)):

| L'utente dice | Operazione | Cosa succede | Gli effetti già fatti |
| :--- | :--- | :--- | :--- |
| "Aggiungi anche la cena di venerdì" | **Precisa** (`steer`) | La nota va nel registro e l'esecutore la legge prima del passo successivo, come messaggio dell'utente nel loop (`turn_messages`). Se il task è già finito, nasce un task nuovo collegato (`referenceTaskIds` di A2A) | Restano |
| "Aspetta un attimo" | **Pausa** | Il meccanismo di pausa di oggi, con lo stato salvato | Restano |
| "Lascia stare" | **Annulla** | `cancel_requested`, l'esecutore si ferma al prossimo punto di controllo, poi `canceled`. Il riassunto dice cosa era già stato fatto | **Restano**, e il riassunto lo dice |
| "Annulla quello che hai fatto" | **Torna indietro** | Per ogni effetto, in ordine inverso, l'operazione inversa dichiarata dal tool (per esempio `calendar_delete_event` con l'uid creato). Passa dal registry, con approvazioni e audit | Disfatti dove c'è un'inversa; gli altri elencati come "da sistemare a mano" |

Le regole che rendono possibile il ritorno indietro (il pattern della transazione compensativa, [ricerca 2.3](TASKS_RESEARCH.md#23-semantics-modify-restart-cancel-revert-synthesis)):

- **Ogni tool che scrive dichiara se è reversibile e qual è la sua inversa**, accanto al livello di rischio di oggi. I tool di Proxmox hanno già le dichiarazioni di rollback; il calendario e gli altri tool interni no.
- **Le inverse sono idempotenti**: se la creazione dell'evento è già stata annullata, ripeterla non fa danni.
- **Punti di non ritorno.** Un passo irreversibile e di peso (una mail inviata, un messaggio pubblicato) chiede conferma **prima** di essere eseguito, anche dentro un task in background. È la regola delle approvazioni di oggi, estesa con "irreversibile" come motivo.
- **Il rollback passa dal registry**, non direttamente dal client MCP come oggi ([ISS-43](../status/02-ISSUES.md#iss-43)).

**A quale task si riferisce un messaggio.** In ordine:
1. un gesto esplicito: il pulsante sulla scheda del task, la risposta a un messaggio del task su Telegram, `/task` seguito dal numero;
2. se c'è un solo task attivo nella conversazione e il messaggio è chiaramente un comando su di esso (annulla, aspetta, aggiungi), il router lo riconosce: gli si passa la lista dei task attivi, ed è una chiamata che fa già;
3. altrimenti il manager chiede: "Ti riferisci al calendario o alla ricerca dei voli?".

Mai un'azione distruttiva (annulla, torna indietro) su un'interpretazione incerta.

### 5.6 Il contesto per l'esecutore

Il manager tiene la conversazione, la memoria, l'elenco dei task e i canali. L'esecutore riceve un **brief autosufficiente**: è il modello dei subagent di Claude Code e delle Managed Agents ([ricerca 3](TASKS_RESEARCH.md#3-background-sub-agents-in-practice-what-the-manager-holds-and-what-the-worker-gets)).

| Parte del brief | Esempio |
| :--- | :--- |
| Obiettivo | "Aggiungi al calendario i tre appuntamenti della settimana" |
| Fatto quando | "Tre eventi creati, nessun duplicato; riepilogo con data e ora". Per i task lunghi è una rubrica, come gli "outcomes" delle Managed Agents |
| Contesto | I fatti di memoria pertinenti, già filtrati per il livello che l'esecutore può ricevere; i messaggi da cui nasce la richiesta; per un progetto, i file della sua cartella |
| Strumenti e limiti | Registry permessi, budget, provider, cosa richiede conferma |
| Risposta attesa | Un riassunto breve, gli effetti con le loro inverse, gli artefatti. Mai la trascrizione intera nel contesto del manager |

Per un task `act` semplice il brief è la richiesta più la memoria del turno, come oggi, senza una chiamata al modello in più. Il builder di brief (iniziativa "prompt assistant" del workspace) serve davvero solo per i progetti e gli esecutori esterni.

### 5.7 I progetti

Un progetto è per il lavoro "ad alto impatto e a lungo termine": si capisce prima cosa fare, in che ordine e con quali informazioni, poi si esegue.

| Fase | Cosa produce | Chi la fa avanzare |
| :--- | :--- | :--- |
| **Bozza** | Obiettivo e vincoli, dalla conversazione | Il manager |
| **Ricerca** | Note in `research/`: web, file, memoria. Un task per ogni domanda aperta | Task di tipo `ask` in background |
| **Contesto** | `brief.md` con tutto ciò che servirà a chi esegue | Task, con revisione dell'utente |
| **Piano** | `plan.md` e l'elenco dei task con le dipendenze (`depends_on`, come i passi del piano di oggi), ciascuno con il suo esecutore | Task `plan` |
| **Approvato** | Il via dell'utente: niente parte prima | L'utente |
| **In esecuzione** | I task partono quando le loro dipendenze sono finite, uno per provider locale alla volta | Lo scheduler dei task |
| **Verifica, fatto** | Il confronto con il "fatto quando" del brief e il rapporto finale | Task di verifica, poi l'utente |

**Dove vive.** In tutti e due i posti, ciascuno per quello che sa fare meglio ([ricerca 5](TASKS_RESEARCH.md#5-projects-planning-workspaces-and-task-graphs)):

- **Database:** stato, fasi, grafo dei task, chi ha preso cosa. Si interroga da ogni canale ("a che punto è il progetto?") e manda le notifiche.
- **Cartella di file:** `README.md` (obiettivo), `brief.md`, `plan.md`, `research/`, `tasks/<id>/brief.md` e `report.md`. Un agente esterno lavora dentro la cartella, o in un worktree git se il progetto è codice. Il nostro agente la legge e la scrive con tool dedicati, solo dentro di essa. Una sezione "Progetti" nella Web UI mostra fasi, task e file.
- **Il legame con il workspace:** la cartella sta nei dati del backend; un progetto di codice è collegato a un repository del workspace (`repo` + ramo). È lì che il runner esterno clona e lavora: è il punto in cui questa proposta incontra il "start a project from the phone" della roadmap del workspace.

### 5.8 Canali e voce

| Canale | Mentre il task lavora | Alla fine |
| :--- | :--- | :--- |
| Web UI | Scheda del task nella conversazione con i passi dal vivo (`task_events`), pulsanti Pausa, Annulla, Torna indietro. Pannello "Attività" con tutti i task | La risposta compare nella conversazione come messaggio dell'agente |
| Telegram | Messaggio con lo stato e i pulsanti. Una risposta a quel messaggio è una nota per il task | Notifica con il riassunto, se il livello lo permette; altrimenti "il task X è finito" con il link (la regola di C3) |
| Voce (Home Assistant) | Conferma parlata immediata ("ok, ci penso io"); la conversazione continua | Annuncio (`assist_satellite.announce`) se l'utente non sta parlando, altrimenti alla fine della sua frase; una domanda con `ask_question`. Copia del risultato su Telegram o nella Web UI ([ricerca 4](TASKS_RESEARCH.md#4-voice-agents-and-long-running-tools)) |
| Occhiali, orologio | Una riga di stato | Una riga, il dettaglio altrove |

Le approvazioni chieste da un task vanno al canale di partenza, con la scadenza del canale: è il lavoro della fase C2, che diventa più urgente.

### 5.9 Sensibilità dei dati

- Il task porta l'etichetta del turno che lo ha creato, e la alza con ciò che legge, come oggi il turno.
- Il brief verso un esecutore è un'**uscita**: un esecutore esterno è una destinazione con il suo livello ammesso, come un provider cloud. Il brief si costruisce solo con ciò che quella destinazione può ricevere (lo stesso filtro della memoria richiamata proposto il 28/11).
- Notifiche e riassunti passano lo stesso controllo dei canali.
- Un task in background non gira mai in modalità `dangerous`, e ciò che di solito chiede conferma la chiede anche lì.

### 5.10 Limiti

Valori di base, modificabili dalla Web UI come le altre impostazioni a runtime (fase R):
- un task alla volta per provider locale;
- budget per task (passi, durata, costo sui provider cloud);
- scadenza delle domande senza risposta;
- task `failed` o `canceled` conservati 30 giorni, come le run delle automazioni.

## 6. Come si inserisce nel resto

| Piano esistente | Rapporto |
| :--- | :--- |
| Fase F (agente affidabile) | Checkpoint e ripresa sono la base del task; il task aggiunge solo la vita indipendente dal turno |
| Fase C (canali): C2 approvazioni, C3 notifiche | **Prerequisiti dei task su Telegram.** C3 diventa "notifica di fine task e di fine run", non solo di run |
| Automazioni | Una run è un esecutore. Il task avviato dalla chat sostituisce il `trigger_automation_run` sincrono |
| Fase P (provider) | La scelta del provider per chiamata decide l'esecutore cloud (opzione C di 5.2); il semaforo dell'opzione A si mette dove si sceglie il provider |
| Fase R (impostazioni dalla Web UI) | I limiti di 5.10 sono impostazioni a runtime |
| Memoria | Il registro di un task finito diventa un episodio, come oggi le esecuzioni. Il filtro della memoria per livello (proposta del 28/11, da decidere) serve anche al brief |
| Workspace 02, coding agents | Il runner del brief 02 è l'esecutore `external`. I suoi strumenti `start`, `status`, `result`, `cancel` sono esattamente l'interfaccia dell'esecutore |
| Workspace 05, voce | La conferma immediata e l'annuncio dipendono dai task: un turno vocale non può aspettare 45 s |
| Workspace 07, prompt assistant | Il builder di brief per progetti ed esecutori esterni |
| Workspace 01, parte D | "Avvia un progetto dal telefono" è un progetto con un repository collegato e il primo task a un esecutore esterno |

## 7. Problemi trovati durante la lettura

Registrati in [02-ISSUES.md](../status/02-ISSUES.md). Si correggono comunque, anche senza i task:

| Issue | Cosa |
| :--- | :--- |
| [ISS-41](../status/02-ISSUES.md#iss-41) | Un messaggio mandato mentre un turno lavora viene salvato ma non elaborato. Telegram lo scarta |
| [ISS-42](../status/02-ISSUES.md#iss-42) | Lo stop non ferma il piano (`_PlanRun.advance` non lo controlla), e dopo lo stop il grafo arriva comunque in fondo; `timeout_seconds` delle modalità non è letto da nessuno. Risolta il 24/12/2026 |
| [ISS-43](../status/02-ISSUES.md#iss-43) | Il rollback del piano chiama il client MCP direttamente, senza registry, controlli e audit |
| [ISS-44](../status/02-ISSUES.md#iss-44) | L'annullamento di una run durante l'ultimo step è sovrascritto da `completed`; la Web UI non ha un pulsante per annullare una run |
| [ISS-45](../status/02-ISSUES.md#iss-45) | `trigger_automation_run` esegue la run dentro il turno della chat ed eredita lo stop della chat |

Già aperte e toccate da questa proposta: [ISS-34](../status/02-ISSUES.md#iss-34), [ISS-35](../status/02-ISSUES.md#iss-35), [ISS-36](../status/02-ISSUES.md#iss-36), [ISS-37](../status/02-ISSUES.md#iss-37).

## 8. Ordine di costruzione proposto

| Passo | Contenuto | Misura di uscita | Dimensione |
| :--- | :--- | :--- | :--- |
| **T0. Nessun messaggio perso** | Coda per thread al posto del controllo non atomico (ISS-41), Web UI che lascia scrivere durante un turno, Telegram che mette in coda invece di scartare; ISS-37 e ISS-42 | Un secondo messaggio durante un turno ottiene risposta, su Web UI e Telegram | S |
| **T1. Task del nostro loop** | Tabelle `tasks` e `task_events`, esecutori `local_loop` e `automation`, `act`/`plan` delegati dal router, risposta immediata senza modello, scheda e pannello "Attività" nella Web UI, semaforo con precedenza alla conversazione (5.2 A), eventi dei passi (ISS-34) | Durante un task di 60 s una domanda `chat` riceve risposta entro la fine della chiamata in corso del task, più il suo tempo | M |
| **T2. Comandi sui task** | Precisa, pausa, annulla dalla Web UI e da Telegram, con il riconoscimento del task (5.5); notifiche di fine task (insieme a C3) e approvazioni da canale (C2) | Le quattro operazioni provate dal vivo su un task di calendario | M |
| **T3. Effetti e ritorno indietro** | Reversibilità e inverse dichiarate dai tool interni (calendario per primo), rollback tramite registry (ISS-43), conferma dei passi irreversibili | "Annulla quello che hai fatto" toglie gli eventi creati, e l'audit lo registra | S–M |
| **T4. Progetti** | Tabella `projects`, cartella di file, fasi, grafo dei task, sezione "Progetti" nella Web UI, tool di lettura e scrittura limitati alla cartella | Un progetto reale portato dalla bozza al piano approvato | L |
| **T5. Esecutori esterni** | Esecutore `external` sul runner del brief 02 (ACP), brief dalla cartella del progetto, uscita controllata dalla sensibilità | Un task di codice da Telegram che restituisce un ramo con un diff verificato | L, con il runner |
| **T6. Voce** | Conferma e annuncio per Home Assistant (fase C5) | Misurata con la voce vera | M |

T0 è utile da solo e non dipende da nessuna decisione. T1 e T2 insieme risolvono il caso reale del calendario. T4 e T5 sono l'orizzonte e vanno ripresi con una misura dell'uso di T1–T3.

## 9. Decisioni da prendere

1. **Cosa diventa un task.** Proposta: `act` e `plan` sempre, tranne una lista di tool brevi; `chat` e `ask` inline. In alternativa, solo su richiesta esplicita o solo sopra una durata stimata.
2. **La GPU.** Si parte con la precedenza alla conversazione (5.2 A)? Si misurano due slot sul modello principale (B)? Quest'ultimo è un cambio sul server dei modelli.
3. **Quanti task insieme.** Proposta: uno per provider locale, più quelli sui provider cloud che il livello dei dati permette.
4. **Dove vivono i progetti.** Proposta: stato nel database e contesto in una cartella nei dati del backend, con un repository del workspace collegato per i progetti di codice. In alternativa, solo il database, o solo file nel workspace.
5. **Esecutori esterni e conti.** Le regole dei fornitori (ricerca 6, verificata il 30/11/2026):
   - Claude Code non presidiato va su Bedrock o con una chiave API, non sull'abbonamento;
   - agy dichiara che "wrapping `agy` inside third-party … applications" non è supportato con i piani consumer, e indica una chiave API Gemini;
   - Codex consiglia una chiave API per l'automazione.

   È una scelta di costo e di conto, da fare quando si arriva a T5.
6. **Ordine rispetto al resto.** Proposta: T0 subito; T1–T2 prima di C2–C3, o insieme, perché le notifiche servono ai task; R2 dopo.

### Decisioni prese

Il 30/11/2026 il maintainer ha accettato le raccomandazioni:

| # | Decisione |
| :--- | :--- |
| 1 | `act` e `plan` diventano task, tranne una lista di tool brevi; `chat` e `ask` restano nel turno |
| 2 | Precedenza alla conversazione sulla GPU (5.2 A); in più una misura di `--parallel 2` sul modello principale, con la configurazione ripristinata dopo la prova |
| 3 | Un task alla volta per provider locale, più quelli che il livello dei dati permette sui provider cloud |
| 4 | Progetti: stato nel database, contesto in una cartella, repository collegato per il codice. Da confermare a T4 |
| 5 | Conti per gli esecutori esterni: **gli abbonamenti dell'utente** (Claude, Google per agy, grok.com), non chiavi API o provider cloud, con le CLI sulla macchina del workspace (decisione del maintainer del 30/11/2026, che sostituisce l'orientamento verso Bedrock). Design: [T5_DESIGN.md](T5_DESIGN.md) |
| 6 | T0 subito, con le correzioni di ISS-42, ISS-43, ISS-44, ISS-37 e ISS-45 |

Lo stesso giorno, per la memoria: prima il filtro della memoria richiamata secondo il livello ammesso dal provider, poi il classificatore delle etichette in modalità "proposte".

## 10. Alternative scartate

- **Un secondo agente "manager" con il suo modello, sempre caricato.** Con un solo modello alla volta sulla GPU, lo scambio tra i due modelli costerebbe più dell'attesa che toglie.
- **Interrompere il turno in corso a ogni nuovo messaggio** (strategia `interrupt`). Perde lavoro fatto e confonde la conversazione; resta disponibile come comando esplicito (`/stop`).
- **Un protocollo di rete (A2A) tra manager ed esecutori interni.** Complessità senza vantaggi finché stanno nello stesso processo.
- **Solo file per i task** (come le liste di task dei coding agent). Non si interrogano da Telegram o dalla voce e non mandano notifiche; restano come vista del progetto per gli agenti esterni.
