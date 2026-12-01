# T4 e T5 — Progetti ed esecutori esterni in abbonamento: design

**Data:** 30 novembre 2026
**Stato:** decisioni prese ([sezione 2](#2-decisioni), [sezione 8](#8-da-decidere)). Costruiti il runner (R1), T5a, T4a, T5b e T4b ([T5A](T5A_CONTRACT.md), [T4A](T4A_CONTRACT.md), [T5B](T5B_CONTRACT.md), [T4B](T4B_CONTRACT.md)), verificati dal vivo il 1/12/2026; resta T4c (ricerca automatica, canali).
**Contesto:** passi T4 e T5 di [TASKS_DESIGN.md](TASKS_DESIGN.md#8-ordine-di-costruzione-proposto). Questo documento è generico: dove gira il runner in questa installazione e come è configurato stanno nella documentazione privata dell'installazione, non in questo repository.

---

## 1. In breve

- **Il runner.** Gli agenti esterni (Claude Code, Antigravity/agy, Grok CLI) girano su una **macchina del workspace**: un container con il checkout di tutti i repository e le CLI installate e autenticate **con gli abbonamenti dell'utente**. L'agente li comanda attraverso un piccolo servizio su quella macchina, il **runner**.
- **Gli stessi wrapper.** Il runner usa gli stessi wrapper con cui oggi una sessione di Claude Code delega a Grok e ad agy, con le stesse regole già imparate:
  - nessun terminale per agy;
  - niente shell né MCP per Grok;
  - niente `--yolo`;
  - niente `work/` senza autorizzazione;
  - il rapporto dell'esecutore è un'affermazione, non un risultato.

  Per Claude Code si aggiunge un wrapper equivalente.
- **Per l'agente il runner è un esecutore `external`** (T1, punto 5.4): i suoi task diventano job del runner, con stato, eventi, note, annullamento e risultato.
- **I progetti (T4) vivono nel workspace:** una cartella per progetto, che gli agenti esterni aprono come directory di lavoro, e il loro stato nel database dell'agente.

## 2. Decisioni

| # | Decisione | Data |
| :--- | :--- | :--- |
| 1 | Gli agenti esterni girano con gli **abbonamenti** dell'utente (Claude, Google per agy, grok.com), non con chiavi API o provider cloud | 30/11/2026, maintainer |
| 2 | Il runner sta sulla macchina del workspace, dove le CLI sono installate e autenticate | 30/11/2026, maintainer  |
| 3 | Si usano tutti e tre: Claude Code, agy e Grok CLI, nonostante l'area grigia di agy (2.1) | 30/11/2026, maintainer |
| 4 | Il livello delle destinazioni `executor:*` è `internal` per ora | 30/11/2026, maintainer |
| 5 | Limiti iniziali scelti da Claude, **modificabili dalla Web UI** come le altre impostazioni, da rivedere con l'uso reale: 1 job alla volta per CLI, 2 in tutto; 10 job al giorno per CLI; 45 minuti al massimo per job. Il runner ha in più un tetto suo nella configurazione della macchina, che la Web UI non può superare | 30/11/2026 |
| 6 | Il codice del runner sta nel repository dell'agente (`runner/`), gira sulla macchina del workspace da un clone separato da quello in cui lavorano gli agenti | 30/11/2026, Claude (architettura) |

### 2.1 Le condizioni d'uso, verificate il 30/11/2026 ([ricerca, sezione 6](TASKS_RESEARCH.md#6-headless-and-unattended-use-policies-current-sourced))

| CLI | Cosa dicono le condizioni | Rischio |
| :--- | :--- | :--- |
| Claude Code (`claude -p`) | L'accesso con l'abbonamento è per "ordinary use of Claude Code"; i limiti del piano presuppongono un uso "ordinary, individual". `--bare` non usa le credenziali dell'abbonamento: quindi **senza** `--bare` | Uso personale e individuale: coerente. Il volume conta: un agente che lancia sessioni da solo può consumare la quota settimanale |
| agy (`agy -p`) | La modalità headless è "intended for direct scripting and CI workflows"; "Wrapping `agy` inside third-party coding agents or applications … is not supported under consumer plans" | **Il più delicato:** l'agente è un'applicazione che lo avvolge. "Non supportato" non vuol dire vietato, ma è un'area grigia da accettare consapevolmente |
| Grok CLI | Non verificato nella ricerca | Da verificare prima di costruire |

## 3. Il runner

```
agente (backend) ──HTTP, token──► runner (macchina del workspace)
                                   ├─ job store (SQLite): stato, eventi, note, risultato
                                   ├─ una git worktree per job (mai il ramo di default)
                                   ├─ wrapper: claude-delegate, agy-delegate, grok-delegate
                                   └─ CLI autenticate con gli abbonamenti dell'utente
```

- **Interfaccia.** API HTTP sulla rete locale, con un token condiviso salvato fra le credenziali dell'agente:

  | Endpoint | Funzione |
  | :--- | :--- |
  | `POST /jobs` | Crea un job: agente, repository o cartella di progetto, brief, limiti; risponde con `job_id` |
  | `GET /jobs/{id}` | Stato ed eventi |
  | `GET /jobs/{id}/stream` | SSE degli eventi |
  | `POST /jobs/{id}/notes` | Note per il job |
  | `POST /jobs/{id}/cancel` | Annulla il job |

  Gli stati sono gli stessi dei task dell'agente (A2A).

  Lo stesso servizio può esporre più avanti le stesse funzioni come server MCP, perché una sessione di Claude Code sul PC lo usi a mano. Non serve per partire.
- **Un job, una worktree.** Il job lavora su un ramo `agent/<job_id>` in una worktree. Alla fine il runner:
  - esegue i test del repository, se dichiarati, e ne riporta l'output vero;
  - riporta il diff (statistiche e patch);
  - chiude la worktree.

  **Non fa push:** decide l'utente, dalla Web UI, con "Pubblica il ramo" (T5b).
- **Sicurezza della macchina.** La sicurezza sta in queste regole:
  - **Niente infrastruttura:** le CLI non devono raggiungere strumenti dell'infrastruttura. Su quella macchina la configurazione MCP dell'utente punta all'aggregatore MCP che include gli strumenti del server Proxmox. Il wrapper di Claude Code usa quindi `--strict-mcp-config` con una configurazione vuota, quello di Grok nega MCP come oggi, e agy non riceve server MCP.
  - **Niente segreti:** nessuna credenziale dell'infrastruttura sulla macchina. Le credenziali delle CLI restano quelle degli abbonamenti, scritte dal login interattivo dell'utente.
  - **Un utente senza privilegi** (niente `sudo`) e confini del workspace: `work/` rifiutato dai wrapper salvo autorizzazione per repository, `AGENTS.md` mai modificati (controllo sul diff, come per agy oggi).
  - **Permessi delle CLI:** modifica di file solo dentro la worktree. Comandi della shell, quando servono, da un elenco esplicito per repository (per esempio `make test`). Mai `--dangerously-skip-permissions` o `--yolo`.
- **Note e annullamento.**
  - **Annullare:** ferma il processo della CLI (SIGINT, poi SIGTERM).
  - **Note, Claude Code:** si ferma la sessione e la si riprende con `--resume <session>` e la nota come prompt.
  - **Note, agy e Grok:** si accodano e diventano un secondo prompt alla fine del primo.
- **Quota.** Un job alla volta per CLI, con un limite di durata e uno di job al giorno per CLI, impostabili. Il runner riporta per ogni job il tempo e, dove la CLI lo dice, il consumo.

## 4. L'esecutore `external` nell'agente (T5)

- **Il brief.** Quando un task è per un agente esterno (deciso dall'utente, o proposto dal manager e confermato), l'agente scrive il brief:
  - obiettivo;
  - "fatto quando";
  - file e cartelle;
  - limiti;
  - cosa non fare.

  Il brief è un'**uscita di dati verso un servizio esterno**: la destinazione `executor:<cli>` ha un livello come un provider cloud, e il brief si costruisce con il filtro della memoria (SENSITIVITY_DESIGN 9.7).
- **Il task in attesa.** Il task segue il job del runner: eventi, note, annullamento e risultato. Il risultato è il rapporto della CLI, più l'esito vero dei test e il diff, che l'agente mostra come effetto.
- **Ritorno indietro (T3).** Un job lascia solo un ramo locale. L'inversa è "cancella il ramo e la worktree", con conferma.
- **Approvazioni.** Ciò che la CLI chiederebbe all'utente, con le CLI che hanno un canale per farlo (Claude Code con `--permission-prompt-tool`), diventa una richiesta di approvazione dell'agente. Le altre CLI hanno permessi fissi decisi dal wrapper.

## 5. I progetti (T4)

- **La cartella.** Una cartella di progetto nel workspace, `agent-projects/<slug>/` (repository dedicato, sezione 9), con:

  | File | Contenuto |
  | :--- | :--- |
  | `README.md` | Obiettivo |
  | `brief.md` | Il contesto per chi esegue |
  | `plan.md` | Il piano |
  | `research/` | Le ricerche |
  | `tasks/<id>/brief.md`, `report.md` | Brief e rapporto di ogni task |

  Per un progetto di codice, il riferimento al repository e al ramo.
- **Chi legge e scrive la cartella.**
  - **Gli agenti esterni** vi lavorano direttamente: la cartella è la loro directory di lavoro, o un riferimento nel brief.
  - **L'agente** la legge e la scrive attraverso il runner (`GET/PUT /projects/{slug}/files/...`), limitato a quella cartella.
- **Lo stato** (fasi, grafo dei task, chi ha preso cosa) sta nel database dell'agente, come da decisione 4 di TASKS_DESIGN. La cartella è il contesto; il database dice a che punto si è.
- **Le fasi** sono quelle di TASKS_DESIGN 5.7. La ricerca e il piano possono girare sull'agente locale o su un esecutore esterno, a scelta per progetto.

## 6. Ordine di costruzione

| Passo | Contenuto | Serve il maintainer |
| :--- | :--- | :--- |
| **R0. Macchina pronta** | Workspace aggiornato, CLI installate (manca Grok), login con gli abbonamenti, wrapper `claude-delegate` e regole MCP verificate a mano | Sì: i login interattivi |
| **R1. Runner** | Servizio con job store, worktree, wrapper, test, diff, annullamento, limiti; provato a mano | No |
| **T5a. Esecutore `external`** | Brief, destinazione `executor:*` con il livello, task che segue il job, risultato con diff e test | Il livello delle destinazioni `executor:*` (come per Bedrock) |
| **T4a. Progetti** | Cartella, file attraverso il runner, fasi, sezione "Progetti" nella Web UI | Il nome della cartella |
| **T5b. Pubblica il ramo** | Push del ramo dalla Web UI, con conferma | No |

## 7. Rischi

- **Le condizioni d'uso.** Vedi 2.1: per agy è un'area grigia dichiarata; per Claude Code conta il volume.
- **La quota.** Un errore che lancia job in ciclo consuma l'abbonamento. Mitigazione: i limiti del runner, e ogni job nasce da un task che l'utente vede.
- **La macchina è il confine.** Un prompt ostile (da una pagina web letta nel brief) può chiedere alla CLI di fare danni. Il contenuto non attendibile entra nel brief solo marcato come tale. Cosa la CLI può toccare è deciso dai permessi del wrapper e dall'assenza di credenziali, non dal prompt.

## 8. Da decidere

Nulla. **La cartella dei progetti (T4)** è decisa (utente, 30/11/2026): opzione A, un repository privato dedicato, una cartella per progetto. Le opzioni considerate sono nella [sezione 9](#9-la-cartella-dei-progetti-opzioni).

## 9. La cartella dei progetti: opzioni

Serve un posto dove gli agenti esterni lavorano (directory di lavoro), che l'agente legge e scrive tramite il runner, che l'utente può aprire dal PC, e che segue le regole del workspace (niente file nuovi nella radice salvo eccezioni decise dall'utente; ogni repository è nel manifest).

| Opzione | Come | A favore | Contro |
| :--- | :--- | :--- | :--- |
| **A. Repository dedicato** `progetti/agent-projects`, una cartella per progetto | Un repository git privato, nel manifest con il profilo `full`; il runner fa commit dei file di progetto e (solo questo repository) push | Storico di ogni brief e piano; arriva su ogni dispositivo con `workspace sync`; si legge e si corregge dal PC; nessuna eccezione alle regole | Un repository in più; i file passano da GitHub (privato), come il resto del workspace |
| B. Cartella semplice `progetti/agent-projects/` senza git | Una directory sotto `progetti/` | Nessun repository da creare | Niente storico, niente sincronizzazione fra dispositivi: esiste solo sulla macchina del workspace |
| C. Nuova categoria alla radice `agent-projects/` | Come A o B, ma alla radice, accanto a `progetti/` e `work/` | Visibile come concetto di primo livello | Richiede un'eccezione alla regola 9 del workspace e l'aggiornamento della mappa in `AGENTS.md` |
| D. Dentro ogni repository di codice (`docs/projects/<slug>/`) | Il progetto vive nel repository che cambia | Contesto accanto al codice, utile agli agenti nel repository | Va bene solo per progetti di codice; un progetto che tocca più repository o nessuno non ha casa |

**Raccomandazione: A, più D come collegamento.** Il progetto vive in `progetti/agent-projects/<slug>/`; un progetto di codice indica il repository e il ramo nel suo `README.md`, e i task di codice lavorano nel repository vero (in una worktree), con il brief che punta alla cartella del progetto. Il repository dei progetti è l'unico in cui il runner può fare push, per tenere i dispositivi allineati; nei repository di codice il push resta una scelta dell'utente (T5b).
