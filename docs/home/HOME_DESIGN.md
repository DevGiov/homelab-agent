# La casa: strumenti divisi per rischio

Deciso dal maintainer il 24/12/2026. Stato: H0 e H1 costruite, interfaccia compresa.

## 1. Due strade

| Livello | Esempi | Strada | Conferma |
| :--- | :--- | :--- | :--- |
| **Libero** | Luci, TV, temperatura, consumi | Server MCP di Home Assistant, con esposte solo queste entità | Nessuna |
| **Con conferma** | Prese, relè, sirena, climatizzatori | Tool dell'agente | Come ogni azione: scheda, «per questa chat», revisore in `auto` |
| **Privato** | Posizione, presenza, videocitofono | Tool dell'agente, sola lettura | Nessuna, etichetta `private`: solo modelli locali |
| **Protetto** | Cancello, serrature, allarme | Tool dell'agente | Ogni volta, in ogni modalità di sicurezza, mai a voce |

Il server MCP di Home Assistant non distingue la luce dal cancello: `HassTurnOn` vale per entrambi. Il confine della prima strada è quindi la lista delle entità esposte, e quella è una lista sola per tutti i client. Le altre tre passano da qui. Anche la tabella della sezione 2 ammette «Libero»: serve ai servizi che non hanno un server MCP loro.

Il server MCP mostra solo una parte della casa: se il router sceglie quello, i tool di questa pagina vanno con lui (`tool_groups._shows_part_of_the_things`), o di un sensore che c'è il modello direbbe che non esiste.

**«Libero» per un tool MCP** (H0) è un valore dell'impostazione per tool, accanto a `auto`, `view`, `confirm` e `blocked`: `free`.

- Parte senza conferma in `auto`, `normal` e `dangerous`; in `safest` e da una chat isolata chiede.
- Resta un'azione: non è di sola lettura, non va in parallelo né in cache, i suoi effetti si registrano, il revisore non la vede.
- Non tocca il controllo delle uscite di dati: gli argomenti vanno al server MCP, e un server non classificato riceve solo dati `public`. Per una casa in rete locale il server va classificato (Impostazioni → Server MCP) con argomenti fino a `private`, altrimenti «accendi la luce» detto in una conversazione privata chiede l'uscita dei dati.

## 2. Un meccanismo generale, non «il cancello»

`app/connectors/`: un **connettore** collega un servizio che ha molte cose dentro. Ogni cosa è una **risorsa** con delle **azioni**.

```python
class Connector(Protocol):
    id: str                                           # "home_assistant"
    integration: str                                  # il tipo dell'integrazione con indirizzo e token
    def configured(self) -> bool
    def resources(self) -> List[Resource]             # id, nome, area, tipo, azioni, stato, livello proposto, identità, membri
    def read(self, resource_id: str) -> Reading       # stato e dettagli di adesso
    def act(self, resource_id: str, action_id: str, value: Any = None) -> None
```

| File | Cosa |
| :--- | :--- |
| `base.py` | Il contratto: risorse, azioni, valori ammessi, errori |
| `home_assistant.py` | Il primo connettore. Un altro si aggiunge a `registry.CONNECTORS`: tool, tabella e conferme non cambiano |
| `store.py`, `table.py` | La tabella dell'utente, e le sue modifiche dalle impostazioni |
| `service.py` | Cosa esiste per il modello, con che livello; esecuzione e rilettura dello stato |
| `guard.py` | Chi decide se un'azione parte |

Il connettore **non decide** cosa è permesso. Lo dice una tabella dell'utente: risorsa → livello e azioni ammesse. Una risorsa che non è in tabella non esiste per il modello: né nell'elenco né se la nomina (la risposta è quella di un id inventato, e il servizio non viene interrogato). Lo stesso vale per un'azione non ammessa.

I tool sono tre, uguali per ogni connettore: `things_list(search?)` (cosa c'è, con il livello), `things_read(id, from?, to?, per?, other_ids?)`, `things_act(id, action, value?)`. Un id è `<connettore>/<risorsa>`. Con la tabella vuota i tool non ci sono; in modalità `ask` ci sono solo i primi due.

**Tante cose.** Oltre 40 in tabella `things_list` dà intere solo quelle con azioni o private; delle altre letture il nome, per area, e `search` ne dà id e stato. Con un centinaio di sensori l'elenco intero superava i 20.000 caratteri, più di quanto un risultato può portare al modello.

**Azioni.** Hanno un effetto che non dipende dallo stato: `toggle` non esiste. Un valore ha estremi o un elenco, dati dal servizio, e si controlla prima di chiedere la conferma. Mai testo libero.

**Nomi.** Li scrive il servizio, e possono contenere di tutto: una riga, 60 caratteri, risultato segnato «non attendibile». Due cose con lo stesso nome si distinguono per area; se è uguale anche quella, la scheda mostra l'id.

### Il livello che vale

È il più stretto tra quello scelto dall'utente e:

- **quello di ogni membro**, per ciò che agisce su altre cose (un gruppo, una scena), anche a più livelli. Un membro fuori tabella conta con il livello del suo tipo; uno privato, sparito, sostituito o con qualche azione non ammessa conta come protetto, perché dal gruppo la si potrebbe fare lo stesso;
- **protetto**, se agisce su altre cose e il servizio non dice quali: uno script, un'automazione, una scena di un altro sistema, un gruppo vuoto;
- **protetto**, se dopo la scelta il suo tipo è diventato uno che si propone protetto o privato.

### Una cosa che cambia

La tabella ricorda l'**identità** della cosa scelta (per Home Assistant l'id del registro, che resta se l'entità cambia nome). Se l'id sparisce, o indica un'altra cosa, la riga non vale più finché l'utente non sceglie di nuovo. Ogni modifica a una riga toglie i permessi già dati su quella cosa.

## 3. Conferme

La regola si applica dove si decide l'esecuzione (`policy.enforce_guardrails`, prima di ogni scorciatoia), sulla coppia **risorsa e azione**, non sul nome del tool. «Per questa chat» e «sempre» valgono per quella coppia (`command_prefix` = `thing:<connettore>/<risorsa>#<azione>`). L'esecuzione riparte solo se ciò che farebbe è ancora ciò che è stato deciso: se nel frattempo cambiano la cosa, i membri (contano gli id, non i nomi) o le regole, si ferma.

**Protetto.** Non contano permessi, `dangerous`, il gate di un'automazione, il revisore. Conta solo una richiesta che:

- nasce per quella risorsa, quell'azione e quel valore, e vale per una sola esecuzione;
- si approva entro 2 minuti, e da lì l'azione parte entro 30 secondi (un lavoro rimasto in coda chiede di nuovo);
- si approva da uno **schermo**: la Web UI (`resolved_by` = `user`) o i pulsanti di un canale (`<canale>:<id utente>`). Chiunque altro riceve 403 `needs_screen`. **Un dispositivo o una chiamata che inoltra una decisione deve passare il suo `resolved_by`** (`device:<id>`), mai il predefinito `user`. Rifiutare si può da ovunque;
- non sopravvive a un riavvio.

Lo stato che cambia prima del «Sì» non cambia l'azione: «Apri» resta «apri».

**Automazioni.** Una run ferma su una richiesta protetta scaduta finisce come fallita e lo notifica: si riavvia e chiede di nuovo. Aspettare 24 ore, come per le altre conferme, terrebbe viva una richiesta che non si può più approvare.

**La scheda** mostra una frase («Apri: Cancello (esterno)»), e per un gruppo su cosa agisce, prima le cose più protette. Il motivo dice da dove viene la richiesta quando non è l'utente a farla in quella conversazione: un dispositivo (con nome e stanza: può averla detta chiunque sia lì), un'automazione, un lavoro in background, o un turno che ha letto contenuto scritto da altri.

**Il risultato** riporta lo stato riletto: `done` vale `true` (confermato), `false` (il servizio ha accettato e lo stato dice altro), `null` (non si può sapere: una scena, una risposta che non arriva). Lo stesso comando ripetuto entro 10 secondi non riparte, se il primo non è rimasto senza effetto.

**Dati.** Lo stato di una cosa privata ha etichetta `private` e non compare nell'elenco; un modello che non può riceverlo sa solo che c'è. Vale anche per le cose protette: un allarme inserito dice che in casa non c'è nessuno. Il resto è `internal`, compreso il risultato di un'azione, che il modello ha appena chiesto.

**Modalità `auto`.** «Con conferma» è la classe `thing_action` del revisore, che può approvarla se la richiesta dell'utente la chiedeva. Mai se la richiesta viene da un dispositivo.

## 4. Home Assistant

- Indirizzo e token stanno nell'integrazione `home_assistant` che c'è già (cifrati). Il token è di un utente dedicato, **non amministratore**.
- Stati e comandi passano dall'API REST. Aree e identità no: `/api/template` è solo per amministratori, quindi si leggono dall'API WebSocket (`/api/websocket`, `config/*_registry/list`). Un proxy davanti a Home Assistant deve lasciarla passare: senza, il connettore non elenca niente.
- Tempi brevi (3 s per collegarsi, 5 s per leggere, 10 s per un comando). Un servizio spento è un messaggio, mai un'eccezione. Nessun reindirizzamento seguito: il token andrebbe altrove.
- Dei dettagli escono solo unità, temperature, umidità, posizione di un'apertura, batteria e attività: non coordinate, indirizzi o titoli.
- **Storico** (`things_read` con `from`; `per` = `hour` o `day`, di base `hour` fino a due giorni). Stesse regole della lettura di adesso: stessi livelli, stessa etichetta, un dato privato non va a un modello che non lo può ricevere, nessuna conferma. Fino a 5 cose insieme e 200 righe in tutto (le più recenti), ore locali, l'unità del servizio. Si leggono le statistiche del registratore (WebSocket `recorder/statistics_during_period`): media, minimo e massimo, o per un contatore (`state_class` total e total_increasing) quanto è cresciuto, con il totale del periodo. Senza statistiche si riassume la cronologia degli stati (`/api/history/period`, sempre con `end_time`), che Home Assistant tiene per pochi giorni. Il periodo più lungo è di 31 giorni per ora e 400 per giorno. Uno stato che non è un numero non ha storico; nemmeno gli attributi (la temperatura di un climatizzatore): si legge il sensore.
  Lo storico sta negli argomenti di `things_read` e non in un tool suo: ne eredita la classificazione in `security/`.
- Non gestito: un allarme o una serratura che vogliono un **codice** (il codice è un segreto e non passa dal modello), le immagini del videocitofono.

## 5. Interfaccia

Impostazioni → «Casa e servizi»: le risorse lette dal vivo, per area; per ognuna il livello e le azioni ammesse. Una risorsa nuova è spenta. L'interfaccia **propone** un livello dal tipo dichiarato dal servizio (dominio e `device_class`), l'utente lo sceglie. Un tipo che il connettore non conosce si propone «Protetto».

### API

Tutte con la chiave dell'API. Gli errori hanno la forma `{"detail": {"code", "message", ...}}`.

| Endpoint | Cosa |
| :--- | :--- |
| `GET /v1/connectors` | `[{"id", "name", "integration", "configured": bool, "things": int}]`. `integration` è il tipo da configurare in `/v1/automations/integrations`; `things` quante cose sono in tabella |
| `POST /v1/connectors/{id}/test` | `{"ok": bool, "error": str\|null, "resources": int, "areas": int, "latency_ms": int}`. Prova la stessa strada dei tool, aree comprese |
| `GET /v1/connectors/{id}/things` | `{"reachable": bool, "error": str\|null, "resources": [Riga]}`, per area e nome. Con il servizio spento: 200, `reachable: false` e le sole righe in tabella |
| `PUT /v1/connectors/{id}/things` | `{"changes": [{"id", "level", "actions"?}], "confirm"?: bool}` → la stessa risposta di `GET`. Tutte le modifiche o nessuna |

**Riga:**

| Campo | Cosa |
| :--- | :--- |
| `id`, `name`, `area` (o `null`), `kind`, `kind_label` | `kind_label` in italiano («serratura»); `null` se il servizio non risponde |
| `state`, `available` | Lo stato di adesso, com'è nel servizio |
| `actions` | `[{"id", "label", "value": null \| {"type": "number", "min", "max", "unit"} \| {"type": "choice", "options"}}]`: quelle che il servizio offre |
| `proposed` | Il livello proposto: `free`, `confirm`, `private`, `protected`. Per un gruppo conta ciò che contiene |
| `setting` | `null` se spenta, altrimenti `{"level", "actions": [id], "origin": "proposed" \| "user"}` |
| `effective_level` | Il livello che vale adesso; se è diverso da `setting.level` la riga deve dire perché (`members`, `opaque`) |
| `members`, `opaque` | I nomi di ciò su cui agisce, prima i più protetti; `opaque`: agisce su altre cose e il servizio non dice quali |
| `status` | `off`, `ok`, `changed` (l'id ora indica un'altra cosa: non vale finché non si sceglie di nuovo), `missing` (il servizio non ce l'ha più), `unknown` (il servizio non risponde) |
| `renamed_from` | L'id in tabella che era questa stessa cosa, se è stata rinominata: l'interfaccia può proporre di riportare le regole |

**Modifica:**

- `level: null` toglie la cosa dalla tabella (funziona anche a servizio spento); `level` è obbligatorio.
- `actions` assente o `null`: tutte quelle offerte adesso (una che il servizio aggiunge dopo resta spenta). `[]`: si legge soltanto. Con `private` non ce ne sono.
- Mandare di nuovo una riga `changed` la accetta com'è adesso.
- 409 `confirm_required` con `ids`: un livello meno stretto di quello proposto per un tipo protetto o privato. Si rimanda con `confirm: true` dopo averlo chiesto.
- 422 `invalid` con `errors: {id: motivo}`; 422 `duplicate`; 502 `unreachable`; 404 `unknown_connector`.

**Scheda di conferma.** `command_preview` è la frase da mostrare al posto degli argomenti quando `tool_name` è `things_act`. Se `command_prefix` comincia con `once:` la richiesta è protetta: niente «Per questa chat» né «Sempre», e `expires_at` (2 minuti) va mostrato come conto alla rovescia. Il server li ignora comunque: un permesso chiesto lì vale come un «Sì» singolo.

**Tool MCP.** `risk` accetta anche `free` («Libero»); `access` resta `execute`.

## 6. Cosa non copre

- Il tipo lo dichiara il servizio: un relè che apre un cancello si presenta come una presa e si propone «Con conferma». Deve deciderlo l'utente. Lo stesso per una presa a cui si collega un'altra cosa.
- `dangerous` esegue senza chiedere ciò che è «Con conferma».
- Un'automazione salvata prima di questi tool ha la sua lista di registry: per usarli va aggiunto `things`.
- Ciò che è esposto sul server MCP di Home Assistant non passa da qui: uno script esposto lì può aprire il cancello.
- Un turno che ha letto una pagina e ne segue le istruzioni con parole sue può usare un permesso già dato per una cosa «Con conferma» ([auto mode](../security/AUTO_MODE_DESIGN.md)). Per una cosa protetta la scheda lo dice, e decide l'utente.

## 7. Fasi

| Fase | Cosa | Stato |
| :--- | :--- | :--- |
| H0 | Entità libere sul server MCP di Home Assistant; il livello «Libero» per un tool MCP nelle impostazioni dell'agente | Fatto |
| H1 | Connettore, tabella, tre tool, conferme, scheda nelle impostazioni | Fatto |
| H2 | Eventi della casa come fonte della percezione ([PERCEPTION_DESIGN.md](../perception/PERCEPTION_DESIGN.md)) | |
