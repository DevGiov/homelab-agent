# T7.3: appunti e proposte di progetto

> 24/12/2026. Il gradino tra una conversazione e un progetto ([T7_DESIGN](T7_DESIGN.md), punto 3). Un appunto non chiede niente; da più appunti che parlano della stessa cosa nasce una **proposta**; il progetto nasce solo quando l'utente accetta.

## 1. L'appunto

Tabella `notes` in `tasks.db`, accanto ai progetti; codice in `backend/app/notes/` (`store`, `service`, `suggest`).

| Campo | Cosa |
| :--- | :--- |
| `id` | `note_<16 hex>` |
| `text` | Da 1 a 2.000 caratteri. Lo stesso testo tra gli aperti (senza badare a maiuscole e spazi) non si doppia: torna quello che c'è |
| `origin` | `web`, `chat`, `telegram`, `device`, `proposal`; con `origin_thread` e `origin_name` (il dispositivo) quando ci sono |
| `label`, `untrusted` | L'etichetta di ciò da cui nasce: scritto dall'utente nella pagina `internal`; dalla chat quella del turno; da una proposta `private` e non attendibile |
| `status` | `open`, `used` (è in un progetto), `archived` |
| `project_slug` | Il progetto che lo contiene, o `null` |
| `created_at`, `updated_at` | UTC |

Gli appunti non scadono. Cancellare una conversazione non cancella gli appunti nati lì, ma ne toglie `origin_thread`.

## 2. Come si crea

- **Dalla chat, da Telegram, a voce, da un dispositivo:** il tool `note_add` (`text`), quando l'utente chiede di segnare qualcosa («segnatelo», «appuntati che…»). Non chiede conferma (come `propose_procedure`), tranne in una chat isolata: lascia una traccia fuori (`leaves_trace`). In incognito vale la stessa regola.
- **`/note <testo>`** nella Web UI e su Telegram: senza modello e senza turno. Senza testo dice come si usa.
- **Dalla pagina**, con un campo.
- **Dall'ascolto:** un tipo nuovo di proposta, `note`: un'idea, un proposito o un'informazione utile a qualcosa che l'utente vuole fare o approfondire, senza un'azione precisa. Accettarla crea l'appunto.

`note_list` (`query` facoltativa) li legge, anche in modalità `ask`. Il risultato porta l'etichetta più alta degli appunti che contiene; un modello che non può riceverli sa solo quanti sono (come `recall_memory`).

Non è la memoria: la memoria tiene fatti sull'utente e si riempie da sola; un appunto è qualcosa su cui tornare.

## 3. Da appunti a proposta

`suggest` mette insieme gli appunti aperti. Gira nel lavoratore della percezione, che c'è sempre, **anche a percezione spenta**: 10 minuti dopo l'ultimo appunto nuovo, se ce ne sono almeno due e l'insieme è cambiato dall'ultima volta, al massimo una volta all'ora. Oppure subito, su richiesta.

- **Solo il modello locale**, con la chiamata della percezione (`perception.model.ask`: privata, non attendibile, di fondo), ruolo nuovo `suggest`.
- **Riceve** gli appunti aperti (al più 60, i più recenti) e i titoli dei progetti non finiti. **Risponde** con gruppi: titolo, obiettivo in una o due frasi, gli appunti, il progetto esistente a cui si aggiungono (o nessuno), il perché.
- **Il codice controlla:** un progetto nuovo vuole almeno due appunti, un'aggiunta almeno uno; un appunto sta in un gruppo solo; un riferimento inventato si toglie; un gruppo fatto solo di appunti già in una proposta scartata non si ripropone. Se una proposta in attesa ha già alcuni di quegli appunti, si aggiorna quella.
- **Nel dubbio niente:** una proposta fuori posto è peggio di una mancata.

La proposta ha `type: "project"`, sta nella casella con le altre e vale 30 giorni. In più ha `notes: [{"id", "text"}]` e `project: {"slug", "title"} | null`. Le proposte di progetto non entrano nel prompt dell'estrazione.

## 4. Accettare

- **Progetto nuovo:** `projects.service.create` con titolo e obiettivo (corretti dall'utente, se vuole) e gli appunti in fondo all'obiettivo, uno per riga.
- **Aggiunta:** gli appunti in fondo a `notes.md` del progetto.
- Gli appunti diventano `used`, con `project_slug`. Il risultato è `{"kind": "project", "slug"}`.
- I file di un progetto stanno in un repository git: è un'uscita di dati. L'etichetta è la più alta degli appunti e del testo. Sopra `internal` la risposta è 409 `flow_denied` con `can_override`, come per un progetto creato a mano, e si rimanda con `allow_exit: true`. Un segreto non esce mai.
- Se il runner non risponde l'errore è il suo e la proposta resta in attesa.
- **Scartare** lascia gli appunti aperti.

Nessun progetto passa da `draft` da solo.

## 5. API

| Route | Cosa |
| :--- | :--- |
| `GET /v1/notes?status=&query=&limit=&offset=` | `{"notes": [...], "total": n}`, dal più recente. `status` predefinito `open`; `all` per tutti. `query` cerca le parole nel testo |
| `POST /v1/notes` | `{"text"}` → 201 `{"note", "created": true}`; 200 con `created: false` se c'era già |
| `PATCH /v1/notes/{id}` | `text`, `status` (`open` o `archived`) → la nota. 409 `note_used` se è in un progetto |
| `DELETE /v1/notes/{id}` | 204 |
| `POST /v1/notes/project` | `{"note_ids", "title", "goal"?, "allow_exit"?}` → 201 `{"project": <riassunto>}`: un progetto dagli appunti scelti a mano. 409 `note_used` se uno è già in un progetto |
| `POST /v1/notes/suggest` | Cerca adesso: 202 `{"started": true}`, o `{"started": false, "reason": "running" \| "too_few"}` |
| `POST /v1/proposals/{id}/accept` | Accetta anche `allow_exit`. Per un progetto `title` e `details` (l'obiettivo) si possono correggere |

Errori nella forma di sempre, `{"detail": {"code", "message"}}`: 404 `note_not_found`, 422 `invalid`.

## 6. Interfaccia

- Pagina Progetti, scheda **«Appunti»**: campo per scriverne uno, elenco, ricerca, archiviare, eliminare con conferma, scegliere più appunti e «Crea un progetto», «Cerca progetti negli appunti».
- Pagina Proposte: `note` («Appunto», «Segnalo») e `project` («Progetto», «Crea il progetto» oppure «Aggiungi a <titolo>»), con gli appunti da cui nasce.
- `/note` tra i comandi della chat.

## 7. Verifica

- Test del server e dell'interfaccia per ogni regola qui sopra.
- Suite di valutazione `suggest`: elenchi inventati di appunti, con gruppi veri, appunti sparsi, aggiunte a un progetto esistente, due temi vicini ma diversi. Un gruppo sbagliato vale il doppio di uno mancato. Casi di sviluppo e casi tenuti da parte.
- Suite `extraction`: casi per il tipo `note`; gli altri non devono peggiorare.
- Dal vivo: tre appunti sullo stesso tema da tre strade diverse, una proposta, un progetto.
