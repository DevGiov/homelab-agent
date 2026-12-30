# U5: Telegram degli utenti, richieste su Telegram, precedenza (contratto)

Fase 2b di [USERS_DESIGN.md](USERS_DESIGN.md), seconda parte (30/12/2026). Finita quando un utente parla con l'assistente dal suo Telegram con i limiti del suo ruolo, e l'amministratore decide le richieste dal suo.

**Rimandato: i dispositivi legati a un utente.** Un dispositivo oggi parla come l'amministratore, e la sua chiamata vocale usa un'altra strada (`channels.call`). Non ce n'è ancora uno vero: si fa con il primo, insieme alla domanda su chi parla in una stanza.

## 1. Due campi del ruolo

- `telegram` (predefinito no): chi ha il ruolo può collegare il suo Telegram.
- `alongside` (predefinito no): il suo turno può andare avanti mentre lavora l'amministratore, se il modello caricato ha almeno due posti (`parallel_slots`, letto quando il turno parte). Altrimenti vale la regola di prima: si ferma e lascia il posto. Una chiamata vocale lo ferma sempre. Lo ferma anche una chiamata a un modello locale diverso: i due si toglierebbero la memoria a vicenda. Un task dell'amministratore lo ferma se i posti sono meno di tre. Un solo turno di utenti alla volta, come prima.

`admin` non li ha; per `guest` sono no.

## 2. Collegare Telegram

- L'utente, dalla sua pagina, chiede un codice: 128 bit, vale 10 minuti e una volta sola; nel database c'è l'impronta. Un codice nuovo annulla quello di prima. La pagina lo dà come link `https://t.me/<bot>?start=<codice>` e come testo.
- Il bot risponde a uno sconosciuto **solo** se manda `/start <codice>` con un codice valido, in una chat privata. A tutto il resto non risponde, come prima. Un codice sbagliato non riceve risposta.
- Un Telegram è di un utente solo, e un utente ne ha uno solo: un codice nuovo dello stesso utente sposta il suo collegamento, il codice di un altro no (chi preme il link di un altro finirebbe a scrivere nelle sue conversazioni). L'id di un utente ammesso del bot (`allowed_users`: l'amministratore) non si collega a nessuno.
- Il collegamento finisce quando lo toglie l'utente o l'amministratore, l'utente è eliminato o scade, cambia password, o il suo ruolo non ha più `telegram`; non torna da solo se il permesso torna. Si rilegge a ogni messaggio, e durante un turno.

## 3. Un messaggio di un utente

- È un turno di `guest_runner`: stesso ruolo, stessi limiti, stessa quota, stesse richieste. **Non passa mai** da `ChannelHub.handle_inbound`, che è la strada dell'amministratore (comandi, task, progetti, appunti, approvazioni).
- Solo testo. Comandi: `/new` (anche `/nuova`, `/clear`), `/stop`, `/help`. I pulsanti mandati da un utente non valgono, e un messaggio inoltrato non è un comando.
- Se il ruolo conserva, la conversazione è tra quelle salvate e si ritrova nella sua pagina; `/new` ne comincia un'altra. Se no, sta in memoria.
- La risposta è un'uscita di dati: oltre il livello di Telegram arriva solo un avviso con il link alla pagina.
- Occupato, quota finita, messaggio troppo lungo: la frase di sempre.

## 4. Le richieste su Telegram

- Una richiesta nuova arriva nella chat dell'amministratore (`owner_chat`) con nome, ruolo, domanda, argomenti **interi**, avviso, e i pulsanti «Approva» e «Rifiuta». Se non ci sta in un messaggio, o l'etichetta è sopra il livello di Telegram, arriva solo «Nives chiede qualcosa: apri l'app», senza pulsanti.
- Un pulsante vale solo da un utente ammesso, nella chat a cui la richiesta è stata mandata. È la stessa decisione della pagina: una volta sola, chi arriva dopo legge che è già decisa.
- L'esito va anche all'utente, se ha Telegram collegato, con la frase fissa di U4 e lo stesso controllo del livello.
- Se Telegram non c'è, tutto resta come prima.

## 5. API

| Route | Cosa |
| :--- | :--- |
| `GET/POST/PUT /v1/roles` | in più `telegram: bool`, `alongside: bool` (nel corpo facoltativi, predefiniti `false`) |
| `GET /v1/guest` | in più `telegram: {allowed, linked, available}`; `available`: il bot è acceso |
| `POST /v1/guest/telegram` | 201 `{code, link, expires_at}`; `link` è `null` se il nome del bot non si legge; 403 `not_allowed`, 409 `no_telegram` |
| `DELETE /v1/guest/telegram` | 204 |
| `GET /v1/auth/users` | ogni utente ha `telegram: bool` (collegato) |
| `DELETE /v1/auth/users/{id}/telegram` | 204 |

## 6. Interfaccia

- **Editor del ruolo:** due caselle, «Può usare Telegram» e «Può lavorare insieme a te» con sotto «Se il modello ha due posti. Le tue risposte rallentano un po' mentre lavora».
- **Utenti:** «Telegram collegato» con «Scollega».
- **Pagina dell'utente:** se `allowed`, «Collega Telegram» apre un riquadro con il link, il codice da copiare e la scadenza; dopo il collegamento (si rilegge tornando sulla pagina) «Telegram collegato» e «Scollega».

## 7. Prove

Ogni «solo», «mai» e «non» ha un test. In più: due utenti con lo stesso codice insieme; un codice usato da un utente ammesso; un collegamento tolto a turno partito; `/task`, `/projects`, `/note` e un pulsante di approvazione da un utente; una richiesta decisa insieme da pagina e Telegram.

## 8. Com'è costruito

- `app/users/store.py`: tabelle `telegram_links` e `telegram_codes` in `users.db`. Togliere un collegamento chiude la conversazione in memoria come la fine di una sessione del browser.
- `app/users/auth.py`: `Caller.seat` è da dove parla un utente, la sessione del browser o `tg<id Telegram>`; da lì nasce l'id della conversazione.
- `app/channels/user_chat.py`: i messaggi di un utente, le richieste all'amministratore e i loro pulsanti (`ureq:ok:<id>`, `ureq:no:<id>`). `telegram.py` ci manda chi non è ammesso (`_from_user`).
- `app/agent/guest_gate.py`: `StreamSession.guest_alongside` è il modello con cui il turno può andare avanti accanto; `preempt` lo guarda.
- Test: `backend/tests/test_user_telegram.py`.

## 9. Com'è stato provato

Su una copia usa e getta, con il modello locale vero (due posti), una Bot API finta e un server MCP finto (30/12/2026): collegamento, risposta, richiesta con i pulsanti, tocco dell'utente senza effetto, approvazione eseguita una volta, esito a tutti e due, `/task` trattato come testo. Con `alongside` l'utente ha avuto la risposta in 1,8 s mentre l'amministratore riceveva una storia di 3.800 caratteri; senza, «L'assistente è occupato». Non provato: il Telegram vero di una seconda persona.

**Revisione indipendente** (30/12/2026): nessuna strada verso ciò che è dell'amministratore o di un altro utente; tredici difetti, tutti corretti con un test. I più importanti: la password nuova non scollegava Telegram, caratteri che non si vedono nella richiesta da approvare, risposta persa se intanto si salvavano le impostazioni.
