# M1: `show_ui`, interfacce generate dal modello (contratto)

Sezione 3 di [MOBILE_DESIGN.md](MOBILE_DESIGN.md), approvata il 29/12/2026. Primo schermo: la Web UI. Telefono, orologio e pannelli useranno lo stesso formato.

## 1. Il tool

`show_ui(title?, components, spoken)`: il modello descrive, il server controlla e salva, il client disegna. **Mai codice, HTML, stile o indirizzi scelti dal modello.**

| `type` | Campi |
| :--- | :--- |
| `number` | `value` (testo breve), `unit?`, `label`, `note?`, `tone?`: `neutral` \| `good` \| `warning` \| `bad` |
| `text` | `text` (testo semplice, niente Markdown), `heading?` |
| `progress` | `label`, `value`, `max`, `unit?`, `tone?` |
| `list` | `heading?`, `items`: `{label, value?, note?}` |
| `chart` | `kind`: `line` \| `bar`, `label`, `unit?`, `points`: `{x, y}` (y numero o null) |
| `image` | `artifact_id` di un'immagine **già** in questa conversazione, `alt` |
| `choice` | `question?`, `options`: `{id, label}` |
| `grid` | `items`: componenti `number`, `text`, `progress`, `list`, `chart` (niente `grid` o `choice` annidati) |

- Schema chiuso (`extra="forbid"`), un solo `choice` e in fondo. `spoken`: una o due frasi che dicono la stessa cosa a chi non guarda; obbligatorio.
- **Superfici** (`app/ui/surfaces.py`): `watch`, `phone`, `panel`, `web`, ognuna con i limiti della tabella di MOBILE_DESIGN 3 (quanti elementi, quali tipi, lunghezze dei testi). `web` ha i limiti di `phone`, con `grid` fino a 4. Un limite superato è un errore del tool che dice al modello cosa accorciare; il server non taglia da solo.
- La superficie la decide il server dal canale del turno, mai il modello. Per ora esiste solo `web`; Telegram, chiamata e dispositivi non hanno uno schermo, e lì il tool **non c'è** (né nel catalogo né all'esecuzione).
- Sola lettura: nessuna conferma, nessun effetto fuori dalla conversazione. In incognito non scrive su disco.
- Il risultato per il modello è breve («Mostrato.») e dice di non ripetere nel testo tutto ciò che si vede.
- **Etichetta:** il contenuto ha quella del turno, come una risposta.

## 2. Salvataggio e API

Il blocco `{id, surface, title, spoken, components}` viaggia con la risposta dell'agente come fanno gli artefatti e i grafici di oggi (riusare quel meccanismo: evento dello stream, messaggio salvato, versioni, ricarica). Formato con `version: 1`. Un blocco con una versione o un tipo sconosciuto mostra solo `spoken`.

## 3. Una scelta è un messaggio dell'utente, ma le parole non sono sue

Il testo di un pulsante lo scrive il modello, magari copiandolo da una pagina. Se contasse come scritto dall'utente, una pagina potrebbe far approvare un'azione.

- `ChatRequest.ui_choice`: `{block_id, option_id}`, alternativo a un `input` scritto. Il server cerca il blocco **nella stessa conversazione** e prende da lì l'etichetta; 404 se non c'è, 409 se la conversazione è andata avanti dopo quel blocco. Il client non manda il testo.
- Il messaggio si salva con `chosen: true` e l'etichetta come testo.
- **Provenienza** (`agent_loop._provenance`): le parole di una scelta non entrano in `trusted`. Se vengono da contenuto non attendibile restano riconoscibili.
- **Revisore** (`auto_review`): un messaggio `chosen` si vede come `[CHOSEN: a button whose text was written by the assistant, not by the user]`, e una richiesta in corso `chosen` dà `request_trusted = False` se il blocco è nato in un turno con contenuto non attendibile.
- Le conferme restano quelle di sempre: una scelta non approva niente.

## 4. Interfaccia

- `components/ui-blocks/`: un componente per tipo, disegnato con lo stile dell'app (grafici con quelli di `components/charts`). Il blocco sta nel messaggio, sopra il testo.
- Dopo una scelta, o quando la conversazione va avanti, i pulsanti si spengono e quella scelta resta segnata.
- **Anteprima:** nel menu del blocco «Mostra come»: Chat, Orologio (tondo, 220 px), Pannello (16:9). L'anteprima usa gli stessi componenti e dice se quel formato non lo accetterebbe («Troppo per un orologio: 7 voci su 4»). I limiti arrivano dal server (`GET /v1/ui/surfaces`), non sono copiati nel frontend.
- Accessibilità: `spoken` è la descrizione del blocco per chi usa un lettore di schermo; i pulsanti sono `button` con testo.

## 5. Quando usarlo

La guida del tool: per un dato da guardare (consumi, meteo, stato), un confronto breve o una scelta tra poche opzioni. Non per una risposta discorsiva, non per codice, non per decorare. Se l'utente chiede un grafico, vale il tool dei grafici di oggi. Casi di valutazione in `app/evals/cases`: tre in cui serve e tre in cui non serve.

## 6. Prove

Ogni regola che dice «mai», «solo» o «non» ha un test che fallisce senza la regola. In particolare: parole di una pagina in un pulsante, scelto dall'utente, e poi un'azione con quelle parole → `untrusted_args`.

## 7. Com'è costruito (29/12/2026)

Codice: `backend/app/ui/` (schema, schermi, scelte), `backend/app/registry/ui_tool.py`, `frontend/src/components/ui-blocks/`. Letture più strette scelte dove il contratto era aperto:

- Il tool c'è solo nei turni della Web UI in streaming e nei task nati da lì. Non nell'API sincrona, nelle automazioni, su Telegram, in chiamata e sui dispositivi.
- Un blocco conta come nato da contenuto non attendibile anche se lo è un messaggio precedente della conversazione.
- Una scelta non si accoda, non vale mentre c'è una conferma aperta e non fa partire un task in background.
- La risposta a un pulsante non si rigenera e il messaggio del pulsante non si modifica: rimandarne il testo lo renderebbe parola dell'utente. Lo impedisce solo il client: il server non distingue un testo ricopiato da uno scritto.
- Il tool è nel gruppo `ui`, scelto dal router: circa 330 token quando serve, 27 altrimenti.

**Provato col modello predefinito:** `tools` 35/35 (tre casi in cui serve e tre in cui no), `routing` 17/17; in Chromium a 390 e 1280 px una richiesta, il blocco, la scelta, la ricarica e le anteprime. Non provato: Safari su iPhone.

**Trovato durante la prova:** due conversazioni aperte nello stesso millisecondo avevano lo stesso id, quindi diventavano una sola. Ora l'id ha una parte casuale (`thread_store.new_thread_id`, `utils/ids.ts`).
