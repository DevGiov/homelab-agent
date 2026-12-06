# T2 — Comandi sui task, approvazioni e notifiche dai canali: contratto

**Data:** 30 novembre 2026. Passo T2 di [TASKS_DESIGN.md](TASKS_DESIGN.md#8-ordine-di-costruzione-proposto), insieme a C2 e C3 di [CHANNELS_DESIGN.md](../channels/CHANNELS_DESIGN.md#5-ordine-di-costruzione). Si appoggia su T1 ([T1_CONTRACT.md](T1_CONTRACT.md)).

## 1. Precisare un task (note)

- `POST /v1/tasks/{id}/notes` con `{"text": "..."}` (da 1 a 2000 caratteri):
  - salva un evento `note` (`{"text", "source": "web"|"telegram"}`) e risponde 200 con il `TaskSummary`;
  - risponde **409** `task_finished` se il task è finito, **422** se il testo è vuoto.
  - per un task esterno con il job già sul runner, `note_notice` nella risposta (e il bot su Telegram al posto di "Nota aggiunta al task.") dice quando la nota è salvata ma non arriva all'esecutore: il livello dei dati è sopra quello della CLI (la nota resta nel registro e chiude il risultato), oppure il runner non ha risposto (si riprova). `null` quando la nota è partita o entrerà nel brief.
- **Quando l'esecutore legge la nota:**
  - **task in corso:** prima del passo successivo, come messaggio dell'utente nel loop: "Nota dell'utente arrivata durante il lavoro: <testo>". In un piano la nota non cambia i passi già decisi: si registra, e il riepilogo finale la elenca come "Note non applicate al piano".
  - **task `submitted`:** la nota si aggiunge alla richiesta quando parte.
  - **task `paused` o `input_required`:** la nota resta in attesa e si legge alla ripresa.
- La nota passa dagli stessi controlli di un messaggio dell'utente. L'etichetta è quella del messaggio, e alza il tag del task come farebbe un messaggio. Un testo da un canale vale come scritto dall'utente.
- **Nella conversazione** compare come messaggio dell'utente con `task_id` e il testo "Nota per il task: <testo>", così la cronologia dice cosa è stato chiesto.
- **Web UI:** nella scheda del task, campo "Aggiungi una nota" con il pulsante "Invia nota", attivo solo mentre il task è attivo.

## 2. Telegram e i task

- **Pulsanti sulla risposta immediata.** Quando un turno di Telegram crea un task, la risposta immediata ha i pulsanti **Pausa** e **Annulla**. Con il task in pausa: **Riprendi** e **Annulla**. Un task per un esecutore esterno ha solo **Annulla**: non si mette in pausa.
  - Ogni rifiuto di un comando ha il suo testo: "Il task è già finito.", "Il task non sta lavorando: la pausa vale solo mentre lavora.", "Il task non è in pausa.", e per un task esterno che non si mette in pausa il testo dice che si può solo annullare.
  - `callback_data`: `task:<azione>:<task_id>`.
  - "Annulla" chiede conferma con un secondo messaggio ("Annullo il task? Ciò che ha già fatto resta."), con **Sì, annulla** e **No**.
  - Il pulsante di un task finito risponde "Il task è già finito."
- **Risposta a un messaggio del task.** Un messaggio che risponde (`reply_to_message`) alla risposta immediata, o a un messaggio di notifica del task, è una nota per quel task, e il bot conferma con "Nota aggiunta al task.". Se il task è finito, il messaggio è un turno normale e il bot lo dice prima: "Il task era già finito: lo tratto come un messaggio nuovo.".
  - Il canale tiene la mappa da messaggio a task (`channel_messages`: canale, chat, id del messaggio, `task_id`), per 7 giorni.
- **`/task`** elenca i task attivi della chat corrente: richiesta accorciata e stato, ciascuno con i suoi pulsanti.
- **Sicurezza.** Valgono le regole di C1: solo utenti ammessi, solo nella loro chat privata, solo i messaggi di quella chat. Un `task_id` di un'altra chat non si comanda.

## 3. Approvazioni dai canali (C2)

- Una richiesta di approvazione nata da un turno o da un task di un canale arriva come messaggio con il tool, un'anteprima accorciata degli argomenti, il motivo e i pulsanti **Approva**, **Per questa chat** e **Rifiuta** ([CHANNELS_DESIGN 4.4](../channels/CHANNELS_DESIGN.md#44-approvazioni)). "Sempre" resta solo nella Web UI.
- L'anteprima è un'uscita: passa il controllo con il livello del canale. Se non può partire, il messaggio dice solo "Serve una conferma: apri l'app.", con il pulsante "Apri nell'app" e senza i pulsanti di risposta.
- Il pulsante chiama la stessa risoluzione della Web UI, con `resolved_by = "telegram:<id utente>"`:
  - per un turno di conversazione, il canale si iscrive al turno che riprende e consegna la risposta come un turno normale;
  - per un task, il risultato arriva con la notifica di fine task (T1).
- **Scadenza** delle richieste nate da un canale: un'ora (come quelle della chat). Un pulsante scaduto risponde "Richiesta scaduta.".
- Le approvazioni delle **run delle automazioni** con `NotificationPolicy.on_approval_needed` arrivano allo stesso modo. Hanno la scadenza delle run (24 ore) e la risoluzione delle run (`resume_run`). Una run non ha una chat: i pulsanti sono solo **Approva** e **Rifiuta**, senza "Per questa chat".

## 4. Notifiche delle automazioni (C3)

- Il runner legge `NotificationPolicy`. Alla fine di una run, `on_success` o `on_failure` secondo l'esito, chiama `ChannelHub.notify` per ogni canale di `policy.channels` registrato e configurato, verso l'utente ammesso del canale (il primo di `TELEGRAM_ALLOWED_USERS`).
- **Testo:**
  - per un successo, "Automazione «<nome>»: fatta." seguito dall'output finale accorciato;
  - per un fallimento, "Automazione «<nome>»: non riuscita — <errore>.";
  - in entrambi i casi il link alla run nella Web UI (`/automazioni`).

  Il contenuto passa il controllo con il tag della run. Se non può partire, il messaggio dice solo l'esito e il link.
- `on_approval_needed`: il messaggio di approvazione del punto 3.
- Una run di prova (`dry_run`) non notifica.
- `destination_webhook` resta per dopo.

## 5. Fuori da T2

- **Il riconoscimento in linguaggio naturale di un comando su un task** ("lascia stare", "aggiungi anche..."), punto 2 di [TASKS_DESIGN 5.5](TASKS_DESIGN.md#55-precisare-fermare-annullare-tornare-indietro). Arriva dopo, quando l'uso dei gesti espliciti dirà quanto serve.
- **Il ritorno indietro (T3).**
