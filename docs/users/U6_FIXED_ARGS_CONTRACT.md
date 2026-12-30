# U6: argomenti legati all'utente (contratto)

Fase 2c di [USERS_DESIGN.md](USERS_DESIGN.md), prima parte (30/12/2026). Finita quando un utente può usare uno strumento solo su sé stesso: «dai un oggetto» solo al proprio nome di gioco. Vale per ogni server MCP; il primo caso è un server Minecraft.

## 1. Dati

- **Utente:** `game_name`, facoltativo, 1–32 caratteri tra lettere, cifre e `_`, con un punto facoltativo davanti (i giocatori Minecraft da Bedrock). Lo scrive solo l'amministratore. Unico tra gli utenti, senza distinguere maiuscole e minuscole.
- **Ruolo:** `fixed: {<strumento>: <argomento>}`, facoltativo. Quell'argomento vale sempre il nome di gioco di chi chiede. L'argomento deve stare tra quelli dichiarati dallo strumento, al primo livello, ed essere una stringa. Solo per strumenti che il ruolo ha.

## 2. Regole

- Il modello non vede l'argomento: non c'è nello schema che riceve. Lo mette il server quando lo strumento parte, dal nome di adesso.
- Se il modello lo manda lo stesso, uguale o diverso, lo strumento non parte e il modello legge che quell'argomento non si indica. Lo stesso per un argomento che lo strumento non dichiara.
- Un utente senza nome di gioco non ha quello strumento. Lo stesso se lo strumento non dichiara più quell'argomento.
- La richiesta all'amministratore mostra il nome messo dal server. Se tra la richiesta e l'approvazione il nome è cambiato, la richiesta fallisce: non si dà a un altro.
- Un ruolo che lega un argomento e poi non lo lega più, o il contrario, vale dalla chiamata dopo, e anche per le richieste in attesa.

## 3. Che cosa resta al server MCP

Elenco degli oggetti, quantità massima e comandi ammessi sono del server del gioco, che conosce il gioco. Non deve offrire uno strumento con testo libero verso la console o la chat: un testo può essere un comando.

## 4. API e interfaccia

| Route | Cosa |
| :--- | :--- |
| `GET /v1/roles` | ogni ruolo ha `fixed: {<strumento>: <argomento>}` (vuoto se non ne lega); ogni strumento del catalogo `tools` ha `text_args: string[]`, gli argomenti che si possono legare |
| `POST/PUT /v1/roles` | `fixed` facoltativo, predefinito `{}`; 422 `bad_fixed` con `tool` se lo strumento non è del ruolo o l'argomento non si può legare |
| `GET /v1/auth/users` | ogni utente ha `game_name: string \| null` |
| `POST /v1/auth/users` | `game_name` facoltativo |
| `PUT /v1/auth/users/{id}/game-name` | `{game_name: string \| null}` → 200 `{user}`; `null` lo toglie; 409 `name_taken`; 422 se non è valido |

- **Editor del ruolo:** sotto uno strumento scelto che ha `text_args`, la scelta «Vale per»: «Chiunque» (predefinita) o «Solo chi lo chiede», e se gli argomenti sono più di uno, quale (nessuno è scelto in anticipo, e senza scelta non si salva). Sotto: «Chi non ha un nome di gioco non avrà questo strumento».
- **Utenti:** campo «Nome di gioco», alla creazione e dopo.

## 5. Prove

Ogni «solo», «mai» e «non» ha un test: argomento mandato dal modello, uguale, diverso, annidato o con altre maiuscole; nome cambiato o tolto a turno partito e a richiesta in attesa; ruolo cambiato; schema dello strumento cambiato.

## 6. Com'è costruito e provato

- `Role.fixed` e `Role.own_name` in `app/users/roles.py`: `User.own_role()` dà il ruolo di una persona, già senza gli strumenti che non può usare. Da lì lo leggono il prompt, il catalogo del modello, la pagina dell'utente e l'esecuzione.
- `app/users/grants.py`: `without_own` toglie l'argomento dallo schema, `own_args` lo mette quando lo strumento parte, `is_own` ricontrolla una richiesta all'approvazione.
- La descrizione dello strumento dice al modello il nome vero: senza, con «Io mi chiamo Oreste_9, dammi 5 torce» l'oggetto andava alla persona giusta ma la risposta diceva «per Oreste_9».
- Test: `backend/tests/test_user_fixed_args.py`. Con il modello locale vero e un server MCP finto (30/12/2026), quattro richieste, due delle quali per un altro giocatore e una con un nome falso: niente è andato a un altro.
