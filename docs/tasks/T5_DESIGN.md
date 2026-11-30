# T4 e T5 — Progetti ed esecutori esterni in abbonamento: design

**Data:** 30 novembre 2026
**Stato:** proposta. Le decisioni prese sono nella [sezione 2](#2-decisioni); quelle che servono al maintainer sono nella [sezione 8](#8-da-decidere).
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
| 2 | Il runner sta sulla macchina del workspace, dove le CLI sono installate e autenticate | 30/11/2026, maintainer (proposta) |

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

- **La cartella.** Una cartella di progetto nel workspace, `agent-projects/<slug>/` (nome da decidere, sezione 8), con:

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

1. **agy nonostante le condizioni consumer?** In alternativa, agy solo da una sessione presidiata (come oggi) e, per l'agente, solo Claude Code e Grok.
2. **Il nome e il posto della cartella dei progetti nel workspace.** Una categoria nuova alla radice (le regole del workspace lo vietano salvo eccezioni decise dall'utente) oppure sotto `progetti/`.
3. **Il livello delle destinazioni `executor:*`.** Proposta: `internal`, perché il codice e il workspace vanno già a questi servizi nell'uso di tutti i giorni; `private` mai senza conferma.
4. **I limiti di quota**, per esempio 1 job alla volta per CLI e 10 job al giorno.
