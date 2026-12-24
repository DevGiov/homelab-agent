# Conversazioni isolate, pulite e in incognito

Deciso dal maintainer il 24/12/2026. Stato: in costruzione.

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

def of_thread(thread_id: Optional[str]) -> ChatModes          # dalla tabella
def of_state(state: AgentState) -> ChatModes                  # turno: incognito, poi la conversazione di `context_thread(state)`
def set_modes(thread_id, *, isolated=None, clean=None) -> ChatModes
def isolated_threads() -> Set[str]                            # per i lettori che scorrono più conversazioni
```

Un **task** in background eredita le modalità della conversazione da cui nasce: le legge con `of_thread(context_thread_id)` quando servono, non le copia.

## 2. Isolata: cosa non esce

| Lettore | Regola |
| :--- | :--- |
| Consolidamento notturno e a mano (`memory_consolidation`: `consolidate_messages`, `pending`) | Salta le conversazioni isolate |
| Episodi e distillazione delle procedure (`nodes/respond.py`) | Non si salvano |
| `propose_procedure` | Non si offre |
| `search_conversations` da un'altra conversazione | Esclude le isolate, anche se chiesta con il loro `thread_id`; dentro l'isolata trova i suoi messaggi |
| Tool sui task (`tasks_tool`) e stato dei lavori in una chiamata, da un'altra conversazione | I lavori nati in un'isolata non si vedono |
| Ogni altro lettore di messaggi, riassunti, task o episodi di più conversazioni | Da cercare nel codice ed elencare qui |

Le notifiche all'utente (fine di un task, approvazioni) restano: vanno alla persona, non a un'altra conversazione.

**Azioni.** Un'azione con effetti fuori dalla conversazione (calendario, progetti, automazioni, documenti salvati, tool MCP che cambiano qualcosa) da un'isolata lascia una traccia che le altre leggono. Quindi chiede **sempre** conferma, in ogni modalità di sicurezza, `auto` e `dangerous` comprese, e il revisore non la decide da solo. Il motivo mostrato: «Chat isolata: questa azione lascia una traccia fuori da qui.» L'utente può approvare, anche «per questa chat»: vale il principio che un'azione non si blocca mai senza possibilità di approvarla. Le letture, la ricerca web e la sandbox Python seguono le regole di sempre.

**Accenderla dopo.** Se la conversazione ha già lasciato fatti, episodi o procedure proposte in memoria, l'utente sceglie se tenerli o dimenticarli (`forget`). «Dimenticare» toglie solo ciò che viene da questa conversazione; un fatto confermato anche da altre resta.

**Spegnerla.** Da quel momento il consolidamento legge tutta la conversazione, anche i messaggi già scritti: l'interfaccia lo dice prima.

## 3. Pulita: cosa non entra

- `retrieve_memory_node`: niente profilo, fatti, episodi e piani modello. Restano il riassunto e i messaggi recenti della conversazione.
- Tool: `recall_memory` e `search_conversations` non si inviano al modello, e se arrivano lo stesso si rifiutano (la regola sta nell'esecuzione, non solo nell'elenco). I tool sui task vedono solo i lavori di questa conversazione.
- Restano disponibili, perché sono dati e non conversazioni: calendario, documenti (`knowledge_search`), progetti, tool MCP. Il modello li usa solo se la richiesta li riguarda.
- Le impostazioni dell'assistente (nome, carattere, lingua) restano.

Si può accendere e spegnere in ogni momento: vale dal messaggio successivo.

## 4. Incognito

- I messaggi stanno **solo nella memoria del processo** (`app/memory/incognito_store.py`): stessa forma di `get_history` (ruolo, testo, etichetta di sensibilità decisa dal server), chiave il `thread_id`. Mai su disco, mai nei log.
- Limiti: 20 conversazioni, 200 messaggi l'una, 2 ore senza messaggi e poi si cancella. Un riavvio le perde.
- `DELETE /v1/incognito/{thread_id}` la cancella subito: il client la chiama quando si apre un'altra conversazione.
- Rigenerare o modificare un messaggio toglie dal ricordo quel messaggio e i successivi, come nelle conversazioni salvate.
- Nessun riassunto automatico: la finestra dei messaggi recenti resta tagliata al suo budget.
- Task in background, chiamata e canali esterni restano esclusi, come prima.

## 5. API

| Endpoint | Cosa |
| :--- | :--- |
| `POST /v1/chat` e lo streaming, `ChatRequest.isolated`, `ChatRequest.clean`: `Optional[bool]` | Come `sensitivity`: il valore si salva nella conversazione prima del turno; `None` lascia quello che c'è. Con `incognito` si ignorano |
| `GET /v1/threads` | Ogni elemento ha `isolated: bool` e `clean: bool` |
| `GET /v1/threads/{id}` | Gli stessi due campi |
| `GET /v1/threads/{id}/modes` | `{"isolated": bool, "clean": bool, "remembered": int}`: `remembered` = fatti, episodi e procedure proposte che vengono solo da questa conversazione |
| `PATCH /v1/threads/{id}/modes` `{"isolated"?: bool, "clean"?: bool, "forget"?: bool}` | La stessa risposta, più `"forgotten": int`. `forget` conta solo insieme a `isolated: true`. 404 se la conversazione non esiste |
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

- Per ogni riga della tabella della sezione 2 un test che fallisce senza la regola; lo stesso per la sezione 3.
- Dal vivo: in un'isolata si dice un fatto falso e lo si cerca da un'altra conversazione (tool, richiamo, consolidamento); in una pulita si chiede una cosa che la memoria sa; in incognito il secondo messaggio conosce il primo.
