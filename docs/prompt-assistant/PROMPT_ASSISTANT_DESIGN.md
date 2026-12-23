# Assistente per le richieste: «Migliora»

Stato: riscrittura e pulsante manuale costruiti il 2026-12-23. Modalità guidata, brief per gli esecutori esterni e per le
automazioni: non iniziati.

## 1. A cosa serve

Una richiesta scritta di fretta («cerca 2070 usata 120-250 vinted subito») diventa una richiesta completa, che l'utente legge
e manda. La riscrittura rende espliciti obiettivo, oggetto e risultato atteso già presenti nel testo; non aggiunge vincoli,
passi o conoscenze.

## 2. Scelte

1. **Visibile, mai automatica.** Il testo riscritto torna nel campo del messaggio: si legge, si corregge, si annulla
   («Torna al mio testo») e si invia a mano. Diventerà automatica in qualche modalità solo se le misure lo giustificano.
2. **Non cerca contesto.** Memoria e web restano ai nodi del turno (`retrieve_memory`, `web_prefetch`). La riscrittura vede
   solo il messaggio e gli ultimi scambi, per sapere a cosa si riferisce «quello».
3. **Chiede invece di indovinare.** Se manca un dato senza cui il lavoro non può cominciare e che i tool non possono
   trovare, torna una domanda e il testo resta com'era.
4. **Una chiamata sola, senza ragionamento.** Ruolo `brief` in `llm/roles.py`: metriche proprie, e può andare a un altro
   modello con `ROLE_MODELS`.

## 3. Come funziona

- `agent/brief.py`: `improve(text, tag, conversation, model) -> Brief(prompt, question) | None`.
- `POST /v1/brief`: testo, conversazione, provider, modello, livello di sensibilità, incognito. **Non salva nulla**: il
  livello scelto vale per la chiamata, ma diventa della conversazione solo quando il messaggio parte. L'etichetta della
  chiamata unisce quella del testo e quella degli ultimi scambi, quindi valgono le stesse regole dei turni sui provider
  esterni. In incognito gli scambi precedenti non si leggono.
- Web UI: bacchetta accanto all'invio, solo quando c'è del testo. Se intanto l'utente ha continuato a scrivere, il
  risultato si scarta. Se il modello scelto ne scaricherebbe un altro dalla GPU, prima si chiede, come per un messaggio.

## 4. Misure

Suite `brief` (`evals/cases/brief.json`, 25 casi inventati sul tipo di richieste reali): ogni dettaglio presente (`keep`),
niente di aggiunto (`forbid`), lunghezza contenuta (`max_growth`), domanda solo quando serve (`ask`).
Suite `multistep` con `--input rough|improved`: le stesse 12 richieste scritte di fretta, passate così o riscritte.

Qwen4-35B-A3B (IQ2_S) su NInfer, 3 esecuzioni per caso, 2026-12-23:

| Misura | Risultato |
|---|---|
| `brief`, versione finale del prompt | 75/75; 0,3 s per riscrittura, testo 1,7 volte l'originale |
| `multistep`, richieste scritte di fretta | 9/36; 7,5 chiamate ai tool per richiesta |
| `multistep`, le stesse riscritte | 10/36; 7,0 chiamate |

- **Nessun guadagno misurato sull'esito dei compiti**: la riscrittura resta manuale. Quasi tutti i fallimenti, con e senza
  riscrittura, vengono dal numero di chiamate oltre il limite del caso, che il testo della richiesta non cambia.
- **Quei numeri di `multistep` sono troppo bassi per colpa della prova** (trovato e corretto lo stesso giorno): alcuni casi giravano con la data di oggi
  su dati di ottobre, e nel limite contavano anche le chiamate a tool che il caso non simula. Con la prova corretta i testi scritti bene passano 36/40,
  e 6/6 nei due casi che restavano (uno non accettava «GiB», l'altro non simulava il DNS). Il confronto scritti di fretta / riscritti non è stato rifatto.
- Le prove hanno trovato tre difetti del prompt, corretti e fissati da casi della suite: aggiungeva «e come risolvere» a chi
  chiedeva solo il perché (4 richieste su 12), leggeva «vinted subito» come «Vinted, disponibile subito», chiedeva «quale
  wiki?» invece di lasciarla cercare all'agente. Le due esecuzioni `multistep` sono precedenti a queste correzioni.
- **Limite noto**: un riferimento molto generico («approfondisci l'altro» dopo un confronto tra due opzioni) può restare
  ambiguo nel testo riscritto.

## 5. Prossimi passi

1. Raccogliere l'uso reale del pulsante prima di estenderlo.
2. Modalità guidata: poche domande con risposte pronte, per le richieste che partono in Act e Plan.
3. Lo stesso componente per i brief agli esecutori esterni e per le automazioni, dove il testo gira senza nessuno davanti.
