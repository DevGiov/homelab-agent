# X5: la revisione di sé

> 31/12/2026. L'assistente rilegge le conversazioni passate, trova dove ha servito male l'utente e propone correzioni con le prove. Decide l'utente: niente cambia da solo, né una regola né il codice.

## 1. Che cosa legge

- Le conversazioni **dell'amministratore**, una per volta, **solo sul modello locale** (`perception.model.ask`: privata, non attendibile, precedenza più bassa).
- Mai quelle isolate, in incognito (non sono salvate) o degli altri utenti (stanno in un altro database). Un messaggio `secret` diventa «[messaggio riservato]».
- Di ogni conversazione solo ciò che è cambiato dall'ultima lettura, con le ultime battute lette come contesto. Alla prima volta gli ultimi 14 giorni.
- **Spenta di base.** Accesa, una volta alla settimana, di notte (2–6, ora di Roma). Il pulsante «Rivedi adesso» vale per una volta e non la accende.

## 2. I problemi

`app.review.find`: per ogni conversazione, tipo (`correction`, `wrong`, `missing`, `tool`, `friction`, `style`), messaggio, frase copiata, una riga di spiegazione. **Il codice tiene solo quelli la cui frase sta davvero in quel messaggio.**

Misurato con la suite `review` (14 conversazioni inventate, 6 delle quali andate bene) sul modello predefinito, tre giri: 42 su 42, mezzo secondo a conversazione.

I problemi restano 90 giorni. Cancellare o isolare una conversazione cancella i suoi, e le proposte in attesa che reggevano solo su di loro. Vale anche se succede mentre il modello legge.

## 3. Le proposte

Finita la lettura, una seconda chiamata mette insieme i problemi non ancora in una proposta, con gli strumenti che falliscono spesso (contati dal codice: almeno 3 errori e almeno 1 chiamata su 5, negli stessi giorni).

- Una proposta vuole **almeno due prove**. Uno strumento che fallisce spesso basta da solo: sono già almeno tre errori contati. Un problema solo resta da parte, e conta la volta dopo.
- Una prova regge una proposta sola. Una regola deve nominare uno strumento che compare nelle sue prove, altrimenti diventa una correzione.
- Al massimo 5 per giro. Quelle già in attesa, accettate o scartate negli ultimi 90 giorni si dicono al modello, perché non le ripeta; un titolo uguale, o gli stessi errori contati, li ferma il codice.
- Misurato con la suite `review_group` (7 casi inventati) sul modello predefinito, tre giri: tutti giusti.
- Due tipi, nella casella «Proposte» (`source_id: "review"`):

| `type` | Che cos'è | Accettare |
| :--- | :--- | :--- |
| `rule` | Una nota su come usare uno strumento (`tool`) | La aggiunge alle procedure approvate (`tool_note`) |
| `fix` | Una correzione del programma | Crea un appunto `private`; da lì la strada di sempre: appunto, progetto, lavoro su un ramo |

Una proposta non può toccare conferme, permessi o regole di sicurezza: quelle stanno nel codice, e una regola è solo testo per il modello.

## 4. API

| Route | Cosa |
| :--- | :--- |
| `GET /v1/review` | `{"enabled": bool, "running": bool, "last_run": iso \| null, "conversations": n, "problems": n, "failed": bool}`: dell'ultimo giro finito; `problems` sono quelli non ancora in una proposta |
| `POST /v1/review` | 202 `{"started": true}` o `{"started": false, "reason": "running"}` |
| `PUT /v1/review` | `{"enabled": bool}` → come `GET` |
| `GET /v1/proposals` | una proposta `rule` o `fix` ha in più `evidence: [{"thread_id", "title", "quote", "summary"}]` (quelle che ci sono ancora) e, per `rule`, `tool: string` |

Risultato di `accept`: `{"kind": "rule", "procedure_id", "created"}` o `{"kind": "note", "note_id", "created"}`.

## 5. Interfaccia

Nella pagina «Proposte», sopra l'elenco da decidere, un riquadro «Revisione»: una riga che dice che cosa fa e che legge le conversazioni solo sul modello locale, il pulsante «Rivedi adesso», l'interruttore «Ogni settimana», quando è finita l'ultima e quante conversazioni ha letto. Mentre gira si aggiorna da solo.

La scheda di una proposta `rule` («Regola», «Aggiungi la regola», con il nome dello strumento) o `fix` («Correzione», «Segna da fare») elenca le prove: la frase, la spiegazione e il link alla conversazione.

## 6. Come gira

Nel lavoratore della percezione (che c'è sempre, anche a percezione spenta), una conversazione per passo: un riavvio non perde niente, e una conversazione in corso ha la precedenza. Se il modello non risponde si riprova dopo 5 minuti; alla terza volta il giro finisce come non riuscito e riprende un'altra notte da dove era arrivato. Al massimo 60 conversazioni per giro.

Codice: `backend/app/review/` (`find`, `group`, `store`, `service`), dati in `perception.db`. Test: `tests/test_review.py`.
