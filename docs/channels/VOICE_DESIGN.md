# Voce nella Web UI: dettatura, lettura, chiamata

**Data:** 24/12/2026
**Stato:** costruite dettatura, lettura (V1) e chiamata con i lavori in background (V2, V3). Dalle prime chiamate vere vengono il controllo di ciò che si è sentito e il server di
ascolto ([sezione 5](#5-ciò-che-si-è-sentito-24122026)). Resta da misurare l'ascolto sulla voce dell'utente.
**Riferimenti:** [CHANNELS_DESIGN](CHANNELS_DESIGN.md) (note vocali di Telegram, voce con Home Assistant), [TASKS_DESIGN 5.8](../tasks/TASKS_DESIGN.md#58-canali-e-voce)

## 1. Obiettivo

Parlare con l'agente dalla Web UI: prima dettare un messaggio e ascoltare una risposta, poi una **chiamata** in cui si parla
normalmente. Nella chiamata i silenzi lunghi rovinano l'esperienza, quindi il lavoro lungo va in background e la conversazione
continua: «a che punto è?», «fermalo», «nel frattempo dimmi...».

## 2. V1, come è costruita

| Pezzo | Dove |
| :--- | :--- |
| `GET /v1/voice` | se il server ha una voce; altrimenti i pulsanti non compaiono |
| `POST /v1/voice/transcribe` | audio → testo; stessa strada delle note vocali ([voice.py](../../backend/app/channels/voice.py)), poi il controllo delle parole ([sezione 5](#5-ciò-che-si-è-sentito-24122026)) |
| `POST /v1/voice/speak` | testo → PCM a 16 bit in streaming, una frase alla volta |
| `POST /v1/voice/warm` | carica il modello mentre l'utente sta ancora parlando |
| Cosa si legge | [speech.py](../../backend/app/channels/speech.py): senza Markdown, indirizzi, emoji e parole di un altro alfabeto; codice, tabelle e grafici si annunciano («La tabella è nella chat.») |
| Numeri | [numbers_it.py](../../backend/app/channels/numbers_it.py): in lettere, se `VOICE_LANGUAGE=it` |
| Web UI | `useDictation` (microfono o file), `useSpeech` (una lettura alla volta), pulsante nel campo e «Ascolta» sotto la risposta |

- **Il dettato va nel campo, non parte da solo**: un errore di ascolto si corregge prima di inviare.
- **Il browser converte l'audio** in WAV mono a 16 kHz: il server non deve leggere WebM e MP4, e non serve ffmpeg.
- **Dati:** l'audio va solo al provider locale, è `private` e non si salva (salvo le frasi delle chiamate, se si sceglie: [5.6](#56-laudio-delle-chiamate-per-un-giorno)). La lettura usa l'etichetta del messaggio: un segreto non si legge.
- **Numeri in lettere:** LFM3-Omni-2B legge «384 MB di swap su 512» come «tre trattamenti embed di swap su 38»; scritto in lettere lo legge giusto
  (8 frasi lette e ritrascritte: 0 su 4 corrette con le cifre, 4 su 4 in lettere).
- **Il microfono vuole HTTPS.** Su HTTP il pulsante apre la scelta di un file, che su un telefono può proporre il registratore.

**Impostazioni** (scheda «Voce e modelli», sezioni `voice` e `models` di [RUNTIME_SETTINGS_DESIGN](../settings/RUNTIME_SETTINGS_DESIGN.md#10-le-sezioni-voice-e-models-23122026)): il
chi ascolta e chi legge (un modello del provider locale o un server a parte), la voce, la lingua, il controllo delle parole e il vocabolario dell'utente, e il modello dei compiti di
servizio, titoli compresi.
«Ascolta una prova» usa ciò che è salvato.

**Il server di sintesi** è il servizio facoltativo [`tts`](../../tts/server.py) del compose: Piper sulla sola CPU, con la stessa API di llama-server. Sta in un'immagine a
parte perché Piper è GPL-3.0. Il suo indirizzo (`SPEECH_URL`) si imposta solo nel `.env`: riceve il testo delle risposte, che può essere privato. Un segreto non ci va. Il container
sta su una rete interna senza uscita verso Internet, e la telemetria di onnxruntime (attiva all'import dalla libreria stessa) è spenta con `ORT_DISABLE_TELEMETRY`, qui e nel backend.

**Il server di ascolto** è il servizio facoltativo [`stt`](../../stt/Dockerfile): llama-server con Cohere Transcribe 2.0 Nano (Apache-2.0), sulla sola CPU, isolato come `tts`. Modello e
programma hanno versione e impronta fisse. Indirizzo: `LISTEN_URL`, solo nel `.env`. Occupa 430-500 MB di memoria.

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
- **Risposte parlate:** il canale `voice` con la sua istruzione: lunghezza secondo la richiesta (tabella sotto), numeri in cifre, niente offerte finali.
- **La prima frase si sintetizza appena è completa**, mentre il modello scrive le altre.
- **Se il modello tarda** più di 4 s, una frase già sintetizzata («Vediamo.») riempie il silenzio; a 10 s un'altra.
- **Interruzione:** appena l'utente parla la voce si sospende. Poi si guarda che cosa ha detto ([sezione 5](#5-ciò-che-si-è-sentito-24122026)): una richiesta annulla la risposta, «stop» la
  annulla e basta, un rumore o un «ok» la fanno riprendere da dov'era. L'eco dell'altoparlante lo toglie il browser. Ciò che era già scritto resta nella conversazione, con la nota
  dell'interruzione: «qual era il secondo?» ha una risposta.
- **Chi parla ha la precedenza:** una risposta pronta mentre l'utente parla resta sospesa, e finché parla non si sintetizza altro (ascolto e sintesi usano la stessa CPU). Per il controllo una
  risposta che non ha ancora sentito è ancora «in preparazione», così le sue parole non passano per un'eco.
- **All'inizio** si preparano il modello e, nella sua cache, le istruzioni del controllo, del router e della risposta ([`warmup.py`](../../backend/app/agent/warmup.py)), solo sul motore locale.
- **Se il microfono tace del tutto** a metà di una frase (una telefonata, le cuffie staccate) la frase finisce lì; se la trascrizione non risponde entro 30 s si chiede di ripetere.
- **Limiti sull'audio che arriva** (il rilevatore gira sul ciclo di eventi, circa 10 ms per 2 s di audio): un messaggio binario porta al più 2 s; l'audio ricevuto non supera di oltre 10 s l'orologio dall'inizio della chiamata (la tolleranza per una pagina sospesa che riparte); al più 16 frasi finite aspettano la trascrizione. Oltre, la chiamata si chiude con il motivo. La Web UI manda pezzi di 64 ms.
- **Ricerca sul web:** in una chiamata il router la sceglie solo per ciò che cambia nel tempo o se l'utente la chiede. Prima «in che anno è uscito il primo iPhone» impiegava 20 s.
- **La conversazione è una normale**: si vede scritta e si continua con la tastiera. Chiudere non ferma il turno in corso.
- **Una chiamata alla volta**: una nuova chiude la precedente; dieci minuti senza parole la chiudono. In incognito non c'è.
- **Accesso:** la chiave API sta nel primo messaggio (un browser non può metterla in un'intestazione) e il collegamento da un altro sito è rifiutato.

**Tempi misurati** (Qwen4-35B-A3B su NInfer, voce Piper; frasi sintetiche; 24/12 con il server di ascolto, il controllo e le istruzioni già in cache):

| Dalla fine della frase | Tempo |
| :--- | :--- |
| Il server considera finita la frase | 0,5 s |
| Parole trascritte e controllate | 0,8-1,2 s, anche parlando sopra alla voce (2,5-2,8 s quando la sintesi continuava) |
| Prima parola della risposta, senza strumenti | 2,3-3,0 s; 3,5-4,2 s se prima si valutano dei ricordi (0,4-0,8 s) |
| La prima domanda con le istruzioni non in cache | circa 3 s in più: router 1,6-2,0 s invece di 0,1, risposta 1,3-1,8 s invece di 0,1 |
| «Ci penso io», per un lavoro mandato in background | 2,9-4,7 s |
| Risposta con uno strumento, una ricerca o un task che usa lo stesso modello | riempitivo a 4,5 s, poi la risposta; con il meteo dal web circa 15 s |
| La voce si ferma quando l'utente parla sopra | 0,3 s |

**Istruzione di stile.** «Spoken aloud… like a person talking» faceva scrivere le cifre in lettere al modello compresso, e sbagliarle («due mila settantadue»). «Un messaggio breve
che verrà letto», con tre esempi in cifre, le scrive giuste: 5 domande su 5 sul prompt intero.

**Lunghezza.** Le prime chiamate vere davano risposte troppo brevi. Non era il livello di ragionamento: era il tetto di 40 parole nell'istruzione. Parole per risposta, media di più prove:

| Domanda | Tetto di 40 parole: `low` / `medium` / `high` | Lunghezza secondo la richiesta: `low` / `medium` / `high` |
| :--- | :--- | :--- |
| «Parlami di…» | 29 / 34 / 38 | 110 / 126 / 134 |
| «Approfondisci» | 31 / 37 / 32 | 210 / 177 / 207 |
| «Che ore sono» | 8 | 8 |

**Parole straniere.** Nelle risposte lunghe il modello compresso a 2 bit mette circa una parola inglese o cinese ogni 200-250. Non dipende dal campionamento né dall'istruzione: 120 risposte con
`presence_penalty` 1,5 e 0, `min_p`, temperatura 0,3 e istruzioni in italiano danno lo stesso risultato. Le parole di un altro alfabeto non si leggono (la voce diceva «cinese lettera»); per le altre
serve un modello meno compresso.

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

## 5. Ciò che si è sentito (24/12/2026)

Nelle prime cinque chiamate vere, circa 45 frasi, una decina non le aveva dette nessuno («Grazie.», «una volta», «e come»). Una ha annullato una risposta attesa da 17 secondi, un'altra ha avviato
un lavoro. Molte parole tecniche erano sbagliate («QN4», «in Kling 2»), e una frase con una pausa in mezzo partiva a metà. Le parole fantasma si riproducono: vengono da rumori di casa, che il
rilevatore di voce lascia passare e il modello trascrive comunque.

### 5.1 Chi ascolta

Rumori: 360 suoni di ESC-50 (tosse, risate, stoviglie, cani…), da vicino e piano; 57 passano dal rilevatore. Parlato: 28 minuti di FLEURS in italiano. Frasi tecniche: 34 frasi delle chiamate lette da
quattro voci sintetiche, con l'acustica di un telefono.

| Modello | Rumori scritti come parole, su 57 | Parole sbagliate, FLEURS | Parole sbagliate, frasi tecniche | Termini tecnici giusti |
| :--- | :--- | :--- | :--- | :--- |
| LFM3-Omni-2B (prima) | 41, metà delle volte «Grazie.» | 4,12% | 12,45% | 61% |
| Parakeet TDT 0.6B v3 | 40 | 2,27% | 11,2% | 59% |
| Qwen3-ASR 1.7B | 55, a volte senza fine | 2,68% | 15,1% (9,2% con il vocabolario nel prompt) | 54% (88%) |
| **Cohere Transcribe 2.0 Nano** | **15** | **1,65%** | **6,6%** | **76%** |
| Cohere Transcribe 2.0 (2B) | 5 | 0,95% | 5,6% | 80% |

Scelto il Nano: con il controllo qui sotto il 2B non dà di più, e il Nano gira sulla CPU (0,4 s per 3 s di audio, 4 thread) senza occupare una scheda.

### 5.2 Il controllo

[`hearing.py`](../../backend/app/channels/hearing.py): prima di usare le parole, una chiamata breve al modello della conversazione. Vede gli ultimi messaggi, che cosa sta facendo l'assistente (fermo, prepara una
risposta, sta dicendo «…») e il vocabolario dell'utente. Restituisce le parole corrette e che cosa farne:

| Esito | Esempi | Nella chiamata |
| :--- | :--- | :--- |
| `request` | una domanda, un comando, «sì» a un'offerta | un turno, con le parole corrette |
| `aside` | un rumore, «ok» mentre l'assistente parla, la sua stessa voce | si mostra «Ignorato: …», la voce riprende |
| `stop` | «stop», «basta così» | la voce si ferma, senza un'altra risposta |
| `unfinished` | «Scusa, intendevo…» | si aspetta il resto; dopo 4 s senza altro si risponde a quello che c'è, o si ignora se c'era già una risposta in corso |

- **È un aiuto, non un passaggio obbligato.** Spento, oltre 3 s, o senza risposta: valgono le parole com'erano, come richiesta.
- **Riservatezza:** la richiesta ha l'etichetta della conversazione, anche se il livello è appena stato scelto. Il modello vede solo ciò che può ricevere: ciò che l'assistente sta dicendo ha la sua
  etichetta, il vocabolario è `private`. Le parole non vanno nei log.
- **Non carica mai un modello** (lo fa l'inizio della chiamata) e non lascia più di due richieste in sospeso su un server lento.
- **La correzione resta ciò che si è sentito:** se toglie o cambia un numero («container 125»), ne aggiunge uno («container centoventicinque» → «152»), o le parole si somigliano meno di 0,6
  («ferma jellyfin» → «ferma proxmox»), valgono quelle sentite. Le correzioni giuste delle prove stanno tutte sopra 0,8. Non ferma tutto: «spegni la luce» → «accendi la luce» si somiglia (0,72). Per
  questo la barra della chiamata mostra anche le parole sentite, quando il controllo le ha cambiate.
- **Dettatura e note vocali di Telegram:** si usa solo il testo corretto. Un dettato è `private` finché l'utente non lo invia. Oltre 2000 caratteri il testo resta com'è.
- **Un nome sentito male** e poi corretto a voce («no, intendo gli occhiali con…») non finisce nella ricerca: il router lo sa.
- **Il vocabolario si scrive come si pronuncia:** con «IQ2_S» correggeva «la IQ2», detta giusta.

Risultati, attraverso il codice vero (Qwen4-35B-A3B, 0,25-0,45 s a frase):

| Prova | Prima | Dopo |
| :--- | :--- | :--- |
| Rumori che fanno agire la chiamata, su 57 | 41 | 1-2 |
| Parole sbagliate nelle frasi tecniche (Nano) | 6,64% | 3,18% |
| Termini tecnici giusti | 103 su 136 | 128 su 136 |
| Parole sbagliate nell'italiano comune (60 frasi) | 2,02% | 2,09% |
| Esito giusto, 115 frasi usate per mettere a punto l'istruzione | | 110-112 |
| Esito giusto, 48 frasi nuove | | 43-45 |
| Esito giusto, 22 aggiunte e reazioni mentre prepara o parla | | 22 |

Gli errori rimasti trattano quasi sempre come richiesta una frase spezzata o un rumore, cioè come prima del controllo. Nessuna richiesta di fermare un lavoro è diventata un semplice «stop».

### 5.3 Quanta voce serve per interrompere

Il rilevatore decide a pezzi di 32 ms. «Stop» letto da quattro voci, in otto allineamenti:

| Voce di fila | «Stop» persi, su 32 | Rumori che sospendono la voce, su 360 |
| :--- | :--- | :--- |
| 384 ms (prima) | 21 | 12 |
| 288 ms | 11 | 16 |
| **256 ms** | **0** | 20 |
| 192 ms | 0 | 29 |

Un rumore in più ora costa solo una pausa di 1-2 secondi: poi la voce riprende.

### 5.4 Provato e scartato

- **Smart Turn 3.2**, un modello che dice se la frase è finita: trova la fine nel 99% dei casi, ma prende per fine anche il 61% delle pause interne.
- **Lasciare tutto al modello che ascolta**, con il vocabolario nel prompt: Qwen3-ASR lo usa bene, ma scrive parole per quasi ogni rumore.

### 5.5 Limiti

L'audio non si salvava, quindi il confronto usa registrazioni pubbliche e voci sintetiche: sulla voce dell'utente, con il suo microfono, l'ascolto non è misurato. Per farlo c'è l'opzione qui sotto.
Un nome che non è nel vocabolario né nella conversazione si sbaglia ancora: «Rokid Glasses» è diventato «Rocky the Glasses» nella prima chiamata dopo queste correzioni.

### 5.6 L'audio delle chiamate, per un giorno

Deciso dall'utente il 24/12/2026 e fatto: un'opzione, **spenta di base**, che conserva le frasi delle chiamate per 24 ore, per misurare l'ascolto sulla sua voce. Il codice è in
[`call_audio.py`](../../backend/app/channels/call_audio.py).

- **Che cosa:** ogni frase chiusa dal rilevatore di voce, in WAV (16 kHz, mono, 16 bit), con un JSON accanto: quando, chiamata, conversazione, parole del riconoscitore per quella frase (`heard`, vuoto se
  non ne ha sentite), esito e testo del controllo (`kind`, `text`; vuoti se non c'è stato, per esempio perché l'utente ha ripreso a parlare), che cosa faceva l'assistente (`idle`, `preparing`,
  `saying`), chi ascoltava. Il testo del controllo è quello dell'intera frase fin lì, quando ha unito più pezzi; con il controllo spento o fallito sono `request` e le parole com'erano. Solo le chiamate: non la dettatura, non Telegram.
- **Quando:** il salvataggio gira in un thread e la risposta non lo aspetta. Una frase ancora in trascrizione quando la chiamata si chiude non si salva. Vale il valore dell'opzione all'inizio della chiamata
  **e** quello al momento di salvare, riletto dopo la scrittura.
- **Dove:** `CALL_AUDIO_DIR` (vuoto = `<DATA_DIR>/call_audio`), che non si cambia dalla UI; directory 0700, file 0600, nomi fatti dal server. La compose di produzione usa un volume in `/var/tmp`, che i
  backup dei container di solito saltano: una copia di backup terrebbe l'audio ben oltre un giorno.
- **Quanto:** 24 ore dalla frase, poi si cancella: all'avvio, ogni ora e a ogni nuovo salvataggio. Tetto di 500 MB: oltre, se ne vanno le più vecchie.
- **Si cancella subito** spegnendo l'opzione (anche con «Ripristina il .env»), con «Cancella ora», eliminando la conversazione (le sue frasi) o tutte le conversazioni. Vale anche per le frasi che si stanno
  ancora elaborando.
- **Chi lo legge:** nessun tool dell'agente, nessun provider e nessuna route restituisce l'audio: `GET` e `DELETE /v1/voice/recordings` dicono solo quante frasi ci sono, quanto durano, quando scade la
  prima, e le cancellano. `inspect_image`, che legge la directory dei dati, esclude questa. Il codice che gira nel processo del backend (Python senza sandbox dopo
  l'approvazione, script dell'installazione negli step di codice delle automazioni) vede tutto il suo disco, quindi anche l'audio.
- **Si vede:** durante la chiamata la barra dice che l'audio viene conservato.
- Un salvataggio che non riesce non disturba la chiamata. Le parole non vanno nei log.

## 6. Decisioni

Deciso dall'utente il 23/12/2026 e fatto: i titoli al modello della conversazione; HTTPS per la Web UI, solo in rete locale e VPN; il confronto delle voci.

La voce della chiamata, scelta dall'utente il 23/12/2026: Piper `paola-medium`.

## 7. Ordine

| Fase | Contenuto | Finita quando |
| :--- | :--- | :--- |
| V1 ✅ | Dettatura e lettura | provata in un browser vero su computer e telefono simulato; resta la prova con un microfono vero |
| V2a ✅ | I tool per i propri task | «a che punto è?» riceve una risposta giusta in chat: provato con il modello locale |
| V2b ✅ | La chiamata senza lavori lunghi | sotto i 4 s dalla fine della frase alla voce: 2,8-3,8 s senza strumenti |
| V3 ✅ | Delega e annunci nella chiamata | un controllo dei container e una ricerca lunga avviati, interrogati e annunciati parlando |
| Ascolto ✅ | Controllo delle parole, server di ascolto, lunghezza secondo la richiesta | dalle chiamate vere del 24/12: [sezione 5](#5-ciò-che-si-è-sentito-24122026) |
| Audio ✅ | Scelta di microfono e uscita in chiamata, [sezione 8](#8-microfono-e-uscita-nella-chiamata-28122026) | in Chromium con dispositivi finti; resta l'iPhone |
| Dopo | L'ascolto misurato sulla voce dell'utente; eco e telefono con lo schermo spento | provata dall'utente |

## 8. Microfono e uscita nella chiamata (28/12/2026)

In chiamata su iPhone la voce esce dall'auricolare, come in una telefonata, e non si potevano scegliere microfono e uscita.

**Decisione.** La pagina offre la scelta che il browser permette, guardando quali funzioni ci sono, senza provare chiamate. Il codice:
[`audioRoute.ts`](../../frontend/src/utils/audioRoute.ts) (che cosa si elenca e si può scegliere), [`callAudio.ts`](../../frontend/src/utils/callAudio.ts),
[`useCallAudio.ts`](../../frontend/src/hooks/useCallAudio.ts), e il pannello «Audio» della barra della chiamata.

La voce ha due percorsi: **diretto** (l'uscita dell'`AudioContext`, com'era) ed **elemento** (l'`AudioContext` scrive in un flusso suonato da un `<audio>`, l'unico
su cui Firefox e iPhone lasciano scegliere l'uscita).

Le righe sulle piattaforme vengono da documentazione letta il 28/12/2026, non da prove sugli apparecchi: vanno intese come probabili.

| Piattaforma | Microfono | Uscita | Percorso |
| :--- | :--- | :--- | :--- |
| Chrome ed Edge sul computer (110+) | elenco | elenco, con `AudioContext.setSinkId` | diretto |
| Firefox sul computer (116+) | elenco | elenco, con `setSinkId` dell'elemento | elemento |
| Safari sul computer | elenco | non offerta | diretto |
| Chrome su Android | elenco («Speakerphone», cuffie, Bluetooth): sposta anche l'uscita | non c'è | diretto |
| iPhone e iPad, iOS 26 | elenco | elenco dopo il permesso del microfono | elemento se le uscite sono elencate; togliendo «Prova l'altoparlante» si torna al diretto, e si ricorda |
| iPhone e iPad, iOS 18.4-18.x | elenco | di solito non elencata | diretto; «Prova l'altoparlante» passa all'elemento |
| iPhone e iPad prima di iOS 18.4 | elenco | non c'è | diretto; «Prova l'altoparlante» passa all'elemento |

- **L'uscita si mostra con almeno due voci**, con i nomi del sistema (sono nella lingua del telefono: non si cercano per nome). Altrimenti c'è una riga che dice come fare.
- **`setSinkId` su iPhone parte solo da un tocco**, senza attese davanti: fuori può restare disattivato per tutta la pagina. L'elemento si crea e parte al tocco che avvia la chiamata, anche quando
  non serve ancora. Alla prima chiamata dopo un caricamento le uscite non si conoscono al tocco: l'uscita ricordata si applica dalla chiamata successiva.
- **`echoCancellation` resta attivo** (spento manda la voce all'auricolare) e **silenziare resta `track.enabled`** (richiudere il microfono cambia il percorso).
- **Cambiare microfono** non tocca né la chiamata né il worklet, e resta silenziato se lo era. Se il nuovo non si apre resta quello di prima; se quello in uso si stacca si passa al predefinito con un avviso.
- **La scelta si ricorda** nel browser (`call_audio`); un dispositivo che non c'è più si ignora.
- **«Dettagli»** nel pannello dà un testo da copiare: piattaforma, browser, percorso, dispositivi (tipo e nome, senza identificativi), scelte, frequenze, ultimo errore.
- **Scartato:** un collegamento `RTCPeerConnection` in locale per far passare la voce dal percorso delle telefonate.

**Provato** in Chromium headless con dispositivi finti, sui due percorsi: cambio di microfono con il silenziamento, sospendi, riprendi, butta, chiusura. Tempi tra la chiamata al metodo e il
suono preso all'uscita delle voci (percorso diretto) o dall'elemento, mediane di 7 giri, ripetute 5 volte con la macchina carica:

| | Sospensione | Ripresa | Scarto | Avvio |
| :--- | :--- | :--- | :--- | :--- |
| Diretto | 20-33 ms | 8-11 ms | 28-29 ms | 5-21 ms |
| Elemento | 24-25 ms | 8-10 ms | 26-29 ms | 13-45 ms |

Sospensione, ripresa e scarto sono uguali. L'avvio oscilla molto tra un giro e l'altro (0-50 ms su entrambi i percorsi): in 3 prove su 5 le mediane coincidono, in 2 l'elemento parte 25-40 ms dopo.
La misura si ferma prima della scheda audio: il ritardo che l'elemento aggiunge su un apparecchio vero non è misurato. Il percorso diretto è quello di prima.

**Da controllare su un iPhone vero** (nessuno è stato provato):

1. In chiamata, da dove esce la voce all'inizio; in «Audio», se compare «Uscita» e con quali nomi.
2. Se scegliendo l'altoparlante la voce ci passa davvero, e tornando all'altra voce torna indietro.
3. Se «Uscita» non c'è: se «Prova l'altoparlante» sposta la voce, e se togliendolo torna come prima.
4. Con l'altoparlante, se l'agente si interrompe da solo sentendo la propria voce.
5. Se parlare sopra ferma la voce in fretta come prima, e se la risposta arriva con lo stesso ritardo.
6. Con una cassa o delle cuffie Bluetooth: se compaiono, se si possono scegliere, e che cosa succede spegnendole.
7. Cambiando microfono in chiamata: se la chiamata continua, se l'uscita resta, se il silenziamento resta.
8. Dopo una telefonata arrivata o lo schermo spento: se voce e microfono ripartono.
9. Dopo aver ricaricato la pagina: se la seconda chiamata riprende la scelta fatta.
