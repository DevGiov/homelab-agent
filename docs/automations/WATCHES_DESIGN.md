# Avvisi: «avvisami quando…»

Stato: 31/12/2026, in uso, provati dal vivo con il modello vero (sezione 10). Chiudono la fase A4 di Horizon e la fase 7 di Scout. Codice: `backend/app/automations/watches/`, tool in `backend/app/registry/watches_tool.py`, pagina in `frontend/src/components/automations/watches/`.

## 1. Che cos'è un avviso

Una chiamata di sola lettura che in chat funziona già, ripetuta ogni tanto, più una condizione. Quando compare qualcosa di nuovo che la soddisfa, l'utente riceve un messaggio.

| Parte | Esempio |
| :--- | :--- |
| Che cosa, in parole semplici | «ThinkPad T480 sotto 200 euro» |
| Strumento e argomenti, fissi | `scout__shop_search {"query": "thinkpad t480"}` |
| Condizione su un numero (facoltativa) | `price` sotto 200: la controlla il codice |
| Condizione a parole (facoltativa) | «in buone condizioni»: la giudica il modello locale |
| Frequenza e scadenza | ogni 8 ore, per 90 giorni |

Non è un'automazione con un passo solo: non ha step, modello scelto, modalità di sicurezza o cron, e ha una memoria di ciò che si è già visto. Riusa lo scheduler, l'audit, le notifiche e la pagina delle automazioni.

**Creazione.** La chiamata si esegue subito, una volta. L'utente vede che cosa trova adesso e quello conta come già visto. Se la prova fallisce, l'avviso non nasce.

**Fonti che non rispondono (Scout).** Se alla prova una fonte è giù, l'avviso nasce lo stesso e la risposta lo dice. Di ogni fonte si ricorda se ha mai risposto: la sua prima risposta conta come già vista, anche se era spenta e si accende mesi dopo. Il prezzo è che una novità vera in quella prima risposta non si segnala; si vede nella pagina, con «c'era già».

**Due forme di risultato**, riconosciute alla creazione:

* **elenco** (annunci, voli, articoli, terremoti, allerte, le voci di un feed RSS o Atom letto con `http_get`): è nuovo ciò che non si era mai visto;
* **stato** (un sensore, una pagina, una previsione): conta il passaggio da «no» a «sì». Finché resta «sì» non si ripete; se torna «no» e poi «sì» è un fatto nuovo. Senza condizione si accetta solo per una pagina web («avvisami quando cambia»): una previsione cambia a ogni lettura.

Anche una ricerca web vuole una condizione a parole: ogni volta trova pagine diverse, e da sole non sono una novità.

## 2. Il ciclo di un controllo

```
ogni minuto: c'è una chiamata a voce? → si salta
  qualcosa aspettava (ore di silenzio, limite del giorno) e adesso può partire? → si manda
  avviso scaduto?            → si chiude, con un messaggio
  strumento ancora valido?   → no: si ferma, con un messaggio
  i dati possono ancora uscire verso quella fonte?  → no: si ferma, con un messaggio
  chiamata → errore? si riprova più tardi, «non controllato»
  codice: che cosa è nuovo, e il numero ci sta?
  modello locale: la condizione a parole, solo su ciò che resta
    il testo non basta? → apre la voce (descrizione intera e prime foto) e giudica di nuovo
  un messaggio solo per tutte le novità (nelle ore di silenzio solo le allerte; il resto aspetta)
```

Un controllo alla volta, in tutto il servizio (`service.LOCK`). «Controlla adesso» passa dalla stessa strada.

## 3. Chi decide che cosa è nuovo

| Domanda | Chi | Come |
| :--- | :--- | :--- |
| È la stessa cosa di prima? | Codice | `source`+`id` (Scout); il solo `id` (Horizon, un feed); poi l'indirizzo; altrimenti un'impronta dei testi, senza numeri, date di pubblicazione e ore di lettura |
| Il prezzo è sotto 200? | Codice | campo, sopra/sotto, valore. «1.299» è ambiguo e non si legge; una misura di casa la scrive un programma, e lì il punto è il decimale |
| È nella stessa valuta? | Codice | il limite è in euro se l'utente non dice altro. Un prezzo in un'altra valuta non si confronta: si segnala, e il messaggio dice che il limite non è verificato |
| È vecchio? | Codice | senza un numero nella condizione, ciò che ha una data di oltre 7 giorni prima dell'avviso è solo salito nell'elenco |
| È un'allerta? | Codice | livello 0 non è un'allerta; una che peggiora è nuova, una che si riduce no; un livello non trasmesso non è né un'allerta né «nessuna allerta» |
| Risponde a «in buone condizioni»? | Modello locale | sì o no, una voce per chiamata |

* Un annuncio già visto a 250 euro che scende a 190 è una novità: la condizione si ricontrolla a ogni lettura finché non è vera.
* Una cosa già detta non si ripete mai, neanche se il prezzo risale e riscende, e neanche se scende ancora: segnalato a 190, a 150 tace.
* La stessa frase di uno stato («la pagina è cambiata») che aspetta di partire si dice una volta, con il dato più recente.
* **Fallisce dalla parte prudente.** Fonte che non risponde, nessuna fonte attiva, bollettino scaduto, elenco che non si legge, più di 5000 voci, un numero che nessuna voce ha, una pagina troppo lunga per la condizione, modello non raggiungibile: «non controllato, riprovo», mai «niente di nuovo» e mai un avviso. Le voci in attesa del modello restano salvate: si giudicano dopo, senza interrogare di nuovo la fonte.
* **Risposta del modello non valida:** conta solo per quella voce. Dopo tre volte la voce è «non valutabile» e si vede così nella pagina; se cambia, si riprova. Una voce che non riesce passa in fondo alla fila: non ferma le altre.
* Di una voce il modello legge prima il titolo e i numeri, poi i testi, con i lunghi accorciati. Una pagina lunga si legge a pezzi (fino a 26.500 caratteri).
* **Quando il testo non basta** (un titolo generico, il seriale solo nelle foto) il modello lo dice, e il codice apre quella voce: descrizione intera e fino a 4 foto, se il modello caricato vede le immagini. Il secondo giudizio vale. Serve uno strumento di dettaglio gemello di quello di ricerca (`…_search` e `…_get`, dello stesso server, con gli argomenti `ref` e `photos`): oggi annunci e alloggi di Scout. Se il testo basta, in un senso o nell'altro, non si apre niente.
* **Una voce che non si apre** (la fonte non risponde) non è un no: si riprova come per una risposta non valida, e dopo tre volte è «non valutabile». Codice: `detail.py`.
* Ciò che si è già visto si dimentica dopo 60 giorni che la fonte non lo mostra più.

## 4. Limiti

| | Minimo | Se l'utente non dice niente |
| :--- | :--- | :--- |
| Cose di casa (`things_read`) | 5 minuti | 15 minuti |
| Pagina web (`http_get`) | 1 ora | 6 ore |
| Servizio MCP | 1 ora | 4 ore |
| Fonte non ufficiale (`access` diverso da `official`, o non noto in una risposta di Scout) | 3 ore | 8 ore |
| Ricerca web | 6 ore | 24 ore |

* Fino al 10% di ritardo a caso su ogni intervallo. Dopo un errore si riprova dopo un'ora, poi due, quattro…, mai prima del minimo della fonte e mai oltre l'intervallo.
* 5 messaggi al giorno per avviso, contati nel giorno in cui partono: il resto aspetta il giorno dopo, in un messaggio solo, senza attendere il controllo successivo. Se l'avviso scade o si ferma, ciò che è pronto si manda prima, fuori dal limite.
* 8 voci giudicate per controllo; le altre dopo 5 minuti, senza ripetere la ricerca. Di queste se ne aprono al più 4 per volta: sono richieste in più alla fonte.
* Scadenza: 90 giorni se non si dice altro, al massimo un anno; la dice la risposta e si rinnova dalla pagina. 30 avvisi attivi al massimo.
* «Controlla adesso»: non prima di 15 minuti dall'ultimo controllo per fonti non ufficiali e ricerca web, 1 minuto per il resto.
* **Modello:** solo quello già caricato sul server di casa, con la precedenza più bassa (`tasks.gate`). Non se ne carica e non se ne toglie mai uno: se non ce n'è, o se cambia mentre si aspetta, si riprova dopo 5 minuti. Dopo 12 ore di attesa l'utente lo sa, una volta.
* **Guasti:** un messaggio al terzo controllo fallito di fila, poi più niente finché non torna a funzionare. Uno anche per una fonte che tace da 3 giorni mentre le altre rispondono.
* **Una chiamata a voce che comincia a metà controllo:** il modello non riceve altre domande, nemmeno tra una voce e l'altra.

### Ore di silenzio

`WATCH_QUIET_HOURS`, di base `00:00-09:00`, ora di casa (quella del processo, `TZ`); anche a cavallo della mezzanotte; vuoto = mai. Stesso formato di quelle della percezione, ma un'impostazione a parte, solo nel `.env`. Un valore che non si legge vale quello di base.

* **Si controlla come sempre, ma non parte niente:** né novità, né guai (fonte che non risponde, modello mancante, fonte che tace), né «ho fermato» e «scaduto».
* **Alla fine delle ore** ciò che aspetta parte entro un giro dello scheduler, anche se il prossimo controllo è tra un giorno: un messaggio solo con tutte le novità di un avviso, poi gli altri. Ciò che aspetta sta nel database (le voci `fits` e `watch_notices`), quindi un riavvio non lo perde e non lo ripete.
* **Eccezione: le allerte della protezione civile** (`items.alert_level`) partono subito, a qualunque ora; le altre novità dello stesso avviso aspettano. I terremoti non sono nell'eccezione.
* **«Controlla adesso» non è di notte:** chi l'ha premuto è sveglio, e riceve anche ciò che aspettava.
* **Un guaio finito prima della fine** (la fonte è ripartita, il modello è tornato) non si dice più.
* **In pausa o eliminato dall'utente** nel frattempo: non parte niente. Di un avviso in pausa le novità restano, e partono se lo si riprende; i guai di allora si scartano. Riprendere un avviso fermato o scaduto annulla anche «ho fermato» o «scaduto» non ancora mandato.
* La pagina dice le ore e, su ogni avviso, se qualcosa le aspetta.

## 5. Sicurezza

* **Solo strumenti di sola lettura**, controllati alla creazione e a ogni giro: `policy.is_view_tool` e insieme `not policy.leaves_trace` (tra i primi ci sono anche scritture che non chiedono conferma). Dei tool interni solo ricerca web, `http_get` senza intestazioni e `things_read`. Mai un comando shell.
* **Uno strumento cambiato ferma l'avviso:** non più di sola lettura, bloccato, un altro server o indirizzo dietro lo stesso nome, argomenti che non accetta più. Se manca (server spento) è un guasto, non un cambiamento.
* **Il nome dello strumento deve esistere esatto.** Se manca il prefisso del server, l'errore dice quello completo.
* **Ciò che si approva è ciò che gira.** Strumento e argomenti non si cambiano: si elimina l'avviso e se ne crea un altro. Dalla pagina cambiano solo frequenza, pausa e scadenza.
* **Uscita di dati.** Per il controllo dei flussi gli argomenti di `watch_create` vanno dove va lo strumento controllato, quindi la scheda di conferma dice anche questo. Con l'avviso si salvano l'etichetta e l'uscita approvata. A ogni giro `can_flow` decide di nuovo: se la fonte non può più ricevere quei dati, l'avviso si ferma; non nascono richieste di approvazione in sottofondo.
* **Ciò che aspetta non perde l'etichetta.** Il messaggio prende quella dell'ultimo risultato; finché ci sono voci da dire o da giudicare, un risultato meno riservato non la abbassa.
* **L'etichetta** è quella del turno. Se viene solo dai ricordi richiamati e il modello locale verifica che il testo non li rivela (design della sensibilità, 9.8), vale quella senza ricordi: altrimenti ogni messaggio su Telegram sarebbe trattenuto.
* **Il messaggio** lo scrive il codice. I testi della fonte sono tra virgolette, senza formattazione, indirizzi, menzioni o caratteri invisibili, accorciati; il link ha per nome il sito a cui porta; l'ultima riga dice che titoli e link vengono dalla fonte. Esce da `hub.notify`, con l'etichetta di argomenti e risultato: oltre il livello del canale arriva solo «Un tuo avviso ha trovato qualcosa di nuovo». Non entra in nessuna conversazione: l'agente non lo legge.
* **Il giudizio del modello** riceve i risultati come contenuto non attendibile e può solo dire quali voci vanno bene. Ogni voce ha una chiamata sua: un annuncio che gli dà ordini può far segnalare o tacere solo sé stesso.
* **Aprire una voce** non era nella chiamata approvata, quindi non usa quel permesso: lo strumento di dettaglio deve essere di sola lettura, e se chiede una conferma o i dati dell'avviso non possono andarci non si apre (resta il giudizio sul testo). Riceve solo il riferimento che la fonte ha dato. Le foto sono contenuto non attendibile come il testo.
* **Un errore di `watch_create` che cita la fonte** (la prova non riuscita, i nomi dei campi) è contenuto non attendibile come un risultato.
* **Solo l'amministratore.** Le route rifiutano gli ospiti, e nessun ruolo può avere questi strumenti (`grants.nature`).
* **Log:** nome dello strumento ed esito, mai argomenti o risultati. L'audit registra ogni controllo come le altre chiamate (modalità `watch`).

## 6. Conferma

`watch_create` chiede conferma a una persona, come la creazione di un'automazione (classe `automation_change`, che il revisore della modalità auto non approva). Il motivo è lo stesso: è un'azione che va avanti da sola per mesi, e una pagina letta nel turno potrebbe averla suggerita. In più la scheda è il punto in cui si vede l'esatta chiamata che partirà ogni volta. Vale un permesso già dato, e in modalità `dangerous` non si chiede: come per le automazioni.

`watch_stop` non chiede: si annulla con un tocco, e chi dice «smetti» non vuole una domanda. `watch_list` legge.

**Conversazioni isolate e in incognito.** Creare o fermare un avviso lascia una traccia fuori: chiede sempre conferma, con un permesso che vale solo lì. In incognito l'avviso non ricorda da quale conversazione nasce. In una chat pulita si vedono solo gli avvisi nati lì; quelli di una conversazione isolata non si vedono dalle altre. La pagina li mostra tutti.

## 7. Strumenti per il modello

| Strumento | Argomenti |
| :--- | :--- |
| `watch_create` | `what`, `tool`, `arguments`; facoltativi: `field` con `below` o `above`, `currency`, `condition`, `every_hours`, `days` |
| `watch_list` | nessuno |
| `watch_stop` | `watch_id`, facoltativo se l'avviso attivo è uno solo |

Gruppo `watches`. Annullamento: un avviso creato si elimina, uno fermato riparte (`watch_delete` e `watch_resume`, interni). Se `field` non esiste nei risultati di prova, l'errore elenca i campi numerici che ci sono. Se alla prova non c'è nessun risultato il campo non si può verificare, e la risposta lo dice.

## 8. Decisioni prese

1. Tabelle in `automations.db` e lavoro nello scheduler delle automazioni: se è spento gli avvisi non girano, e lo dicono la pagina e la risposta in chat.
2. Una scheda «Avvisi» in Automazioni, con un numero sulla voce della navigazione finché non si apre.
3. Prima si segna «detto», poi si manda su Telegram: se Telegram non risponde il messaggio resta nell'app e la pagina lo dice. L'alternativa è il rischio di un doppione.
4. Il ruolo `watch` non si configura: usa sempre il modello caricato.
5. Un avviso identico a uno attivo non si crea: si risponde che c'è già.
6. Ore di silenzio dalle 24 alle 9, tranne per le allerte della protezione civile (utente, 31/12/2026).
7. La conferma alla creazione resta (utente, 31/12/2026).
8. Un prezzo che scende ancora dopo essere stato segnalato tace (utente, 31/12/2026).
9. La creazione dalla pagina aspetta di vedere se serve: per ora solo in chat (utente, 31/12/2026).
10. L'avviso guarda le foto quando il testo non basta (utente, 01/01/2027).
11. I terremoti di notte aspettano le 9 (utente, 01/01/2027).

## 9. Decisioni aperte, per l'utente

Nessuna.

## 10. Prove dal vivo (31/12/2026)

* Scelta degli strumenti: 48 casi su 48; tipo di richiesta 23 su 23. Giudizio delle condizioni: 10 casi inventati su 10, compreso un annuncio che dà ordini al modello, e 12 titoli su 12 per «ThinkPad T480».
* «Avvisami se esce un ThinkPad T480 sotto 200 euro»: al primo tentativo erano novità anche tastiere, docking station e altri modelli, in ordine di prezzo. Ora chi cerca a parole (argomento `query`) fa sempre valutare che la voce sia la cosa cercata, e l'ordine è dal più recente se lo strumento lo ha.
* «Avvisami se c'è un terremoto sopra 2,9 in Italia»: tolti dalla memoria tre eventi, «Controlla adesso» ha segnalato solo quello giusto (scartati uno in Albania e uno di 2,8).
* Su Telegram è arrivata la frase generica, perché i risultati di un server non classificato sono privati: in Impostazioni > MCP si può dare una regola anche a un solo strumento.
* «Quali avvisi ho?» e «Smetti di avvisarmi»: giusti. Non provati: chiamata a voce durante un controllo, un avviso creato da Telegram, più giorni di funzionamento, le ore di silenzio (aggiunte dopo, coperte solo dai test).
