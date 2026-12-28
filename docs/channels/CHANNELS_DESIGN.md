# Canali di interazione: design

**Data:** 15 novembre 2026
**Stato:** decisioni del maintainer prese il 14/11/2026 ([sezione 3](#3-decisioni)). C0 (interfaccia) costruita il 15/11/2026 ([sezione 7](#7-c0-come-è-stata-costruita)); C1 (Telegram, testo) costruita il 27/11/2026, non ancora provata con un bot vero ([sezione 8](#8-c1-come-è-stata-costruita)); di C4 le note vocali il 22/12/2026 ([8.1](#81-note-vocali-prima-parte-di-c4-22122026)), le foto ([8.2](#82-foto-seconda-parte-di-c4-24122026)) e le risposte vocali ([8.3](#83-risposte-vocali-terza-parte-di-c4-24122026)) il 24/12/2026.
**Contesto:** oggi l'agente si raggiunge solo dalla Web UI e risponde solo quando gli si scrive. L'obiettivo è un'interfaccia unica per i canali (Telegram per primo, poi notifiche, voce, schermi, occhiali), con la regola di sensibilità applicata a tutto ciò che esce verso un canale ([SENSITIVITY_DESIGN.md](../sensitivity/SENSITIVITY_DESIGN.md)).

---

## 1. In breve

- **Un canale è un adattatore** davanti al turno che esiste già: trasforma un messaggio in arrivo in un turno su una conversazione, consegna la risposta, rende le richieste di approvazione e consegna le notifiche che l'agente avvia. Dichiara cosa sa fare (lunghezza del testo, formattazione, pulsanti, tipi di input, livello ammesso), e l'agente adatta la risposta.
- **Ogni canale è una destinazione** della regola di sensibilità (`Destination(kind="channel")`). Una risposta che supera il livello del canale non parte: al suo posto arriva un avviso con il link alla conversazione nella Web UI, oppure, per Telegram e `private`, un pulsante che chiede conferma.
- **La conversazione è la stessa**: una chat di Telegram è legata a un thread, che si apre anche dalla Web UI (`/c/<id>`).
- **Telegram per primo**, con long polling: nessuna porta aperta verso l'esterno.

## 2. Cosa c'è oggi

Verificato sul ramo `dev` il 15/11/2026.

| Cosa | Dove | Nota per i canali |
| :--- | :--- | :--- |
| Avvio di un turno | `POST /v1/invoke_stream` → `run_agent_flow_stream` (`api/agent_runner.py`) | Mescola HTTP ed esecuzione; il lavoro vero gira in un thread con una `StreamSession`, già indipendente dal trasporto |
| Eventi del turno | `StreamSession.put/broadcast/subscribe` (`agent/stream_session.py`): `reasoning`, `content`, `metrics`, `retrieval`, `approval_required`, `status`, `final`, `error` | Più sottoscrittori ricevono gli stessi eventi: un canale è un sottoscrittore in più. Le parti in streaming non portano l'etichetta: si conosce solo con `final` |
| Risposta finale | `ChatResponse` (`api/schemas.py`): testo Markdown, traccia, `sensitivity`, campi dell'approvazione | Nessun campo per file o immagini; nessuna versione breve o parlata |
| Approvazioni | Il loop salva un checkpoint e chiude il turno con `final` (`approval_required: true`); `POST /v1/approvals/{id}/resolve` con `approve`, `approve_thread`, `approve_always`, `deny` e `resolved_by` libero; il turno riprende in background | Scadenza 300 s per la chat: troppo poco per una risposta da telefono |
| Autenticazione | Una sola `X-API-Key` condivisa, nessuna identità | Un canale autentica i suoi utenti a modo suo (Telegram: id numerico dell'utente) |
| Uscita verso un client | Nessun controllo: chi ha la chiave riceve tutto | Va aggiunto per i canali, non per la Web UI (che sta in LAN o su Tailscale) |
| Notifiche | `NotificationPolicy` (`on_success`, `on_failure`, `on_approval_needed`, `channels`, `destination_webhook`) nelle automazioni | Dichiarata e salvata, **mai letta**: oggi l'agente non avvisa nessuno |
| Immagini in arrivo | `POST /v1/upload`, poi data URL in `images` della richiesta | Una foto da Telegram segue la stessa strada |

Trovati durante la lettura, da correggere a parte: `StreamSession` dichiara `tool_used`, `execution_trace` e `plan_*` ma nessuno li scrive (lo `sync` li manda sempre vuoti); la Web UI ignora gli eventi `approval_required` e `status` (usa `final`).

## 3. Decisioni

Prese dal maintainer il 14/11/2026.

| # | Domanda | Decisione |
| :--- | :--- | :--- |
| 1 | Bot di Telegram | Lo crea il maintainer con BotFather, scrive il token nel `.env` dell'istanza e indica gli utenti Telegram ammessi |
| 2 | Livello dei dati verso Telegram | `internal` al massimo; `private` solo con una conferma. I messaggi passano dai server di Telegram e le chat dei bot non sono cifrate end-to-end |

## 4. Il design

### 4.1 L'interfaccia

Un pacchetto `app/channels/`:

| Pezzo | Cosa fa |
| :--- | :--- |
| `Channel` (classe base) | `id` (`"telegram"`), `capabilities`, `destination()` (la `Destination` con il suo livello), `start()`/`stop()` (il ciclo che riceve), `deliver(chat, message)`, `ask_approval(chat, request)`, `notify(chat, notification)`; con la capacità `voice`, `deliver_voice(chat, audio, secondi)` |
| `Capabilities` | Lunghezza massima di un messaggio, formattazione (Markdown, HTML, testo), pulsanti sì/no, input accettati (testo, foto, voce), stile della risposta da chiedere al modello (per esempio "breve, niente tabelle"), livello ammesso |
| `ChannelHub` | Registra i canali configurati e li avvia con l'applicazione (lifespan di FastAPI); un canale senza credenziali non parte |
| `start_turn(...)` (in `api/agent_runner.py`) | L'avvio del turno senza la parte HTTP, estratto da `run_agent_flow_stream`: lo usano la Web UI e i canali. Restituisce la `StreamSession` |
| `channel_threads` (tabella) | `(channel, chat_id) → thread_id` corrente, con data. Una chat nuova crea un thread nuovo; `/nuova` ne apre un altro |

Il turno sa da quale canale arriva (`channel` nello stato iniziale): la risposta del modello riceve lo stile del canale (una riga nel prompt della risposta), e le richieste di approvazione nate da quel turno ricevono la scadenza del canale.

### 4.2 Un messaggio in arrivo

1. Il canale riconosce l'utente. Telegram: l'id numerico deve stare in `TELEGRAM_ALLOWED_USERS`; gli altri messaggi vengono ignorati e contati, senza salvarne il testo.
2. Testo come lo scrive l'utente: etichetta della richiesta come oggi (pubblico salvo il livello della conversazione e i rilevatori). Un **messaggio inoltrato** (Telegram lo dice) è testo scritto da altri: entra come non attendibile, come una pagina web.
3. Foto: scaricata dal canale e passata come immagine della richiesta, con etichetta `private` e non attendibile ([8.2](#82-foto-seconda-parte-di-c4-24122026)). Voce: trascritta da un modello del provider locale, poi trattata come testo (fase C4).
4. `start_turn` sul thread della chat. Se il thread ha già un turno in corso, il messaggio non viene salvato e il canale risponde "c'è già un turno in corso: /stop per fermarlo" (oggi la Web UI in quel caso salva il messaggio e si aggancia al turno: per un canale è confuso).
5. Comandi: `/nuova`, `/new` o `/clear` (conversazione nuova; non si cancella niente), `/stop` (ferma il turno), `/link` (link alla conversazione nella Web UI). Un testo scritto che comincia come un comando e non lo è riceve l'elenco dei comandi, senza turno; un percorso (`/etc/hosts`) è un messaggio.

### 4.3 La risposta

1. Il canale si iscrive alla sessione e aspetta `final`; intanto mostra "sta scrivendo". Lo streaming parola per parola su Telegram (modificando il messaggio) è un miglioramento successivo: le parti in streaming non hanno etichetta, quindi andrebbero trattenute comunque fino a `final`.
2. **Controllo di sensibilità**: `can_flow(final.sensitivity, canale.destination())`.
   - Consentito: il testo viene reso nel formato del canale (Markdown → HTML di Telegram; tabelle e codice in blocchi monospazio; diviso in più messaggi oltre la lunghezza massima; oltre una soglia, l'inizio più il link alla Web UI).
   - `private` su Telegram (decisione 2): arriva "La risposta contiene dati privati" con due pulsanti, **Mostra qui** e **Apri nell'app**. "Mostra qui" invia il testo e finisce nell'audit come uscita di dati approvata verso `channel:telegram`.
   - `secret`, o un livello che il canale non ammette nemmeno con conferma: solo l'avviso e il link.
3. Ogni messaggio inviato a un canale è un'uscita di dati e va nella vista delle uscite (destinazione, etichetta, esito), come le chiamate ai tool.

### 4.4 Approvazioni

- Una richiesta nata da un turno del canale arriva come messaggio con il tool, un'anteprima accorciata degli argomenti, il motivo del rischio e i pulsanti **Approva**, **Per questa chat**, **Rifiuta**. "Sempre" resta solo nella Web UI: un permesso permanente si dà dove si vede tutta la richiesta.
- Anche la richiesta è un'uscita: l'anteprima mostra argomenti scritti dal turno, quindi passa lo stesso controllo della risposta (l'etichetta del turno in quel momento). Se non può partire, il messaggio dice solo "serve una conferma" con il link.
- Il pulsante chiama la stessa risoluzione della Web UI con `resolved_by = "telegram:<id utente>"`; il canale si iscrive al turno che riprende e consegna il risultato.
- **Scadenza**: per le richieste nate da un canale 30 minuti invece di 5 (da confermare con l'uso).
- Le regole della decisione 6 valgono come nella Web UI: il motivo della richiesta dice quali parole vengono da contenuto esterno.

### 4.5 Notifiche (l'agente scrive per primo)

- `NotificationPolicy` viene finalmente letta: alla fine di una run (successo o errore) e quando una run aspetta un'approvazione, il runner chiama `ChannelHub.notify(policy.channels, ...)`.
- Il contenuto passa lo stesso controllo: una notifica su una run privata dice "la run X è finita" con il link, senza il risultato.
- L'approvazione di una run si dà dal canale con gli stessi pulsanti (la scadenza delle run resta 24 ore).
- Il destinatario è l'utente ammesso (oggi il sistema ha un solo utente); `destination_webhook` resta per dopo.

### 4.6 Configurazione

Variabili di `backend/.env` (anche in `.env.example`, senza valori):

| Variabile | Contenuto |
| :--- | :--- |
| `TELEGRAM_BOT_TOKEN` | Token del bot (vuoto: canale spento) |
| `TELEGRAM_ALLOWED_USERS` | Id numerici degli utenti ammessi, separati da virgola (obbligatoria con il token: senza, il canale non parte) |
| `TELEGRAM_CLEARANCE` | Livello che passa senza conferma: `public` o `internal` (default `internal`) |
| `WEB_UI_URL` | Indirizzo della Web UI per i link (è un indirizzo dell'installazione: sta nel `.env`, non nel codice) |

Il backend deve raggiungere `api.telegram.org` in uscita. Il client HTTP è codice del backend, non un tool: non passa dagli host ammessi di S0, e l'unica cosa che esce è ciò che il controllo del canale consente.

### 4.7 Sicurezza

- Chi controlla il token controlla il bot: il token sta solo nel `.env` dell'istanza.
- Un account Telegram compromesso dell'utente ammesso può dare comandi all'agente come la Web UI: per questo "Sempre" non si concede dal canale, e la modalità di sicurezza dei turni da canale è `normal` fissa (non `dangerous`).
- I messaggi inoltrati e le foto entrano come contenuto non attendibile; le foto sono anche `private`.

## 5. Ordine di costruzione

| Fase | Contenuto | Serve il maintainer? |
| :--- | :--- | :--- |
| **C0. Interfaccia** | `start_turn` estratto, pacchetto `channels`, tabella `channel_threads`, destinazione `channel:*` nella regola di sensibilità, un canale finto nei test che riceve e risponde | No |
| **C1. Telegram, testo** | Long polling, utenti ammessi, risposta con il controllo e il pulsante per `private`, `/nuova`, `/stop`, `/link` | Per la prova vera: il token e il proprio id utente |
| **C2. Approvazioni** | Pulsanti, risoluzione, ripresa del turno, scadenza del canale | Come C1 |
| **C3. Notifiche** | `NotificationPolicy` letta dal runner, notifiche di fine run e di approvazione in attesa | Come C1 |
| **C4. Foto e voce** | Note vocali trascritte dal provider locale (fatte il 22/12/2026, sezione 8.1); foto come immagini della richiesta (fatte il 24/12/2026, sezione 8.2); risposte vocali (fatte il 24/12/2026, sezione 8.3) | `VOICE_MODEL` nel `.env` |
| **C5. Altri canali** | Push self-hosted, endpoint OpenAI-compatibile per Home Assistant, voce (sezione 9.3) | Dopo una misura dei tempi della voce (brief 05) |

## 6. Punti aperti

- **Streaming su Telegram** (modificare il messaggio man mano): vale la pena solo se l'attesa di `final` si rivela lunga nell'uso.
- **Scadenza delle approvazioni da canale**: 30 minuti è una stima.
- **Più utenti**: oggi il sistema ne ha uno solo; con più utenti servono un'identità vera nel backend (D5) e un legame utente-canale.
- **Link alla Web UI da fuori casa**: funzionano su Tailscale; senza, il pulsante "Apri nell'app" non porta da nessuna parte.

## 7. C0 come è stata costruita

Il 15/11/2026, su `dev`.

- **`start_turn`** ([agent_runner.py](../../backend/app/api/agent_runner.py)): l'avvio del turno senza la parte HTTP; la route di streaming lo usa e aggiunge solo l'SSE. Riceve `channel` (forza `security_mode="normal"`), `extra_tag` (contenuto scritto da altri) e `style_hint`. Anche `stop_turn` è separato dalla route.
- **Pacchetto [`channels/`](../../backend/app/channels/)**: `base.py` (capacità, messaggi, canale), `threads.py` (tabella `channel_threads` nel database delle conversazioni), `render.py` (divisione alla lunghezza del canale senza rompere i blocchi di codice, versione in testo semplice; l'HTML arriva con C1), `hub.py` (comandi, rifiuto con turno in corso, attesa della risposta con scadenza, controllo di sensibilità, risposte trattenute).
- **Controllo**: una risposta senza etichetta vale `private`. Le risposte trattenute per "Mostra qui" stanno in memoria per 10 minuti (al massimo 100): un riavvio le perde. "Mostra qui" vale una volta, solo per la chat a cui era destinata, e ricontrolla la regola.
- **Registro delle uscite**: ogni consegna di una risposta del modello va nell'audit come `channel_delivery`, con destinazione `channel:<id>`, etichetta ed esito (`allow`, `ask` per l'avviso con "Mostra qui", `approved`, `deny`), quindi compare nella vista delle uscite di dati. Il testo della risposta non viene salvato, solo la sua lunghezza.
- **Stile**: la riga di stile del canale arriva alle chiamate con ruolo `answer`. Limite noto: quando il modello scrive la risposta finale già nella chiamata di scelta del tool, quella riga non la vede.
- **Avvio**: l'hub parte e si ferma con l'applicazione; senza canali registrati non fa nulla (così è oggi su CT 125).
- **Verifica**: 55 test con un canale finto; 26 mutazioni colte su 26. Non provato con un turno vero (i test sul modello locale sono sospesi).

## 8. C1 come è stata costruita

Il 27/11/2026, sul ramo `feat/c1-telegram` (da `dev`). Non ancora provata con un bot vero: servono il token e l'id utente del maintainer.

- **Canale [`telegram.py`](../../backend/app/channels/telegram.py)**: un thread chiama `getUpdates` in attesa lunga (25 s, solo `message` e `callback_query`), nessun webhook e nessuna porta aperta. L'offset avanza a ogni update, anche a uno che non si riesce a gestire (non torna all'infinito). Un errore aspetta 1, 2, 4... fino a 60 s, o quanto chiede Telegram con un 429; per 401 (token rifiutato) e 409 (un'altra istanza o un webhook sul bot) il log dice cosa controllare. `stop` manda una `getUpdates` con `timeout=0`, che conferma gli update già gestiti e chiude l'attesa in corso; un lotto arrivato durante lo stop non si gestisce e non si conferma, quindi Telegram lo ridà al prossimo avvio. Client HTTP: httpx, nessuna dipendenza nuova.
- **Chi può scrivere**: solo gli id di `TELEGRAM_ALLOWED_USERS`, solo nella chat privata con il bot (tipo `private` e id della chat uguale all'id dell'utente). Gli altri messaggi e i pulsanti premuti da altri si contano (`ignored`) e si scartano; il testo non va nei log, l'id sì, una volta per id, perché serve a chi configura la variabile. I messaggi inoltrati (`forward_origin` e i campi `forward_*` più vecchi) entrano come non attendibili e non sono mai comandi. Un messaggio che il canale non legge (un video, un PDF; una nota vocale senza `VOICE_MODEL`) riceve un avviso che dice cosa legge; le foto si leggono dal 24/12/2026 ([8.2](#82-foto-seconda-parte-di-c4-24122026)).
- **Comandi**: `/nuova` (`/new`, `/clear`), `/stop` e `/link` restano nel hub; `/start` (e `/help`) li gestisce il canale con un saluto e l'elenco dei comandi, senza turno.
- **Uscita**: `render.to_telegram_html` porta il Markdown nell'HTML di Telegram. Ogni carattere del testo passa dall'escape e i tag li scrive solo il codice: blocchi di codice in `<pre>` (con `class="language-x"` se la lingua è un nome semplice), tabelle in un `<pre>` con le colonne allineate, citazioni in `<blockquote>`, titoli in grassetto, elenchi con il pallino, link solo `http(s)`, `tg:` e `mailto:`. Una riga i cui tag non sarebbero bilanciati (segni incrociati come `**a *b** c*`) esce come testo semplice con l'escape. La divisione usa `split_markdown` di C0 e poi controlla la lunghezza che Telegram conta (testo visibile, in unità UTF-16: un'emoji vale due); un pezzo che sfora si ridivide. Anteprime dei link spente. Mentre il turno gira il canale manda "sta scrivendo" ogni 4 s (il primo dopo mezzo secondo, così un comando non lo mostra).
- **Ripiego**: se Telegram rifiuta un messaggio (400: HTML non accettato, o un URL del pulsante che non gli piace) lo si rimanda una volta come testo semplice, con il link in chiaro al posto del pulsante "Apri nell'app". Un 429 con un'attesa fino a 30 s si ritenta una volta.
- **`private`**: arriva l'avviso del hub con i pulsanti **Mostra qui** (`callback_data` `reveal:<token>`) e **Apri nell'app** (pulsante URL verso `WEB_UI_URL/c/<thread>`). Una callback vale solo se viene da un utente ammesso, dalla sua chat privata e dal messaggio di quella chat: il canale passa al hub la chat del messaggio, e il hub consegna solo se il token era per quella chat (un secondo utente ammesso non apre le risposte del primo). Ogni callback valida riceve `answerCallbackQuery`, con "Non più disponibile: apri l'app." se il token non vale più; quelle di altri non ricevono risposta.
- **Approvazioni** (C2): come in C0, "Serve un'approvazione: apri l'app." con il pulsante verso la conversazione; nessun argomento del tool esce.
- **Il token**: sta solo in `TELEGRAM_BOT_TOKEN` (`repr=False`). La Bot API lo vuole nel percorso dell'URL, quindi lo aggiunge solo il trasporto del canale (`_BotTransport`), dopo che httpx ha costruito la richiesta: la riga `HTTP Request: ...` di httpx e la richiesta allegata alle eccezioni non lo contengono. Gli errori del trasporto si rilanciano con il messaggio ripulito e senza la catena dell'eccezione originale; ogni `TelegramError` passa da `redact` (il token dato e qualunque cosa abbia la forma `<id>:<segreto>`); mentre il canale gira, un filtro ripulisce anche le righe dei logger `channels.telegram` e `httpx`.
- **Configurazione** ([config.py](../../backend/app/core/config.py), `.env.example`): token vuoto = canale spento. Con il token, `TELEGRAM_ALLOWED_USERS` vuota o con un valore che non è un id positivo: il canale non si registra e il log dice perché. `TELEGRAM_CLEARANCE` accetta `public` o `internal` (default `internal`); ogni altro valore, `private` compreso, si rifiuta nel log e vale `public`, come `BEDROCK_CLEARANCE`. `confirm_up_to` è sempre `private`: con `public`, anche `internal` chiede "Mostra qui".
- **Avvio**: `startup.start` registra il canale nel hub se è configurato (una volta sola), poi il hub parte con il lifespan.

Cambiamenti a C0:

- `Capabilities.max_messages`: oltre quel numero di messaggi (5 per Telegram, circa 20.000 caratteri) arrivano l'inizio della risposta e "La risposta continua nell'app." con il pulsante; è la "soglia" del punto 4.3.
- `render.literal`: i testi fissi del hub (avvisi, risposte ai comandi, il link di `/link`) passano dall'escape per un canale HTML; prima un `&` in `WEB_UI_URL` avrebbe fatto rifiutare il messaggio.
- `render_chunks` con `text_format="html"` ora rende l'HTML di Telegram invece di sollevare `NotImplementedError`.

Limiti noti:

- Gli update arrivati mentre il backend è spento (Telegram li tiene 24 ore) si leggono al riavvio, ma un messaggio di più di 10 minuti prima non avvia un turno: il bot risponde che non l'ha eseguito e di rimandarlo se serve (aggiunto in integrazione).
- Le risposte trattenute per "Mostra qui" restano in memoria (C0): un riavvio le perde. I pulsanti restano sotto il messaggio anche dopo l'uso; un secondo tocco risponde "Non più disponibile".
- Tabelle riconosciute solo con le barre ai lati (`| a | b |`). Fuori dai backtick `__init__` diventa grassetto, come in `strip_markdown`.
- Se l'attesa lunga in corso non si chiude entro 5 s dallo stop, il thread resta (daemon) e finisce da solo.
- Il canale non rimuove un webhook impostato sul bot: lo segnala con il 409.
- Gli avvisi dicono il livello in italiano ("La risposta contiene dati privati."); prima il hub di C0 usava il nome dell'etichetta.

Verifica: 50 test nuovi in `tests/test_telegram.py`, con la Bot API finta (`httpx.MockTransport`) e il hub e il turno veri; 25 mutazioni sulle righe chiave (utente ammesso, tipo e id della chat, controllo della callback e della chat nel hub, redazione del token e catena delle eccezioni, filtro dei log, escape, `href`, bilanciamento dei tag, schemi dei link, testi fissi, lunghezza UTF-16, inoltrati, offset, conferma allo stop, limite dei messaggi, livello rifiutato, utenti ammessi vuoti, "sta scrivendo") colte tutte, tre dopo aver aggiunto i test.

### 8.1 Note vocali (prima parte di C4, 22/12/2026)

- **Percorso** ([voice.py](../../backend/app/channels/voice.py)): `getFile`, download (al più 20 MB, il limite di un bot), decodifica di OGG/Opus con `soundfile` (llama-server non legge OGG), pezzi da 30 s al più tagliati nel punto più silenzioso, `POST /v1/audio/transcriptions` al provider di ripiego. Il testo entra nel hub come un messaggio scritto. Durata massima 5 minuti, controllata sia su quella dichiarata sia sui campioni.
- **Cosa vede l'utente**: prima la trascrizione ("🎤 ..."), poi la risposta. Così un errore di ascolto si nota subito.
- **Dati**: l'audio ha etichetta `private` e va solo al provider locale, anche se il turno usa un cloud; non si salva, e il testo non finisce nei log. Una nota inoltrata resta contenuto non attendibile e non è mai un comando.
- **Configurazione**: `VOICE_MODEL` (vuoto = solo testo) e `VOICE_LANGUAGE`, o dalla Web UI, in «Voce e modelli».
- **Verifica**: 20 test in `tests/test_voice.py`; 6 mutazioni colte su 6.
- **Non provato**: una nota vocale vera mandata da Telegram. La catena decodifica, divisione e trascrizione è stata provata nel backend in produzione (4,8 s di OGG in 2,1 s, testo giusto).
- **Limiti**: solo il campo `voice`; un file audio (`audio`, o mandato come file) o un video riceve l'avviso. Il testo trascritto vale come un messaggio scritto: se il turno usa un provider cloud, il testo ci va (l'audio no).

La stessa trascrizione serve alla dettatura della Web UI, e la voce legge le risposte: [VOICE_DESIGN](VOICE_DESIGN.md) (23/12/2026), con il progetto della chiamata. Dal 24/12/2026 le
parole di una nota vocale passano da un controllo che corregge quelle sentite male ([sezione 5.2](VOICE_DESIGN.md#52-il-controllo)).

### 8.2 Foto (seconda parte di C4, 24/12/2026)

- **Cosa si legge** ([telegram.py](../../backend/app/channels/telegram.py)): `photo` (la misura più grande) e `document` con un tipo immagine (la foto mandata "come file"). Il testo è la didascalia, e una didascalia non è mai un comando: né in telegram.py né nel hub, dove un messaggio con immagini non passa da `_COMMAND`. Una foto in risposta a un messaggio di un task è un turno, non una nota: una nota porta solo testo.
- **Percorso**: download (al più 20 MB, il limite di un bot) e conversione nel thread del messaggio, non nel ciclo di polling, con la stessa funzione di `POST /v1/upload` (`image_utils.optimize_upload`: EXIF, al più 2048 px, HEIC in JPEG). Un file troppo grande o illeggibile riceve un avviso. Contenuto, nomi dei file e didascalie non vanno nei log.
- **Album**: Telegram manda un update per foto, con lo stesso `media_group_id`. L'album si raccoglie finché per `ALBUM_WAIT_SECONDS` (1 s) non arrivano altre sue foto, poi è un turno solo, con le immagini nell'ordine dei messaggi e le didascalie insieme (al più 10 foto). L'attesa sta in un thread a parte, senza il lock del polling. Le foto che non si scaricano si contano in un avviso e si va avanti con le altre; ciò che non è un'immagine (un video) riceve un avviso solo per tutto l'album; un album rimasto in coda oltre 10 minuti riceve un solo avviso e non parte.
- **Etichetta**: un'immagine arrivata da un canale è `private` e non attendibile (`hub.IMAGE_REASON`, aggiunta con `extra_tag`; una foto inoltrata resta anche "inoltrata"). Quindi la vede solo un modello che può ricevere dati privati (con un provider cloud il turno ripiega sul locale). L'etichetta resta sul messaggio salvato: finché la foto è nella cronologia anche le risposte seguenti di quella conversazione sono private, fino a `/nuova`.
- **"Mostra qui" non serve** se la risposta è privata solo per le immagini mandate in quella stessa chat (decisione dell'utente del 24/12/2026, `hub._only_own_images`): il canale le ha già. Vale per la risposta, per quelle dopo nella stessa conversazione, per l'esito di un task nato lì e per l'anteprima di un'approvazione; nell'audit l'esito è `permitted`. Ogni messaggio dell'utente salva i motivi della sua etichetta, e ogni messaggio privato della conversazione deve esserlo solo per quelle immagini. Si chiede ancora se c'è un altro dato privato (calendario, ricordi, un IBAN scritto in chat, il livello della conversazione), se la conversazione è stata riassunta, se i motivi non si sanno, o con un canale al livello `public`. Verso i provider cloud, il web e ogni altra destinazione la foto resta privata.
- **Conservazione**: l'immagine resta nel database della conversazione, come quelle caricate dalla Web UI.
- **Verifica**: test in `tests/test_telegram_photos.py`, con la Bot API finta.
- **Non provato**: una foto e un album veri dal telefono; un modello locale senza visione (lo dice al modello `llm_calls`, come per la Web UI).
- **Limiti**: un messaggio di testo mandato mentre una foto si sta ancora scaricando (o un album si sta raccogliendo) può partire prima di lei.

### 8.3 Risposte vocali (terza parte di C4, 24/12/2026)

- **Quando**: solo in risposta a una nota vocale (`InboundMessage.spoken`, che resta anche se il turno aspetta in coda), con l'impostazione `voice_replies` della sezione `telegram` (accesa di suo, letta quando la risposta parte; in Impostazioni > Canali) e un modello o un server che legge (`voice.can_speak`).
- **Prima il testo**, sempre e per intero; poi il vocale, in risposta a quel messaggio, con la sua durata. Il vocale segue la stessa decisione del testo: parte solo se il testo è uscito direttamente (`allow`, o `memory_not_disclosed`). Una risposta trattenuta per "Mostra qui" o negata non si legge, nemmeno dopo il tocco; una richiesta di approvazione, un avviso e una risposta vuota nemmeno. La voce legge il testo consegnato, con l'etichetta della risposta, ed è una seconda riga nell'audit ("risposta vocale").
- **Solo risposte brevi**: oltre `voice.MAX_REPLY_CHARS` (1000 caratteri di ciò che si leggerebbe, dopo la pulizia di `speech.spoken_text`: senza codice, tabelle e indirizzi), o se il testo è arrivato solo in parte, c'è solo il testo, senza avvisi.
- **Formato** ([voice.py](../../backend/app/channels/voice.py), `ogg`): il server produce WAV a 22,05 kHz e `sendVoice` vuole OGG/Opus, che accetta solo 8, 12, 16, 24 e 48 kHz: si ricampiona a 24 kHz via FFT (solo numpy) e si scrive con `soundfile` un secondo per volta, perché un array lungo scritto in un colpo può far cadere libsndfile.
- **Canale**: capacità `voice` e `Channel.deliver_voice`; Telegram manda `sendVoice` in multipart, con la stessa redazione del token e gli stessi nuovi tentativi su 429 degli altri invii.
- **Errori**: sintesi, codifica o invio falliti finiscono nel log (senza il testo) e per l'utente non cambia nulla: il testo c'è già.
- **Limiti**: la risposta di un turno ripreso dopo un'approvazione e l'esito di un task arrivano solo come testo. La sintesi va circa in tempo reale (una frase breve in 2,1 s, più circa 8 s se il modello va caricato): una risposta di 1000 caratteri arriva a voce dopo circa un minuto.
- **Verifica**: test in `tests/test_telegram_voice_replies.py`, con la Bot API e il modello finti.
- **Non provato**: un vocale vero ascoltato dal telefono e il tempo dalla nota al vocale. Se trascrizione, titoli e voce usano modelli diversi sulla stessa scheda piccola, un turno vocale può scambiarli più volte (8–11 s per cambio): da misurare, e se il titolo della conversazione cade tra ascolto e risposta, da rimandare.

## 9. Da costruire

Un lavoro, per una sessione dedicata. Qui c'è ciò che è già pronto nel codice, cosa manca e cosa va deciso, verificato sul codice il 22/12/2026. Le scelte indicate come "proposta" non sono decise.

### 9.3 Voce con Home Assistant (C5 e T6)

Home Assistant gestisce microfoni, parola di attivazione e altoparlanti; l'agente è il suo "conversation agent". Il comportamento durante un task è in [TASKS_DESIGN 5.8](../tasks/TASKS_DESIGN.md#58-canali-e-voce), la ricerca in [TASKS_RESEARCH 4](../tasks/TASKS_RESEARCH.md#4-voice-agents-and-long-running-tools).

**Stato nel codice:** nulla di specifico. L'agente non ha un endpoint OpenAI-compatibile (`/v1/chat` ha un formato proprio) e non c'è un canale voce. Di riuso ci sono l'interfaccia `Channel`, `delegation_other` (il default di delega dei canali diversi da Web UI e Telegram) e le notifiche dei task.

**Da scrivere, in quest'ordine:**

1. **Misura prima di costruire:** trascrizione, primo token, prima frase parlata, con un turno semplice e uno con tool. Se il giro semplice supera pochi secondi, il progetto cambia.
2. **Endpoint `POST /v1/chat/completions`** con streaming, che avvia un turno come canale `voice`, con la chiave API. Da decidere: come si lega una conversazione di Home Assistant a un thread, e il livello del canale (una stanza può avere altri ascoltatori).
3. **Stile parlato:** `style_hint` con frasi brevi, senza Markdown né elenchi; streaming frase per frase verso la sintesi.
4. **T6:** conferma immediata e annuncio a fine task, con un'azione di Home Assistant (`assist_satellite.announce`, `start_conversation`, `ask_question`). Serve un client verso Home Assistant con il suo token, che è un segreto dell'istanza.
5. **Approvazioni a voce:** proposta, mai. Si approva da Telegram o dalla Web UI.

**Da tenere fuori dal modello:** luci, timer e simili restano agli intenti integrati di Home Assistant, che rispondono subito.

**Dispositivi di casa come tool** (l'altra direzione): il server MCP di Home Assistant registrato tra i server MCP, con i livelli di rischio per tool che già esistono. È indipendente dalla voce e si può fare prima.

**Finito quando:** un comando semplice e una domanda all'agente funzionano da un satellite vero, un task lungo si annuncia alla fine, e i tempi sono scritti qui.
