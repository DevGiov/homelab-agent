# U6: argomenti legati all'utente (contratto)

Fase 2c di [USERS_DESIGN.md](USERS_DESIGN.md), prima parte (30/12/2026). Finita quando un utente può usare uno strumento solo su sé stesso: «dai un oggetto» solo al proprio nome di gioco. Vale per ogni server MCP; il primo caso è un server Minecraft.

## 1. Dati

- **Utente:** `game_name`, facoltativo, 1–32 caratteri tra lettere, cifre e `_`. Lo scrive solo l'amministratore. Unico tra gli utenti, senza distinguere maiuscole e minuscole.
- **Ruolo:** `fixed: {<strumento>: <argomento>}`, facoltativo. Quell'argomento vale sempre il nome di gioco di chi chiede. L'argomento deve stare tra quelli dichiarati dallo strumento, al primo livello, ed essere una stringa. Solo per strumenti che il ruolo ha.

## 2. Regole

- Il modello non vede l'argomento: non c'è nello schema che riceve. Lo mette il server quando lo strumento parte, dal nome di adesso.
- Se il modello lo manda lo stesso, uguale o diverso, lo strumento non parte e il modello legge che quell'argomento non si indica.
- Un utente senza nome di gioco non ha quello strumento. Lo stesso se lo strumento non dichiara più quell'argomento.
- La richiesta all'amministratore mostra il nome messo dal server. Se tra la richiesta e l'approvazione il nome è cambiato, la richiesta fallisce: non si dà a un altro.
- Un ruolo che lega un argomento e poi non lo lega più, o il contrario, vale dalla chiamata dopo, e anche per le richieste in attesa.

## 3. Che cosa resta al server MCP

Elenco degli oggetti, quantità massima e comandi ammessi sono del server del gioco, che conosce il gioco. Non deve offrire uno strumento con testo libero verso la console o la chat: un testo può essere un comando.

## 4. API e interfaccia

- `GET/POST/PUT /v1/roles`: in più `fixed`. `GET /v1/roles/tools` (il catalogo): per ogni strumento `text_args`, i nomi degli argomenti che si possono legare.
- `GET/POST /v1/auth/users`: in più `game_name`. `PUT /v1/auth/users/{id}/game-name` con `{game_name}` (vuoto: lo toglie); 409 `name_taken`.
- **Editor del ruolo:** sotto uno strumento scelto che ha `text_args`, «Solo su di sé» con l'argomento da legare.
- **Utenti:** campo «Nome di gioco».

## 5. Prove

Ogni «solo», «mai» e «non» ha un test: argomento mandato dal modello, uguale, diverso, annidato o con altre maiuscole; nome cambiato o tolto a turno partito e a richiesta in attesa; ruolo cambiato; schema dello strumento cambiato.
