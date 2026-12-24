# La casa: strumenti divisi per rischio

Deciso dal maintainer il 24/12/2026. Stato: in costruzione (fase H1).

## 1. Due strade

| Livello | Esempi | Strada | Conferma |
| :--- | :--- | :--- | :--- |
| **Libero** | Luci, TV, temperatura, consumi | Server MCP di Home Assistant, con esposte solo queste entità | Nessuna |
| **Con conferma** | Prese, relè, sirena, climatizzatori | Tool dell'agente | Come ogni azione: scheda, «per questa chat», revisore in `auto` |
| **Privato** | Posizione, presenza, videocitofono | Tool dell'agente, sola lettura | Nessuna, etichetta `private`: solo modelli locali |
| **Protetto** | Cancello, serrature, allarme | Tool dell'agente | Ogni volta, in ogni modalità di sicurezza, mai a voce |

Il server MCP di Home Assistant non distingue la luce dal cancello: `HassTurnOn` vale per entrambi. Il confine della prima strada è quindi la lista delle entità esposte, e quella è una lista sola per tutti i client. Le altre tre passano da qui.

## 2. Un meccanismo generale, non «il cancello»

`app/connectors/`: un **connettore** collega un servizio che ha molte cose dentro. Ogni cosa è una **risorsa** con delle **azioni**.

```python
class Connector(Protocol):
    id: str                                           # "home_assistant"
    def resources(self) -> List[Resource]             # id, nome, area, tipo, azioni possibili, stato
    def read(self, resource_id: str) -> Dict[str, Any]
    def act(self, resource_id: str, action: str, value: Any = None) -> Dict[str, Any]
```

Il connettore **non decide** cosa è permesso. Lo dice una tabella dell'utente: risorsa → livello e azioni ammesse. Una risorsa che non è in tabella non esiste per il modello: né nell'elenco né se la nomina. Un altro servizio (un altro impianto, un'auto, un NAS) è un altro connettore con la stessa tabella e le stesse conferme.

I tool sono tre, uguali per ogni connettore: `things_list` (cosa c'è, con il livello), `things_read`, `things_act`. L'area e il nome vengono dal servizio; il modello sceglie la risorsa per id.

## 3. Conferme

- La regola si applica dove si decide l'esecuzione (`registry/manager.py`), sulla coppia **risorsa e azione**, non sul nome del tool. «Per questa chat» vale per quella coppia.
- **Protetto**: niente «per questa chat» e niente revisore; la richiesta scade in 2 minuti, si approva solo dalla Web UI o dai pulsanti di Telegram; una richiesta nata da un'automazione o da un contenuto non attendibile (una pagina, un'email, un'osservazione) dice da dove viene.
- La scheda mostra nome, area e azione («Apri: Cancello, esterno»), non un JSON.
- L'azione rilegge lo stato dopo l'esecuzione e riporta quello, non «fatto».

## 4. Credenziali

L'indirizzo e il token di Home Assistant stanno nell'integrazione `home_assistant` che c'è già (cifrati). Il token è di un utente dedicato, non amministratore.

## 5. Interfaccia

Impostazioni → «Casa e servizi»: le risorse lette dal vivo, per area; per ognuna il livello e le azioni ammesse. Una risorsa nuova è spenta. L'interfaccia **propone** un livello dal tipo (una serratura è «Protetto»), l'utente lo sceglie.

## 6. Fasi

| Fase | Cosa |
| :--- | :--- |
| H0 | Entità libere sul server MCP di Home Assistant; il livello «Libero» per un tool MCP nelle impostazioni dell'agente |
| H1 | Connettore, tabella, tre tool, conferme, scheda nelle impostazioni |
| H2 | Eventi della casa come fonte della percezione ([PERCEPTION_DESIGN.md](../perception/PERCEPTION_DESIGN.md)) |
