# Voce nella Web UI: dettatura, lettura, chiamata

**Data:** 23/12/2026
**Stato:** costruite dettatura, lettura (V1) e chiamata con i lavori in background (V2, V3). Resta la prova con un microfono e un altoparlante veri.
**Riferimenti:** [CHANNELS_DESIGN](CHANNELS_DESIGN.md) (note vocali di Telegram, voce con Home Assistant), [TASKS_DESIGN 5.8](../tasks/TASKS_DESIGN.md#58-canali-e-voce)

## 1. Obiettivo

Parlare con l'agente dalla Web UI: prima dettare un messaggio e ascoltare una risposta, poi una **chiamata** in cui si parla
normalmente. Nella chiamata i silenzi lunghi rovinano l'esperienza, quindi il lavoro lungo va in background e la conversazione
continua: «a che punto è?», «fermalo», «nel frattempo dimmi...».

## 2. V1, come è costruita

| Pezzo | Dove |
| :--- | :--- |
| `GET /v1/voice` | se il server ha una voce; altrimenti i pulsanti non compaiono |
| `POST /v1/voice/transcribe` | audio → testo; stessa strada delle note vocali ([voice.py](../../backend/app/channels/voice.py)) |
| `POST /v1/voice/speak` | testo → PCM a 16 bit in streaming, una frase alla volta |
| `POST /v1/voice/warm` | carica il modello mentre l'utente sta ancora parlando |
| Cosa si legge | [speech.py](../../backend/app/channels/speech.py): senza Markdown, indirizzi ed emoji; codice, tabelle e grafici si annunciano («La tabella è nella chat.») |
| Numeri | [numbers_it.py](../../backend/app/channels/numbers_it.py): in lettere, se `VOICE_LANGUAGE=it` |
| Web UI | `useDictation` (microfono o file), `useSpeech` (una lettura alla volta), pulsante nel campo e «Ascolta» sotto la risposta |

- **Il dettato va nel campo, non parte da solo**: un errore di ascolto si corregge prima di inviare.
- **Il browser converte l'audio** in WAV mono a 16 kHz: il server non deve leggere WebM e MP4, e non serve ffmpeg.
- **Dati:** l'audio va solo al provider locale, è `private` e non si salva. La lettura usa l'etichetta del messaggio: un segreto non si legge.
- **Numeri in lettere:** LFM3-Omni-2B legge «384 MB di swap su 512» come «tre trattamenti embed di swap su 38»; scritto in lettere lo legge giusto
  (8 frasi lette e ritrascritte: 0 su 4 corrette con le cifre, 4 su 4 in lettere).
- **Il microfono vuole HTTPS.** Su HTTP il pulsante apre la scelta di un file, che su un telefono può proporre il registratore.

**Impostazioni** (scheda «Voce e modelli», sezioni `voice` e `models` di [RUNTIME_SETTINGS_DESIGN](../settings/RUNTIME_SETTINGS_DESIGN.md#10-le-sezioni-voice-e-models-23122026)): il
modello che ascolta, chi legge (un modello del provider locale o un server di sintesi), la voce, la lingua, e il modello dei compiti di servizio, titoli compresi.
«Ascolta una prova» usa ciò che è salvato.

**Il server di sintesi** è il servizio facoltativo [`tts`](../../tts/server.py) del compose: Piper sulla sola CPU, con la stessa API di llama-server. Sta in un'immagine a
parte perché Piper è GPL-3.0. Il suo indirizzo (`SPEECH_URL`) si imposta solo nel `.env`: riceve il testo delle risposte, che può essere privato. Un segreto non ci va. Il container
sta su una rete interna senza uscita verso Internet, e la telemetria di onnxruntime (attiva all'import dalla libreria stessa) è spenta con `ORT_DISABLE_TELEMETRY`, qui e nel backend.

Tempi misurati (LFM3-Omni-2B sulla scheda piccola): trascrizione di 5 s di parlato in circa 2 s, con la conversione nel browser; prima parola della
lettura in 0,8 s; la sintesi dura circa il 90% dell'audio, quindi le frasi si susseguono senza pause. **Se la scheda piccola ha caricato un altro
modello, 8-11 s in più**: succedeva dopo ogni primo messaggio di una conversazione, perché il titolo lo scriveva un altro modello sulla stessa scheda
(15-18 s prima della voce). Con i titoli al modello della conversazione: 2,8 s, nella stessa prova.

### Confronto delle voci (23/12/2026)

Otto frasi italiane da 6 a 17 parole, con i numeri in lettere. CPU: Xeon E5-2666 v3, 6 core assegnati. Gli errori sono le parole diverse dopo una nuova trascrizione con
LFM3-Omni: comprendono le differenze di sola scrittura («384» per «trecentottantaquattro»), quindi valgono solo per confrontare le righe.

| Voce | Dove | Durata della sintesi / dell'audio | Una frase | Parole diverse su 94 |
| :--- | :--- | :--- | :--- | :--- |
| LFM3-Omni-2B | scheda piccola | 0,91 | 2,4-6,3 s | 9 |
| **Piper `paola-medium`** | CPU | **0,09** | 0,2-0,5 s | 15 |
| Piper `riccardo-x_low` | CPU | 0,06 | 0,2-0,4 s | 21 |
| Kokoro 82M, `if_sara` / `im_nicola` | CPU | 0,70 / 0,65 | 1,6-4,9 s | 13 / 12 |

- Nel browser, sulla stessa frase di prova: prima parola dopo 0,66 s con Piper `paola-medium`, 3,1 s con LFM3-Omni.
- Piper `paola-medium` sbaglia soprattutto nomi stranieri («Jellyfin», «Tokyo»). Kokoro su questa CPU è troppo lento per una chiamata.
- **Per la chiamata conviene Piper**: dieci volte più veloce, e la scheda piccola resta alla sola trascrizione. Come suona lo giudica l'utente.

## 3. La chiamata (V2)

Un WebSocket: il browser manda il microfono, il server manda eventi e audio.

```mermaid
flowchart LR
    M["Microfono"] --> V["Fine della frase<br/>(rilevatore di voce)"] --> T["Trascrizione"] --> R{"Serve lavoro?"}
    R -->|no| A["Risposta breve<br/>in streaming"] --> S["Sintesi<br/>frase per frase"] --> O["Altoparlante"]
    R -->|sì| D["Task in background"] --> C["«Ci penso io»"] --> S
    D -. finito o serve una decisione .-> N["Annuncio alla prima pausa"] --> S
    M -. l'utente parla sopra .-> X["La voce si ferma"]
```

Il codice: [`call.py`](../../backend/app/channels/call.py) (la chiamata), [`turn_taking.py`](../../backend/app/channels/turn_taking.py) (quando una frase comincia e
finisce), [`call_news.py`](../../backend/app/channels/call_news.py) (gli annunci); nella Web UI `useCall`, `CallBar` e `callAudio`.

- **Fine della frase:** Silero VAD 6.3 sul server, su CPU (3,3 ms per secondo di audio). La pausa che chiude una frase si sceglie nelle impostazioni (0,6 s).
  Se l'utente riprende a parlare mentre si trascrive, le due parti diventano un solo messaggio.
- **Risposte parlate:** il canale `voice` con la sua istruzione: una o due frasi, al massimo 40 parole, numeri in cifre. Il resto lo chiede l'utente.
- **La prima frase si sintetizza appena è completa**, mentre il modello scrive le altre.
- **Se il modello tarda** più di 4 s, una frase già sintetizzata («Vediamo.») riempie il silenzio; a 10 s un'altra.
- **Interruzione:** appena l'utente parla la voce si sospende. Se erano parole la risposta si annulla, se era un rumore riprende. L'eco dell'altoparlante lo toglie il browser.
- **Ricerca sul web:** in una chiamata il router la sceglie solo per ciò che cambia nel tempo o se l'utente la chiede. Prima «in che anno è uscito il primo iPhone» impiegava 20 s.
- **La conversazione è una normale**: si vede scritta e si continua con la tastiera. Chiudere non ferma il turno in corso.
- **Una chiamata alla volta**: una nuova chiude la precedente; dieci minuti senza parole la chiudono. In incognito non c'è.
- **Accesso:** la chiave API sta nel primo messaggio (un browser non può metterla in un'intestazione) e il collegamento da un altro sito è rifiutato.

**Tempi misurati il 23/12/2026** (Qwen4-35B-A3B su NInfer, trascrizione con LFM3-Omni sulla scheda piccola, voce Piper; frasi sintetiche):

| Dalla fine della frase | Tempo |
| :--- | :--- |
| Il server considera finita la frase | 0,5 s |
| Parole trascritte | 1,1-1,5 s |
| Prima parola della risposta, senza strumenti | 2,8-3,8 s; la prima domanda dopo un riavvio del backend più di 4 s |
| «Ci penso io», per un lavoro mandato in background | 2,9-4,7 s |
| Risposta con uno strumento, una ricerca o un task che usa lo stesso modello | riempitivo a 4,5 s, poi la risposta; con il meteo dal web circa 15 s |
| La voce si ferma quando l'utente parla sopra | 0,3 s |

**Istruzione di stile.** «Spoken aloud… like a person talking» faceva scrivere le cifre in lettere al modello compresso, e sbagliarle («due mila settantadue»). «Un messaggio breve
che verrà letto», con tre esempi in cifre, le scrive giuste: 5 domande su 5 sul prompt intero.

## 4. Lavori lunghi durante la chiamata (V3)

Già pronto: `delegation_other = always` (sugli altri canali un turno `act` o `plan` diventa un task), la conferma fissa che non chiama il modello, la
precedenza della conversazione sui task, le note e lo stop di un task.

**I tool per i propri task (V2a, fatti il 23/12/2026)**, in [`registry/tasks_tool.py`](../../backend/app/registry/tasks_tool.py), validi in chat, su Telegram e nella chiamata:

- `background_tasks`: i task attivi e quelli finiti da meno di 24 ore, di ogni conversazione, con i passi fatti e quello in corso; con l'id anche il risultato.
  Sola lettura, anche in modalità `ask`. L'etichetta di privacy è la più alta dei task mostrati; di un task con segreti si vede solo lo stato.
- `background_task_note` e `background_task_stop`: con la conferma normale. Un task non li può usare su un altro.
- Un turno che riguarda solo i task (il router sceglie solo quel gruppo) non diventa mai un task: finirebbe in coda dietro al lavoro da fermare.

Provati dal vivo con il modello locale: «a che punto è?» da un'altra conversazione 9-10 s mentre il task usa lo stesso modello, «e adesso?» 4,5 s; nota e stop arrivano al task.
Per la chiamata i 9 s sono troppi: lì lo stato dei task è già nel contesto, senza passare da un tool, e «a che punto è?» riceve risposta in 4-5 s. Ci va solo se il router dice che la
domanda riguarda i lavori: porta con sé l'etichetta dei loro dati, e con lo stato sempre presente ogni chiamata diventava privata e non poteva più cercare sul web.

**Che cosa va in background in una chiamata** ([`delegate.py`](../../backend/app/agent/nodes/delegate.py)): ogni `act` e `plan`, e anche una ricerca lunga (`ask` con `effort: long`), che altrimenti
lascerebbe la chiamata in silenzio. Resta nel turno un lavoro breve con i soli strumenti interni (calcolo, calendario, memoria, automazioni): «quanto fa 17 per 23» non si annuncia dopo mezzo minuto.

**Gli annunci:** alla prima pausa, per i task di ogni conversazione che finiscono, falliscono o aspettano una conferma. L'esito lo riassume il modello in una o due frasi; di un task con
segreti si dice solo che c'è una novità.

**Le approvazioni a voce no**: l'annuncio dice che serve una conferma, che si dà dalla chat. Nelle prove «a cosa serve lo swap» è stato capito «a questa serve lo swap», ed è partito un lavoro che voleva
cambiare la memoria di un container: la conferma lo ha fermato.

## 5. Decisioni

Deciso dall'utente il 23/12/2026 e fatto: i titoli al modello della conversazione; HTTPS per la Web UI, solo in rete locale e VPN; il confronto delle voci.

La voce della chiamata, scelta dall'utente il 23/12/2026: Piper `paola-medium`.

## 6. Ordine

| Fase | Contenuto | Finita quando |
| :--- | :--- | :--- |
| V1 ✅ | Dettatura e lettura | provata in un browser vero su computer e telefono simulato; resta la prova con un microfono vero |
| V2a ✅ | I tool per i propri task | «a che punto è?» riceve una risposta giusta in chat: provato con il modello locale |
| V2b ✅ | La chiamata senza lavori lunghi | sotto i 4 s dalla fine della frase alla voce: 2,8-3,8 s senza strumenti |
| V3 ✅ | Delega e annunci nella chiamata | un controllo dei container e una ricerca lunga avviati, interrogati e annunciati parlando |
| Dopo | Microfono e altoparlante veri: eco, rumore di casa, telefono con lo schermo spento | provata dall'utente |
