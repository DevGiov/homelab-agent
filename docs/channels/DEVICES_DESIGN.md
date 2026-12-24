# Dispositivi come punti d'ingresso

Deciso dal maintainer il 24/12/2026: l'assistente vocale è questo agente. Uno speaker, un orologio o degli occhiali sono solo un ingresso; Home Assistant espone strumenti e non fa da assistente. Stato: la fase D1 è fatta (registro, chiavi, chiamata, messaggio, regole, simulatore, scheda «Dispositivi»).

## 1. L'idea

Un dispositivo manda audio (o testo, o un'immagine) e riceve una risposta. Tutto il resto è già qui: ascolto, controllo delle parole, turni, lavori in background, voce. La chiamata della Web UI ([VOICE_DESIGN.md](VOICE_DESIGN.md)) parla già su un WebSocket con PCM a 16 kHz: un dispositivo usa **lo stesso protocollo**, con un'identità sua.

```
dispositivo ──(WebSocket: PCM + eventi JSON)──► Call ──► conversazione, tool, voce
satellite ESPHome ──► adattatore ──(stesso protocollo)──┘
```

Un hardware con un protocollo proprio non entra nel motore: ha un **adattatore** che traduce. Il primo sarà ESPHome (`aioesphomeapi`), che copre Voice PE, Satellite1 e `linux-voice-assistant` su Raspberry.

## 2. Il registro (`app/devices/`)

| Campo | Cosa |
| :--- | :--- |
| `id`, `name`, `room` | Nome e stanza: «la luce» detto in cucina è quella della cucina |
| `kind` | `speaker`, `wearable`, `glasses`, `phone`, `other`: solo per l'icona e i valori iniziali |
| `inputs`, `outputs` | Cosa sa fare: `audio`, `text`, `image` / `audio`, `text`, `screen` |
| `clearance` | L'etichetta più alta che può **dire**: uno speaker in una stanza lo sentono altri (iniziale `internal`), un auricolare no (`private`) |
| `enabled`, `created_at`, `last_seen` | `last_seen`: l'ultima volta che ha presentato la sua chiave |

Valori iniziali secondo il tipo (poi si cambiano):

| `kind` | `inputs` | `outputs` | `clearance` |
| :--- | :--- | :--- | :--- |
| `speaker` | audio | audio | `internal` |
| `wearable` | audio | audio, screen | `private` |
| `glasses` | audio, image | audio, screen | `private` |
| `phone` | audio, text, image | audio, text, screen | `private` |
| `other` | audio, text | audio, text | `internal` |

`inputs` e `outputs` descrivono il dispositivo: oggi il server non li impone. `clearance` vale `public`, `internal` o `private`: `secret` non si dice da nessuna parte. Nome e stanza stanno su una riga, al più 60 caratteri.

La chiave: 32 byte casuali, mostrata una volta alla creazione, salvata solo come hash. Vale per un dispositivo, si revoca da sola e apre **solo** gli endpoint dei dispositivi: mai le impostazioni, le approvazioni o la cronologia. La chiave generale dell'API non si mette su un dispositivo.

## 3. API

Il codice: [`app/devices/`](../../backend/app/devices) e [`routes/devices.py`](../../backend/app/api/routes/devices.py).

### Il registro (Web UI, chiave dell'API)

`{device}` è: `id`, `name`, `room`, `kind`, `inputs`, `outputs`, `clearance`, `enabled`, `created_at`, `last_seen`. L'hash della chiave non esce.

| Endpoint | Richiesta | Risposta |
| :--- | :--- | :--- |
| `GET /v1/devices` | | `[{device}, ...]` |
| `POST /v1/devices` | `name`, `kind`; facoltativi `room`, `inputs`, `outputs`, `clearance`, `enabled` | 201 `{"device": {device}, "key": "..."}` |
| `PATCH /v1/devices/{id}` | solo i campi da cambiare | `{device}` |
| `DELETE /v1/devices/{id}` | | 204 |
| `POST /v1/devices/{id}/key` | | `{"device": {device}, "key": "..."}`: la chiave di prima smette di valere |

La chiave in chiaro c'è solo in queste due risposte. Un campo sconosciuto o non valido dà 422, un `id` sconosciuto 404 `device_not_found`.

### La chiamata (`WS /v1/devices/call`, chiave del dispositivo)

Primo messaggio, senza altri campi: `{"type": "start", "device_key": "...", "protocol": 1}`. Poi il protocollo è quello di `/v1/voice/call`: PCM a 16 bit, mono, 16 kHz verso il server; eventi JSON e audio verso il dispositivo. Il codice è la stessa `Call`: ciò che cambia sta in `CallProfile`.

- Niente controllo dell'origine: non è una pagina.
- L'audio va mandato al ritmo del microfono: al più 2 s per messaggio binario e non oltre 10 s avanti rispetto all'orologio dall'inizio della chiamata. Oltre, o con più di 16 frasi in attesa di essere trascritte, la chiamata si chiude con il motivo.
- Il dispositivo non sceglie conversazione, modello né sicurezza.
- Chiave sconosciuta o dispositivo spento: `{"type": "error", "message": "..."}` e chiusura 1008. Un primo messaggio di un'altra forma: solo 1008.
- Il dispositivo disattivato, eliminato o con una chiave nuova, anche a metà chiamata: `{"type": "ended", "reason": "..."}`. Non esce e non entra altro. Si fermano tutti i suoi turni non finiti, in corso o in coda: anche quelli di una chiamata chiusa o sostituita da una nuova, e di un messaggio la cui richiesta ha già risposto 504. Un lavoro già mandato in background continua.
- Una nuova chiamata dello stesso dispositivo chiude solo la sua di prima.
- Il dispositivo si collega al backend o allo stesso indirizzo della Web UI: il proxy del frontend inoltra anche questo WebSocket.

### Il messaggio (`POST /v1/devices/message`)

Intestazione `Authorization: Bearer <chiave del dispositivo>`. Corpo: `{"text": "...", "images"?: [...]}` → `{"text", "thread_id"}`. Per chi trascrive da sé o ha solo un tasto.

- Serve `text` o un'immagine. `text` al più 20.000 caratteri. Al più 4 immagini, solo data URL in base64. Un'immagine conta come privata e il testo che contiene non è dell'utente.
- La richiesta aspetta la fine del turno, al più 300 s. Non si delega a un task.
- Errori, come `{"detail": {"code", "message"}}`: 401 `unknown_device_key` o `device_revoked` (revocato durante il turno), 409 `provider_disabled`, 502 `turn_failed`, 504 `turn_timeout` (il turno continua, la risposta è nella conversazione). Vale il limite di frequenza dell'API.

### La chiave

Apre solo `/v1/devices/call`, `/v1/devices/message` e `/v1/observations`, dove il dispositivo parla solo per sé. Anche mandata come `X-API-Key` non apre altro. La chiave dell'API non apre i primi due.

`app.devices.auth.device_from_key(key)` dà il dispositivo acceso con quella chiave, o `None`.

### Il simulatore

[`scripts/device_sim.py`](../../scripts/device_sim.py), con il Python del backend. La chiave viene da `DEVICE_KEY` o da `--key-file`, mai dalla riga di comando.

```bash
DEVICE_KEY=... backend/.venv/bin/python scripts/device_sim.py domanda.wav --url http://localhost:8090 --out risposta.wav
DEVICE_KEY=... backend/.venv/bin/python scripts/device_sim.py --text "che ore sono"
```

Il WAV può avere qualunque frequenza: parte al ritmo vero, in mono a 16 kHz. Stampa gli eventi con i tempi e salva la risposta.

## 4. Regole

- **Conversazione.** Ogni dispositivo ha la sua: continua se l'ultima parola è di meno di 10 minuti fa, altrimenti ne comincia una nuova. Si decide a ogni frase. Compare nell'elenco con il nome del dispositivo.
- **Più dispositivi insieme.** Una chiamata per dispositivo, più quella della Web UI. Se due sentono la stessa frase risponde uno solo: quello con il segnale più forte entro 300 ms (fase D2, non ancora).
- **La voce non è un'identità.** Chi parla a uno speaker può essere chiunque. Quindi da un dispositivo:
  - un'azione che chiede conferma non si approva a voce né dal dispositivo. La richiesta resta nella Web UI e arriva a Telegram, e il dispositivo dice «Ti ho mandato la richiesta sul telefono». Senza Telegram dice che è nell'app. Vale anche per i lavori in background chiesti dal dispositivo;
  - ciò che è sopra la `clearance` non si legge né si manda: «È un dato privato, lo trovi nell'app». Il controllo sta nell'unico punto da cui la chiamata sintetizza: risposte, annunci dei lavori, frasi di attesa. Una frase del modello ha l'etichetta del prompt da cui è nata; senza etichetta vale `private`. Dopo la prima frase trattenuta il resto della risposta non si legge. La risposta per intero è nella conversazione;
  - `security_mode` è sempre `auto`, ma il revisore da solo approva solo letture: ogni modifica che vuole una conferma arriva all'utente;
  - la scheda di conferma comincia da chi chiede («La chiede il dispositivo «Cucina» (cucina)…»), anche per un lavoro in background o dopo una ripresa ([`origin`](../../backend/app/devices/origin.py)).
- **Il profilo rende privato il turno.** Il profilo dell'utente e la memoria privata entrano nel prompt. Con un profilo scritto, uno speaker con `clearance` `internal` risponde quasi sempre che il dato è privato. Per farlo rispondere si porta a `private`, sapendo chi lo sente.
- **Permessi già dati.** Un permesso concesso «per questa chat» o «sempre» vale anche per un turno detto a un dispositivo.
- **Annunci.** Un dispositivo in chiamata annuncia solo i lavori chiesti a lui.
- **Contesto.** Il turno sa il nome e la stanza del dispositivo, come dato e non come istruzione: stanno nella parte dinamica del prompt, con l'escape degli altri dati. Un cambio di nome, stanza o `clearance` vale dalla frase dopo, senza chiudere la chiamata.
- **Parola di attivazione.** Sta sul dispositivo. Il server può verificarla con la sua trascrizione: se la prima frase non la contiene, non risponde (non ancora). In italiano non ci sono modelli pronti: si parte con quelle inglesi.
- **Privacy.** L'audio segue la regola della chiamata: non si conserva, salvo l'opzione di un giorno.

## 5. Fasi

| Fase | Cosa |
| :--- | :--- |
| D1 (fatta) | Registro, chiavi, `/v1/devices/call` e `/message`, regole della sezione 4 tranne la scelta fra più dispositivi, scheda «Dispositivi» nelle impostazioni, un simulatore da riga di comando (`scripts/device_sim.py`: manda un WAV, salva la risposta) |
| D2 | Adattatore ESPHome e primo satellite vero; scelta fra più dispositivi; annunci (fine di un lavoro) su un dispositivo |
| D3 | Occhiali e orologio: testo breve per lo schermo, foto a richiesta |
