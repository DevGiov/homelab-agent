# Le richieste di approvazione in chat: contratto

**Data:** 28 dicembre 2026. **Stato:** in costruzione. Sopra [AUTO_MODE_DESIGN.md](AUTO_MODE_DESIGN.md).

Una richiesta è temporanea: chiede una cosa, aspetta, e quando è decisa lascia il posto alla risposta.

## 1. Cosa non andava (dall'uso reale, 23-28 dicembre)

1. **Una richiesta decisa dalla pagina Automazioni non faceva ripartire la conversazione.** L'azione partiva, in chat non arrivava niente, la scheda restava con i pulsanti e ogni clic dava 409. L'utente ha rifatto la domanda e l'azione è partita due volte.
2. **Le richieste decise restavano nella chat** come messaggi dell'assistente, con il testo tecnico (`Il tool ... richiede conferma esplicita... ID richiesta`) e la scheda grande. Entravano anche nel contesto dei turni dopo.
3. **La pagina capiva da sola se una richiesta era decisa** (se dopo c'erano altri messaggi): sbagliava in tutti e due i versi.
4. Un'ora non basta: una richiesta fatta di notte scade prima che l'utente la veda.

## 2. Backend

- **Una strada sola.** `POST /v1/automations/runs/{run_id}/approvals/{id}/resolve` per una richiesta che non è di una run fa ciò che fa `POST /v1/approvals/{id}/resolve` (`approval_resolution.resolve_request`), con la stessa risposta. Il turno o il task riprende.
- **Durata:** 24 ore per una richiesta di chat o di task. Restano 120 secondi per quelle `once:` (una cosa protetta della casa).
- **Alla ripresa di un turno di chat** la risposta (o un errore, o un'altra richiesta) prende il posto del messaggio con la richiesta: stesso id, niente si cancella e niente si sposta. L'evento `final` lo dice con `replaces_message_id`. Se nel frattempo l'utente ha scritto altro, la richiesta resta dov'è, decisa, e la risposta va in fondo. Nella traccia il passo autorizzato porta `user_decision: {"action": "approve" | "approve_thread" | "approve_always" | "deny", "at": ISO}`. I messaggi di un task non si toccano: la UI li raggruppa già.
- **L'agente rilegge la domanda**, non il testo tecnico: nel contesto dei turni dopo una richiesta vale «[Ho chiesto conferma all'utente: ...]».
- **Lo stato lo dice il server.** Ogni messaggio dell'assistente con una richiesta, nella lettura della conversazione, porta `approval_state`:

  ```json
  {"request_id": "apr_...", "status": "pending" | "approved" | "denied" | "expired" | "gone", "action": "approve" | null, "at": "ISO" | null, "expires_at": "ISO" | null, "question": "..."}
  ```

  `gone`: il server non la conosce più. Vale come decisa, senza dire come.
- **La domanda in parole semplici.** Ogni richiesta (evento di streaming, risposta, traccia, `GET /v1/approvals`) porta `question`: una frase italiana costruita dal codice, senza modello, per esempio «Scarico il film «Star Wars: Gli Ultimi Jedi (Episodio VIII)» (2017)?», «Accendo Led letto?», «Leggo la pagina deepbluembedded.com?». Senza una frase su misura: «Uso download_film di sc-downloader?».

## 3. Web UI

- **In attesa:** una scheda compatta al posto del testo del messaggio (il testo tecnico non si mostra mai). La `question`, un motivo in una riga, **Sì** e **No**, e un menu «Altro» con «Sì, per questa chat» e «Sì, sempre» quando sono ammessi. Tutto il resto (tool, parametri, motivi, parere del revisore, scadenza, id) sta sotto «Dettagli», chiuso. Fanno eccezione, sempre visibili: il testo che uscirebbe, il comando shell, l'avviso sul testo che viene da contenuto esterno.
- **Decisa** (`approval_state.status` diverso da `pending`): nessuna bolla e nessun avatar. Una riga sottile e grigia: «Autorizzato: Scarico il film ...», «Rifiutato: ...», «Scaduta: ...», che si apre sui dettagli. Se la stessa conversazione ha già il seguito, la riga sparisce da sola, perché il messaggio non c'è più.
- **Appena premuto Sì:** la scheda diventa subito la riga sottile e parte la risposta. Nessun riquadro verde, nessun JSON.
- **409 o 410 alla pressione:** la scheda si chiude con lo stato vero e la conversazione si rilegge.
- **Una richiesta in attesa più in alto** (l'utente ha scritto altro) resta decidibile, nella sua posizione; il pulsante «Serve una conferma» ci porta.
- **Pagina Automazioni:** le richieste di una chat hanno il collegamento «Apri la chat»; deciderle lì ha lo stesso effetto.
- 360 e 1280 px senza scorrimento orizzontale; pulsanti di almeno 40 px sul telefono; axe 0 violazioni; tema chiaro e scuro.

## 4. Verifica

- Test per ogni punto. Dal vivo, con uno strumento che chiede conferma: decidere dalla chat, da Automazioni, da due schede insieme; ricaricare in mezzo; riavviare il backend in mezzo; lasciar scadere.
