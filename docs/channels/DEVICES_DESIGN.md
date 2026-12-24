# Dispositivi come punti d'ingresso

Deciso dal maintainer il 24/12/2026: l'assistente vocale è questo agente. Uno speaker, un orologio o degli occhiali sono solo un ingresso; Home Assistant espone strumenti e non fa da assistente. Stato: in costruzione (fase D1).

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
| `enabled`, `created_at`, `last_seen` | |

La chiave: 32 byte casuali, mostrata una volta alla creazione, salvata solo come hash. Vale per un dispositivo, si revoca da sola e apre **solo** gli endpoint dei dispositivi: mai le impostazioni, le approvazioni o la cronologia. La chiave generale dell'API non si mette su un dispositivo.

## 3. API

| Endpoint | Chi | Cosa |
| :--- | :--- | :--- |
| `GET /v1/devices`, `POST /v1/devices`, `PATCH /v1/devices/{id}`, `DELETE /v1/devices/{id}` | Web UI (chiave dell'API) | Registro. `POST` e `POST /v1/devices/{id}/key` restituiscono la chiave in chiaro, una volta |
| `WS /v1/devices/call` | Dispositivo | Primo messaggio `{"type": "start", "device_key": "...", "protocol": 1}`; poi come `/v1/voice/call`. Niente controllo dell'origine: non è una pagina |
| `POST /v1/devices/message` | Dispositivo (intestazione `Authorization: Bearer`) | `{"text": "...", "images"?: [...]}` → `{"text", "thread_id"}`: per chi trascrive da sé o ha solo un tasto |

## 4. Regole

- **Conversazione.** Ogni dispositivo ha la sua: continua se l'ultima parola è di meno di 10 minuti fa, altrimenti ne comincia una nuova. Compare nell'elenco con il nome del dispositivo.
- **Più dispositivi insieme.** Oggi c'è una chiamata alla volta. Diventa una per dispositivo, più quella della Web UI. Se due sentono la stessa frase risponde uno solo: quello con il segnale più forte entro 300 ms (fase D2).
- **La voce non è un'identità.** Chi parla a uno speaker può essere chiunque. Quindi da un dispositivo:
  - un'azione che chiede conferma non si approva a voce: la richiesta arriva alla Web UI e a Telegram, e il dispositivo dice «Ti ho mandato la richiesta sul telefono»;
  - una risposta sopra la `clearance` non si legge: «È un dato privato, lo trovi nell'app»;
  - `security_mode` è al più `auto`.
- **Contesto.** Il turno sa il nome e la stanza del dispositivo, come dato e non come istruzione.
- **Parola di attivazione.** Sta sul dispositivo. Il server può verificarla con la sua trascrizione: se la prima frase non la contiene, non risponde. In italiano non ci sono modelli pronti: si parte con quelle inglesi.
- **Privacy.** L'audio segue la regola della chiamata: non si conserva, salvo l'opzione di un giorno.

## 5. Fasi

| Fase | Cosa |
| :--- | :--- |
| D1 | Registro, chiavi, `/v1/devices/call` e `/message`, regole della sezione 4 tranne la scelta fra più dispositivi, scheda «Dispositivi» nelle impostazioni, un simulatore da riga di comando (`scripts/device_sim.py`: manda un WAV, salva la risposta) |
| D2 | Adattatore ESPHome e primo satellite vero; scelta fra più dispositivi; annunci (fine di un lavoro) su un dispositivo |
| D3 | Occhiali e orologio: testo breve per lo schermo, foto a richiesta |
