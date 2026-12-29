# Telefono e orologio

Stato: disegno del 28/12/2026, approvato il 29. Costruita la fase M1 ([show_ui](M1_SHOW_UI_CONTRACT.md)); il resto no. Fonti, livelli di certezza e ciò che non si è potuto verificare: [MOBILE_RESEARCH.md](MOBILE_RESEARCH.md). Prima piattaforma: Android, con un telefono economico (4 GB, Android 13) e un Galaxy Watch 7. Poi iOS, installato fuori dall'App Store.

## 1. Cosa c'è già

Un telefono o un orologio è un **dispositivo** ([DEVICES_DESIGN.md](../channels/DEVICES_DESIGN.md)): una chiave propria che si revoca da sola, la chiamata su WebSocket (PCM a 16 kHz), il messaggio con testo e immagini, e il livello massimo di ciò che può dire. Ascolto, turni, voce e tool restano sul server. Le app sono clienti sottili: niente modelli e niente regole di sicurezza lì.

Mancano: le app, un modo di mostrare qualcosa su uno schermo piccolo, e la registrazione lunga.

## 2. L'orologio

**Come si apre:** un tasto nell'app, un riquadro, una complicazione sul quadrante, la doppia pressione del tasto Home. Non una parola di attivazione: fuori dall'assistente di sistema terrebbe acceso il microfono (circa 7 % all'ora, da una sola misura trovata).

**Chiamata:** uno schermo, un pulsante grande. Si parla, la risposta è letta. Il servizio resta attivo fino alla fine della voce anche se il polso si abbassa. Il microfono parte solo da un gesto con l'app visibile: è una regola di Android, e va bene così.

**Rete, il rischio più grande.** Per Wear OS non esiste un client Tailscale ufficiale.

| Strada | Quando | Limite |
| :--- | :--- | :--- |
| Attraverso il telefono (canale dati di Wear OS, poi la VPN del telefono) | Fuori casa | Serve il telefono vicino |
| Diretta sul Wi-Fi di casa | In casa | Solo in casa |
| Indirizzo pubblico in https con la chiave del dispositivo | Ovunque, anche con un iPhone | Espone il server: solo dopo il login e una revisione |

Si parte con le prime due, dietro la stessa interfaccia nel codice.

## 3. Interfacce generate dal modello

Il modello **non scrive codice né HTML**. Chiama un tool, `show_ui(components)`, e sceglie da un catalogo chiuso. Il server sa da quale schermo si parla e dà al modello solo ciò che lì ci sta.

| Componente | Orologio (tondo) | Telefono | Pannello 16:9 |
| :--- | :---: | :---: | :---: |
| Numero grande con unità e nota | ✓ | ✓ | ✓ |
| Titolo e testo breve | 1 riga + 3 | ✓ | ✓ |
| Indicatore o avanzamento | ✓ | ✓ | ✓ |
| Elenco | 4 voci | 10 | 12, su due colonne |
| Scelta | 3 pulsanti | 5 | 6 |
| Grafico piccolo | una linea | ✓ | ✓ |
| Immagine | | ✓ | ✓ |
| Riquadri affiancati | | | fino a 6 |

- **Un pulsante risponde all'agente**, non esegue: la scelta torna come un messaggio e passa dalle conferme normali. Non apre indirizzi.
- **C'è sempre la versione parlata:** chi non guarda non perde niente, e su un dispositivo senza schermo il tool non c'è.
- **Formato:** i messaggi di A2UI (Apache 2.0, dichiarativo, con cataloghi propri), con questo catalogo. Il disegnatore per Compose è ancora in alpha e fermo alla versione 0.9.1, quindi il catalogo si definisce sul server e ogni app lo disegna con componenti suoi. Se A2UI non regge, cambia solo l'involucro.
- **Il primo schermo è la Web UI:** si prova lì, senza app, anche con i formati tondo e 16:9 in anteprima.

## 4. L'orologio come registratore

**Cosa fa:** un comando esplicito «Registra», con l'indicatore sempre visibile. Pezzi da 1 a 5 minuti in Opus a 24 kbit/s; i silenzi si saltano. Ogni pezzo resta sull'orologio finché il server conferma di averlo, poi si cancella.

**Dove si trascrive: sul server.** Sull'orologio non ho trovato una sola misura di un modello di trascrizione. Sul telefono in prova l'unica scelta realistica in italiano sbaglia tra il 17 e il 26 % delle parole; il server usa già un modello migliore. Senza rete si conserva l'audio e si trascrive dopo.

**Quanto si tiene:** lo spazio non è il problema.

| Limite | Audio a 24 kbit/s |
| :--- | :--- |
| 500 MB | circa 46 ore |
| 1 GB | circa 93 ore |

Consiglio **1 GB e 7 giorni**: al primo dei due si cancella il più vecchio, e l'orologio lo dice. Il vero limite è la batteria: stimo dal 5 al 15 % all'ora, da misurare.

**Dopo:** la trascrizione entra nella percezione ([PERCEPTION_DESIGN.md](../perception/PERCEPTION_DESIGN.md)) come dato **privato**: solo modelli locali, e niente in memoria senza una proposta accettata. L'audio sul server si cancella dopo un giorno, come quello delle chiamate.

**Legge (Italia, da verificare per usi diversi da quello personale):** registrare una conversazione a cui si partecipa è lecito; registrare quella di altri quando non ci si è no. Perciò niente registrazione continua: si accende a mano e si spegne da sola dopo un tempo scelto, o dopo un lungo silenzio.

## 5. iOS

- **Costruirlo:** le app finali vogliono un Mac. Senza, si usano i Mac dei servizi di compilazione (da 190 a 250 minuti gratis al mese).
- **Installarlo:** con un account gratuito la firma dura 7 giorni e non ci sono notifiche push; con quello a pagamento un anno, notifiche e TestFlight.
- **Il codice comune** (protocollo, coda dell'audio, chiave) si scrive in Kotlin puro da subito, così iOS lo riusa.
- Intanto su iPhone c'è la Web UI, che dalla versione di oggi lascia scegliere microfono e uscita.

**Galaxy Watch con iPhone:** Samsung non lo supporta. Esiste un progetto aperto, Galaxios, in versione alpha, provato dal suo autore su un Watch 7: notifiche, chiamate, dati di salute. Le app dell'orologio però non usano la rete dell'iPhone, solo il Wi-Fi o l'LTE proprio. Per noi l'orologio diventerebbe un cliente indipendente, e fuori casa servirebbe l'indirizzo pubblico della sezione 2. Si valuta dopo aver provato la strada con Android.

## 6. Tre prove prima di scrivere l'app

Un'app minima, sui dispositivi veri. Ognuna può cambiare il disegno.

| # | Domanda | Prova | Se va male |
| :--- | :--- | :--- | :--- |
| 1 | L'orologio raggiunge il server fuori casa? | Una richiesta e un WebSocket con telefono in rete mobile e VPN accesa, poi con il canale dati | Si passa sempre dal telefono |
| 2 | Registrare a schermo spento regge? | Due ore al polso: batteria e buchi ogni minuto | Registrazioni brevi, o in carica |
| 3 | La voce è abbastanza veloce? | 20 scambi per strada, dal silenzio al primo suono; obiettivo sotto 2,5 s senza il modello | Suono di attesa, o solo Wi-Fi |

## 7. Ordine

| Fase | Cosa | Serve |
| :--- | :--- | :--- |
| M0 | Le tre prove | Dispositivi collegati al computer in modalità sviluppatore |
| M1 | `show_ui` nella Web UI, con le anteprime tondo e 16:9 | Niente: si può fare subito |
| M2 | App per telefono: chiamata, messaggio, scelta dell'uscita, notifiche | M0 |
| M3 | App per orologio: chiamata, riquadro, complicazione, `show_ui` | M0, M1, M2 |
| M4 | Registratore | M3, prova 2 |
| M5 | iOS | M2, scelta sull'account |

## 8. Scelte dell'utente

| # | Scelta | Consiglio |
| :--- | :--- | :--- |
| 1 | Attivare la modalità sviluppatore su telefono e orologio e collegarli una volta al computer (gli strumenti Android ci sono già) | Sì: senza M0 il resto è teoria |
| 2 | Partire da M1 mentre si preparano i dispositivi | Sì |
| 3 | Quanto audio tenere sull'orologio | 1 GB, 7 giorni |
| 4 | Account Apple | Gratuito per provare; a pagamento solo se l'app si usa davvero |
| 5 | Indirizzo pubblico per l'orologio | Non ora: dopo il login e i ruoli |
