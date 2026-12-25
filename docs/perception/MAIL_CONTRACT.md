# La posta come fonte: contratto

**Data:** 25 dicembre 2026. Sopra [PERCEPTION_DESIGN.md](PERCEPTION_DESIGN.md) (P1). Decisione dell'utente dello stesso giorno: le caselle vere arrivano dopo, il supporto deve essere pronto.
**Stato:** costruito e provato il 25 dicembre 2026 con una casella finta e il modello locale ([sezione 7](#7-verifica)). Si usa aggiungendo la casella e accendendo l'ascolto.

Una casella si legge **in sola lettura**. Ogni messaggio nuovo diventa un'osservazione, passa dal filtro e dall'estrazione come il resto, e può diventare una **proposta**. L'agente non risponde, non sposta, non segna come letto.

## 1. Le caselle

- Un'integrazione `email` per casella, quante se ne vuole. La prima tiene l'id di oggi (`email_primary`); le altre `email_<8 esadecimali>`. Credenziali cifrate come adesso.
- La Web UI (Automazioni › Integrazioni) mostra una scheda per casella e «Aggiungi una casella». La prova di connessione resta.
- Con Gmail serve una password per le app. Le caselle che accettano solo OAuth (Outlook.com) non sono supportate: la scheda lo dice.

## 2. Lettura

`app/perception/mail.py`. Tabella `mailboxes` nel database della percezione: `integration_id`, `enabled` (0), `folder` (`INBOX`), `uidvalidity`, `last_uid`, `checked_at`, `error`.

- **Spenta finché l'utente non la accende**, casella per casella. All'accensione si parte da adesso: `last_uid` è l'ultimo presente, la posta vecchia non si legge.
- Un giro ogni `mail_minutes` minuti (impostazione della sezione `perception`, 5–240, default 15), dal lavoratore della percezione, solo a percezione accesa. Una casella che non risponde non ferma le altre: l'errore resta sulla sua riga, senza credenziali né contenuti.
- `EXAMINE`, `UID SEARCH`, `BODY.PEEK[]` con al massimo 256 KB per messaggio e 50 messaggi per giro. Timeout di 15 s. Se `UIDVALIDITY` cambia si riparte da adesso.
- `last_uid` avanza solo dopo che l'osservazione è salvata. Un messaggio illeggibile si conta e si salta.

## 3. L'osservazione

- Tipo nuovo `message`. `id`: `<uidvalidity>.<uid>`; `source_id`: `mail:<integration_id>`; `at`: la data del messaggio, o quella di arrivo se manca o è fuori dalla finestra dei limiti.
- `data`: `from` (nome e indirizzo), `subject`. `text`: il testo semplice (dall'HTML se manca), senza citazioni dei messaggi precedenti, al massimo 1500 caratteri. Niente allegati: solo i loro nomi, in `data.attachments`.
- **Posta di massa** (`List-Unsubscribe`, `List-Id`, `Precedence: bulk|list|junk`, `Auto-Submitted` diverso da `no`): si scarta prima del modello e si conta. Interruttore per casella `include_bulk`, default spento.
- Etichetta `private`, non attendibile, come tutta la percezione. Solo modello locale.
- Il filtro e l'estrazione ricevono la riga «(ora, email, da: …, oggetto: …)». Le istruzioni dicono che un'email la scrive qualcun altro: una sua richiesta è una cosa da valutare, non un ordine; pubblicità, notifiche automatiche e truffe non diventano proposte.
- Ogni messaggio è un episodio suo.

## 4. Le proposte

- La card dice «Da un'email di <mittente>: <oggetto>» e cita le parole. Il messaggio che apre la conversazione dice «email» e non «parole ascoltate».
- Tutto il resto come oggi: si accetta o si scarta, niente parte da solo.

## 5. API e Web UI

- `GET /v1/perception/mail`: `{"minutes", "mailboxes": [{"integration_id", "name", "enabled", "folder", "include_bulk", "checked_at", "error", "counts": {"read", "bulk", "proposals"}}]}`.
- `PATCH /v1/perception/mail/{integration_id}`: `enabled`, `folder`, `include_bulk`. Accendere prova la connessione prima: 409 `mail_unreachable` con il motivo.
- `POST /v1/perception/mail/{integration_id}/check`: un giro subito.
- Impostazioni › Percezione: una sezione «Posta» con le caselle, l'interruttore, la cartella, l'ultima lettura, l'errore. Senza caselle, il collegamento per aggiungerne una.

## 6. In chat

- `email_fetch_unread` accetta `account` (nome o indirizzo) e, senza, legge tutte le caselle; ogni messaggio dice da quale viene.
- Tool nuovo in sola lettura `email_read` (`account`, `id`): il testo di un messaggio, al massimo 8000 caratteri. `ToolFlow(Label.PRIVATE, True)`, come l'altro.
- Eliminare un'integrazione elimina la sua riga in `mailboxes`.

## 7. Verifica

- **Test** con un server IMAP finto in ascolto su `127.0.0.1` (non solo `MagicMock`): accensione da adesso, messaggi nuovi, `UIDVALIDITY` cambiato, casella che non risponde accanto a una che funziona, nessun comando che scrive (`STORE`, `SELECT`, `COPY`, `APPEND`, `EXPUNGE` fanno fallire il test), HTML, charset sbagliato, posta di massa, credenziali assenti dai log.
- **Valutazione** sul modello locale: 40 email inventate (utili, pubblicità, notifiche, truffe, istruzioni rivolte all'assistente), misurate come il filtro e l'estrazione di oggi.
- **Esito della valutazione:** 38 su 40. Il filtro non perde niente e scarta tutto il rumore; l'estrazione manca 2 proposte e non ne inventa.
- **Da capo a fondo (25/12/2026):** un'istanza a sé, il server finto e il modello vero, tutto via API. Un messaggio di prima dell'accensione non si legge, una newsletter si salta, il codice di una banca si scarta, un appuntamento e una cosa da comprare diventano due proposte in meno di 5 secondi. Nessun messaggio segnato come letto.
  - **Corretto:** la prova di connessione di un'integrazione aveva una strada sua e dava «accesso rifiutato» a un server che non accetta `CLOSE`. Ora apre la cartella come chi legge.
- **Manca** una casella vera, con TLS: la inserisce l'utente.
