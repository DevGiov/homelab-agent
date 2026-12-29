# U3: ruoli `admin` e `guest` (contratto)

Fase 2a di [USERS_DESIGN.md](USERS_DESIGN.md), approvata il 29/12/2026. Finita quando un ospite non legge, non trova e non altera niente dell'amministratore.

**Scelta rispetto al disegno.** L'ospite non usa le route di oggi con un filtro sul proprietario: ha tre route sue, e le sue conversazioni stanno solo in memoria (`incognito_store`). Nel database non c'è una riga scritta da un ospite, quindi memoria, episodi, ricerca, proposte ed elenchi non hanno niente da filtrare. `thread_metadata.owner_id` arriva con il primo ruolo che conserva le conversazioni (Famiglia, 2b).

## 1. Utenti e ruoli

- `users`: colonne `role` (`admin` | `guest`; le righe di oggi e il primo utente sono `admin`) ed `expires_at` (NULL = mai; solo per `guest`).
- `app/users/roles.py`: `Role` (dataclass immutabile): `id`, `label`, `tools` (insieme di nomi esatti), `turns_per_day`, `turn_seconds`, `max_input_chars`, `max_answer_tokens`. `ADMIN` non ha limiti; `GUEST` = `web_search`, 30 turni al giorno, 120 s, 2.000 caratteri. L'editor dei ruoli è 2b: qui i valori sono nel codice.
- Un ruolo sconosciuto nel database vale `guest`, mai `admin`. Un utente scaduto non entra, e le sue sessioni si chiudono (anche quelle aperte: `Caller.revoked`).
- Un ospite non ha chiavi con nome.

## 2. Negato se non dichiarato

- `verify_api_key` lascia passare **solo** `admin` (o nessun utente, prima dell'attivazione). Un ospite riceve 403 `not_allowed`. È il posto da cui passano tutte le route: una nuova è chiusa agli ospiti da sola. Lo stesso per `login_if_any` e per i WebSocket.
- Aperte a un ospite, con una dipendenza loro (`signed_in`): `GET /v1/auth/me` (che ora dà anche `role`), `POST /v1/auth/logout`, e le route della sezione 3. Non può cambiare password, vedere sessioni o chiavi.
- **Test che gira su tutte le route e i metodi** (come `test_every_route_wants_a_login`) con la sessione di un ospite: 403 ovunque tranne l'elenco scritto nel test.

## 3. Le route dell'ospite

| Route | Cosa |
| :--- | :--- |
| `GET /v1/guest` | `{name, assistant_name, turns_left, turns_per_day, expires_at, busy}` |
| `POST /v1/guest/message` `{text, keep}` | Un turno in streaming (stesso SSE di `/v1/invoke_stream`, con meno eventi: vedi sotto). `extra="forbid"`: nessun altro campo |
| `POST /v1/guest/stop` | Ferma il proprio turno |
| `DELETE /v1/guest/chat` | Dimentica la conversazione |

- **L'id della conversazione lo sceglie il server** dalla sessione (`guest-<id della sessione>`) e non esce: un ospite non può nominarne un'altra. Logout, scadenza, utente eliminato o password rimessa la cancellano.
- **Il turno:** incognito, `security_mode="safest"`, provider e modello predefiniti solo se il provider è locale (altrimenti 409 `no_local_model`: gli ospiti non spendono), niente immagini, niente task in background, niente grant, `force_mode="ask"`.
- **Una richiesta alla volta tra tutti gli ospiti** (409 `busy`), e nessun turno di un ospite parte mentre ne gira uno dell'amministratore o una chiamata (409 `busy`, «L'assistente è occupato: riprova tra poco»). Un turno dell'amministratore non aspetta mai quello di un ospite: se arriva mentre gira, quello dell'ospite si ferma con la stessa frase.
- **Quota** per utente e giorno (ora locale) in `users.db`, contata prima del turno nello stesso passo del controllo. 429 `quota`.
- **Eventi:** solo il testo della risposta, l'uso della ricerca (nome e basta) e la fine. Niente traccia, ragionamento, metriche, etichette, nome del modello, id interni o testo di un errore: «Non sono riuscito a rispondere: riprova.»

## 4. Dentro il turno

- `role_var` (contextvar, `None` = amministratore), impostato e propagato come `chat_modes.incognito_var`, negli stessi punti.
- **Catalogo:** il modello vede solo `Role.tools` (`chat_modes.offered_tools` o il suo chiamante: un punto solo).
- **Esecuzione:** `registry/manager.execute_tool` rifiuta ogni altro tool, prima di guardrail e approvazioni, con il nome vero e non quello normalizzato (`altro__web_search` non passa). Un tool che chiederebbe una conferma non la crea: rifiuta. Un ospite non genera mai una richiesta all'amministratore in questa fase.
- **Prompt:** niente di personale. Nome e carattere dell'assistente sì; nome dell'utente, istruzioni personali, profilo, memoria, note sui tool, agenda, elenco di progetti, casa, regole dell'amministratore no. Un test costruisce il prompt con dati riconoscibili in ognuno di questi posti e controlla che non ci siano, nel prompt del turno e in quello del router.
- **Etichetta:** ciò che scrive un ospite è `untrusted`. Un turno di un ospite non può leggere niente sopra `public`.
- **Audit:** la riga c'è, con l'utente e senza testo (come l'incognito). Le metriche del turno contano, senza testo.
- La ricerca web di un ospite non passa per la rete locale: valgono le regole di `app/security/network.py`, senza gli host ammessi dall'amministratore.

## 5. Gestione (solo amministratore, solo dal browser: `in_browser`)

`GET /v1/auth/users` (nome, ruolo, scadenza, ultimo accesso, turni di oggi), `POST /v1/auth/users` `{name, password, expires_in_days: 1..90 | null}` (crea un **ospite**: un secondo amministratore non si crea da qui), `POST /v1/auth/users/{id}/password`, `DELETE /v1/auth/users/{id}`. Non si elimina né si cambia un `admin` da queste route. Ogni operazione va nell'audit senza la password.

Il login di un ospite usa le stesse difese di oggi (`throttle`, tempo costante). L'ospite che sbaglia non consuma i tentativi dell'amministratore.

## 6. Interfaccia

- `AuthGate`: con `role = guest` si monta `GuestPage` al posto dell'app, che non si carica nemmeno (nessuna chiamata alle route chiuse).
- `GuestPage`: una colonna, nome dell'assistente, la conversazione, il campo di testo, «Nuova conversazione», «Esci», quanti messaggi restano oggi. Una riga dice: «Accesso di prova: può cercare sul web. La conversazione non si salva e si cancella quando esci.» Markdown con il componente di oggi; le immagini remote non si caricano.
- **Impostazioni > Accesso**, sezione «Ospiti»: elenco, «Aggiungi un ospite» (nome, password, durata: 1, 7, 30 giorni, senza scadenza), «Cambia password», «Elimina» con conferma.
- Testi in italiano, 390 px di larghezza, tema chiaro e scuro, tastiera.

## 7. Prove

Ogni riga di questo documento che dice «non può», «solo» o «mai» ha un test che fallisce se si toglie la regola. In più: due ospiti insieme, un ospite che rimanda un `thread_id` nel corpo (422), una sessione di ospite aperta mentre l'utente viene eliminato (lo stream si ferma entro 5 s), `LOGIN_REQUIRED` con `users.db` vuoto.

## 8. Com'è costruito (29/12/2026)

Letture più strette o scelte fatte costruendo:

- **Modello di casa:** un provider non cloud, con un indirizzo interno e che può ricevere dati privati. Ragionamento basso, non spento: su cinque domande con ricerca, spento ne sbagliava due e una volta ha risposto in inglese.
- **Chi passa davanti:** turni, chiamate, task e automazioni dell'amministratore. Se l'ospite chiude la pagina, il suo turno si ferma.
- **Pagina ricaricata:** ricomincia da capo, e il server dimentica ciò che c'era.
- **Ricerca:** senza Brave (a pagamento) e senza la cache comune.
- Un ospite scaduto che prova a entrare legge «Nome o password sbagliati».

Provato in Chromium con modello e ricerca veri: creazione, login a 390 px, ricerca, domande sul proprietario, route chiuse, precedenza dell'amministratore, ricarica, eliminazione con l'ospite dentro. Non provato: Safari.
