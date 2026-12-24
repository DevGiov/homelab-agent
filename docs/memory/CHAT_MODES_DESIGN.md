# Conversazioni isolate, pulite e in incognito

Deciso dal maintainer il 24/12/2026. Stato: backend fatto (sezioni 1-5), provato dai test con un modello finto. L'interfaccia (sezione 6) si costruisce a parte. Restano le prove dal vivo (sezione 7).

L'incognito di prima era una cosa sola e incompleta: non salvava niente, ma il modello poteva ancora chiamare `recall_memory` e `search_conversations` (stanno nel nucleo dei tool, sempre inviati), e a ogni messaggio dimenticava quelli precedenti della stessa chat. Adesso sono due blocchi separati e combinabili, più l'incognito che li ha entrambi e non salva.

| Modalità | Cosa blocca | A cosa serve |
| :--- | :--- | :--- |
| **Isolata** (`isolated`) | L'uscita: niente di questa conversazione arriva alle altre | Ipotesi, prove, informazioni false dette apposta |
| **Pulita** (`clean`) | L'entrata: niente delle altre conversazioni arriva qui | Una risposta non influenzata da ciò che si è detto altrove |
| **Incognito** (`incognito`) | Entrambe, e la conversazione non si salva | Una domanda di passaggio |

Tutte e tre ricordano i messaggi della conversazione stessa.

## 1. Dove sta lo stato

- `isolated` e `clean` sono proprietà della **conversazione**: colonne di `thread_metadata` (`ensure_columns`, NULL = no).
- `incognito` resta un campo della richiesta: non c'è una conversazione salvata a cui attaccarlo. Un turno in incognito si comporta come `isolated` e `clean`.
- Un posto solo risponde alla domanda: `app/memory/chat_modes.py`.

```python
@dataclass(frozen=True)
class ChatModes:
    isolated: bool = False
    clean: bool = False

def of_thread(thread_id) -> ChatModes                 # dalla tabella
def of_state(state) -> ChatModes                      # turno del grafo: incognito, poi la conversazione
def current(thread_id=None) -> ChatModes              # ciò che gira adesso: incognito, poi la conversazione
def set_modes(thread_id, *, isolated=None, clean=None) -> ChatModes
def isolated_threads() -> Set[str]                    # per i lettori che scorrono più conversazioni
def visible(origin, thread_id=None) -> bool           # ciò che è nato in `origin` si legge da qui?
def refusal(tool_name, thread_id=None) -> Optional[str]   # perché il tool non si esegue qui
def offered_tools(tools, thread_id=None) -> list      # i tool da mandare al modello
def incognito_turn() -> bool                          # contextvar del turno in incognito
```

Un **task** in background eredita le modalità della conversazione da cui nasce. La sua chiave `task:<id>` si risolve nella conversazione quando serve, non si copiano.

Se una conversazione isolata viene eliminata, in `thread_metadata` resta il segno `isolated`. I suoi task finiti restano in elenco, e senza il segno le altre conversazioni li leggerebbero.

## 2. Isolata: cosa non esce

| Lettore | Regola | Dove sta |
| :--- | :--- | :--- |
| Consolidamento notturno e a mano (`consolidate_messages`, `pending`) | Salta le isolate. Si controlla a ogni scrittura: isolata mentre la si legge, non scrive e non smentisce più nulla, e il segno di dove era arrivata resta fermo | `memory_consolidation._consolidable_threads`, `_read_block`, `_stop_if_isolated` |
| Episodi (anche dei task) | Non si salvano | `nodes/respond.remember_turn` |
| Distillazione delle procedure | Non si propone, anche se la si isola mentre il modello lavora | `procedure_distillation.distill` |
| `propose_procedure` | Non si offre, e se arriva si rifiuta | `chat_modes.refusal`, `offered_tools`, `registry/manager` |
| `search_conversations` da un'altra conversazione | Esclude le isolate, anche per `thread_id`, prima del limite dei risultati. Dentro l'isolata trova i suoi messaggi | `hybrid_search.search_messages` |
| Tool sui task (elenco, dettaglio, nota, stop) e stato dei lavori in una chiamata | I lavori nati in un'isolata non si vedono | `tasks_tool`, `chat_modes.visible` |
| `project_read` | Non dà i lavori nati in un'isolata: né il motivo delle loro voci del piano, né i file sotto `tasks/<id>/` (in elenco, in lettura e negli eventi) | `projects_tool`, `chat_modes.visible` |
| «Nuova dal riepilogo» | La conversazione nuova eredita le due modalità | `routes/thread_context` |
| Conversazione eliminata | Il segno `isolated` resta (sezione 1) | `routes/threads` |

Leggono solo la propria conversazione, quindi non serve una regola: router e messaggi recenti, riassunto e «Compatta ora», provenienza degli argomenti, revisore della modalità auto, ripresa dopo un'approvazione, piano appena mostrato. In incognito leggono la memoria del processo (sezione 4).

Vanno alla persona, non a un'altra conversazione, e restano: notifiche di fine lavoro e di approvazione (anche dette in chiamata), `/tasks` dei canali, e le pagine dell'interfaccia (conversazioni, memoria, audit, approvazioni, task).

Non sono conversazioni, e restano: calendario, documenti, progetti, automazioni, artefatti, tool MCP. Un'isolata ci scrive solo con la conferma qui sotto.

**Azioni.** Un'azione con effetti fuori dalla conversazione (calendario, progetti, automazioni, documenti salvati, tool MCP che cambiano qualcosa) da un'isolata lascia una traccia che le altre leggono. Quindi chiede **sempre** conferma, in ogni modalità di sicurezza, `auto` e `dangerous` comprese, e il revisore non la decide da solo. Il motivo mostrato: «Chat isolata: questa azione lascia una traccia fuori da qui.» L'utente può approvare, anche «per questa chat»: vale il principio che un'azione non si blocca mai senza possibilità di approvarla. Le letture, la ricerca web e la sandbox Python seguono le regole di sempre.

Come è fatta la regola:

- Sta in `policy.enforce_guardrails`, chiamata da `registry/manager` per ogni esecuzione, prima di `dangerous` e prima del revisore. Vale anche per i task nati nella conversazione.
- «Ha effetti fuori» lo dice `policy.leaves_trace` dai metadati: il comando per un tool shell, la categoria per i tool di questo codice, il rischio scelto e le annotazioni per quelli MCP. Se non lo dicono, sì.
- Vale il permesso «per questa chat». Il permesso «per sempre» no: non è stato dato per questa chat.
- Con il permesso, un testo letto da fuori negli argomenti fa richiedere la conferma, come altrove.
- Le chiamate che lasciano traccia non vanno in parallelo (`agent_loop`): un turno si sospende solo su una chiamata singola.
- Le compensazioni (rollback di un passo già approvato) non richiedono conferma.

**Codice senza sandbox.** Se la sandbox non c'è, Python può partire sul server solo con un permesso a parte, e da lì si scrive dove le altre conversazioni leggono. In un'isolata o in incognito vale soltanto il permesso dato «per questa chat» (o l'approvazione di quella chiamata): `dangerous`, il permesso «per sempre» e il revisore di `auto` non bastano (`registry/manager`).

**Lavori esterni.** `start_external_task` in un'isolata chiede conferma come ogni azione. Il lavoro che l'utente chiede dal modulo dell'interfaccia (`POST /v1/tasks/external`) è un suo atto esplicito e parte senza un'altra conferma; il lavoro resta dell'isolata, quindi le altre non lo vedono.

**Accenderla dopo.** Se la conversazione ha già lasciato fatti, episodi o procedure proposte in memoria, l'utente sceglie se tenerli o dimenticarli (`forget`, in `app/memory/forget.py`). «Dimenticare» toglie solo ciò che viene da questa conversazione, anche dagli indici vettoriale e delle parole.

- Restano: un fatto o una proposta detti anche in una conversazione non isolata o confermati a mano (`confirmed_by`), un fatto riscritto a mano, le procedure già approvate. Le conferme di altre conversazioni isolate non contano: detta solo in chat isolate, una cosa si dimentica quando lo si chiede all'ultima che la regge, anche se è nata altrove.
- I fatti che questa conversazione aveva superato o smentito tornano validi.
- Il segno del consolidamento torna a zero: se la conversazione torna normale, si rilegge dall'inizio.
- Se il consolidamento stava scrivendo, alla fine del blocco dimentica di nuovo ciò che ha scritto dopo la richiesta (`forget.times_asked`).
- Un fatto ripetuto altrove risulta confermato solo se il consolidamento lo scrive di nuovo e trova il doppione. Se il modello non propone nulla perché lo sa già, «dimentica» lo toglie.

**Spegnerla.** Da quel momento il consolidamento legge tutta la conversazione, anche i messaggi già scritti: l'interfaccia lo dice prima.

## 3. Pulita: cosa non entra

| Cosa | Regola | Dove sta |
| :--- | :--- | :--- |
| Profilo, fatti, episodi, piani modello nel prompt | Non entrano. Restano riassunto e messaggi recenti della conversazione | `nodes/retrieve_memory.retrieve_memory_node` |
| `recall_memory`, `search_conversations` | Non si inviano al modello (loop e piano). Se arrivano lo stesso si rifiutano, con un messaggio breve | `chat_modes.offered_tools`, `refusal`, `registry/manager` |
| Note approvate sui tool nel catalogo | Non entrano | `procedures.approved_tool_notes` |
| Tool sui task, stato dei lavori, `project_read` | Solo i lavori di questa conversazione | `chat_modes.visible` |

- Restano disponibili, perché sono dati e non conversazioni: calendario, documenti (`knowledge_search`), progetti, tool MCP. Il modello li usa solo se la richiesta li riguarda.
- Le impostazioni dell'assistente (nome, carattere, lingua) restano.

Si può accendere e spegnere in ogni momento: vale dal messaggio successivo.

## 4. Incognito

- I messaggi stanno **solo nella memoria del processo** (`app/memory/incognito_store.py`): stessa forma di `get_history` (ruolo, testo, etichetta di sensibilità decisa dal server), chiave il `thread_id`. Il server tiene anche il livello scelto dall'utente.
- Mai su disco, mai nei log:
  - checkpoint dei turni fermi su un'approvazione in memoria (`turn_checkpoints`);
  - richieste di approvazione non copiate nel database (`approvals`);
  - audit senza argomenti né risultato, metriche senza testo degli errori;
  - ogni riga di log del turno diventa «Turno in incognito: messaggio omesso» (`incognito_store.redact_logs`, attivato all'avvio).
- Limiti: 20 conversazioni, 200 messaggi l'una, 2 ore senza messaggi e poi si cancella. Un riavvio le perde. Con la conversazione vanno le sue richieste di approvazione e i permessi «per questa chat».
- `DELETE /v1/incognito/{thread_id}` la cancella subito: ferma il turno in corso, toglie i messaggi in coda e la sessione del turno, che ha domanda e risposta. La sessione va via anche quando finisce un turno di una conversazione nel frattempo cancellata o scaduta. Il client la chiama quando si apre un'altra conversazione.
- **Non si salva niente sotto il suo id.** Finché il server ce l'ha, ciò che scriverebbe su disco per quell'id risponde 409 `incognito`: un turno non in incognito (anche accodato), titolo, versioni, sensibilità, modalità, lavoro esterno dal modulo, approvazione senza il turno salvato. Una chiamata si rifiuta. `start_external_task` non si offre e, se arriva, si rifiuta: l'esito di un lavoro si scrive nella conversazione.
- **Rigenerare o modificare.** A **ogni** messaggio il client dice con `incognito_keep` quanti messaggi della conversazione mostra prima di quello che manda. Se il server ne ha di più dimentica il resto, con le richieste di approvazione ferme; se ne ha di meno (scaduta, servizio ripartito, un messaggio mai arrivato) la risposta porta `incognito_lost: true`.
  - Contano i messaggi dell'utente e dell'agente, in ordine. Per un messaggio accodato conta anche la risposta che manca a ciascun turno davanti. Contano anche quelli usciti per il limite dei 200.
  - Gli avvisi di errore non contano: il server non li tiene.
  - Un turno sospeso su un'approvazione conta due messaggi dell'agente: la richiesta e la risposta ripresa.
  - Un turno fermato tiene il testo già scritto con la nota dello stop.
- Nessun riassunto automatico: la finestra dei messaggi recenti resta tagliata al suo budget.
- Task in background, chiamata e canali esterni restano esclusi, come prima.

## 5. API

| Endpoint | Cosa |
| :--- | :--- |
| `POST /v1/chat` e lo streaming, `ChatRequest.isolated`, `ChatRequest.clean`: `Optional[bool]` | Come `sensitivity`: il valore si salva nella conversazione prima del turno; `None` lascia quello che c'è. Con `incognito` si ignorano |
| `ChatRequest.incognito_keep`: `Optional[int]` (>= 0) | Solo in incognito, mandato a ogni messaggio: quanti messaggi vengono prima di questo (sezione 4). `None` non toglie nulla |
| `ChatResponse.incognito_lost`: `true` o assente | Nella risposta sincrona e nell'evento finale dello streaming (`response`): il server ha meno messaggi di `incognito_keep`, quindi la risposta non ha visto tutta la conversazione |
| `POST /v1/tasks/external`, `isolated`, `clean`: `Optional[bool]` | Per una conversazione nuova: si salvano prima di tutto, come in `ChatRequest`. 409 `incognito` per una conversazione in incognito |
| Endpoint che salvano (chat e streaming non in incognito, `PATCH` del titolo e delle modalità, `title/generate`, versioni, `PUT` della sensibilità) | 409 `incognito` se l'id è di una conversazione in incognito che il server ha ancora. Dopo la scadenza o un riavvio il server non lo riconosce più |
| `GET /v1/threads` | Ogni elemento ha `isolated: bool` e `clean: bool`. Le conversazioni in incognito non si elencano |
| `GET /v1/threads/{id}` | Gli stessi due campi. Per un incognito risponde 200 con `is_active` e `queued` giusti, `messages` vuoto e `active_snapshot` nullo; `/stream` funziona come per le altre |
| `GET /v1/threads/{id}/modes` | `{"isolated": bool, "clean": bool, "remembered": int}`: `remembered` = fatti, episodi e procedure proposte che vengono solo da questa conversazione |
| `PATCH /v1/threads/{id}/modes` `{"isolated"?: bool, "clean"?: bool, "forget"?: bool}` | La stessa risposta, più `"forgotten": int`. `forget` conta solo insieme a `isolated: true`. 404 se la conversazione non esiste |
| `POST /v1/brief`, `clean: bool = False` | Per una conversazione ancora senza messaggi. La riscrittura legge solo i messaggi della conversazione stessa: niente memoria, profilo o altre chat, in ogni modalità. In incognito legge quelli in memoria, e non lascia log né testo nelle metriche |
| `DELETE /v1/incognito/{id}` | 204, anche se non c'era |

Una richiesta di approvazione nata dalla regola delle azioni ha il motivo della sezione 2 in `risk_reason`: la scheda che c'è già lo mostra.

## 6. Interfaccia

- Nel pannello delle opzioni, al posto della casella «Incognito», il gruppo **«Memoria della chat»** con tre interruttori:
  - **Isolata** — «Le altre chat e la memoria non leggono questa. Le azioni chiedono sempre conferma.»
  - **Pulita** — «Risponde senza usare profilo, ricordi e altre chat.»
  - **Incognito** — «Isolata e pulita, e non viene salvata.» Acceso, mostra gli altri due accesi e non modificabili.
- In una conversazione salvata `isolated` e `clean` si cambiano con `PATCH`; in una nuova partono con il primo messaggio. Una nuova conversazione torna sempre normale.
- `incognito` si sceglie solo a conversazione vuota: in una già salvata l'interruttore è spento, con il motivo.
- Accendere Isolata con `remembered > 0` apre una conferma: «In memoria ci sono N elementi presi da questa chat» → «Dimenticali», «Tienili», «Annulla». Spegnerla apre: «La memoria potrà leggere anche i messaggi già scritti» → «Rendi normale», «Annulla».
- Una riga sopra la chat dice le modalità attive e cosa fanno, in una frase. Nell'elenco un'icona con etichetta accessibile segna le conversazioni isolate e quelle pulite.

## 7. Verifica

- Per ogni riga delle tabelle delle sezioni 2 e 3 un test che fallisce senza la regola (`backend/tests/test_chat_modes.py`), con quelli di incognito e API.
- Dal vivo: in un'isolata si dice un fatto falso e lo si cerca da un'altra conversazione (tool, richiamo, consolidamento); in una pulita si chiede una cosa che la memoria sa; in incognito il secondo messaggio conosce il primo.
