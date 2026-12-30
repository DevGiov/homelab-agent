# U4: ruoli creati dalla Web UI (contratto)

Fase 2b di [USERS_DESIGN.md](USERS_DESIGN.md), prima parte (30/12/2026). Finita quando un ruolo nuovo si crea, si assegna e si usa senza toccare il codice, e ciò che non può fare da solo arriva all'amministratore. Seconda parte, dopo: Telegram e dispositivi legati a un utente, richieste su Telegram, precedenza tra utenti.

**Scelta.** Un utente con un ruolo resta sulle route `/v1/guest` ([U3](U3_GUEST_CONTRACT.md)): quelle dell'amministratore restano chiuse per tutti gli altri, e una route nuova anche. Le conversazioni che un ruolo conserva stanno in **un database per utente** (`users/<id>/chats.db`, accanto a `users.db`), come deciso per la fase 3: nessuna query dell'amministratore, nessun lavoro in background e nessuna ricerca le può trovare. `thread_metadata.owner_id` quindi non serve. Dentro il turno la conversazione sta ancora solo in memoria, come per l'ospite.

## 1. Il ruolo

Tabella `roles` in `users.db`. `Role`: `id` (scelto dal server), `label` (1-40 caratteri, unico), `tools` (`{nome esatto: "free" | "ask"}`), `turns_per_day` 1-500, `turn_seconds` 30-600, `max_input_chars` 200-8000, `max_answer_tokens` 256-8192, `keep_days` 0-365 (0: la conversazione non si salva).

- `admin` e `guest` sono nel codice, non si modificano e non si eliminano. Un ruolo che non si trova vale `guest`, mai `admin`.
- Il ruolo si rilegge a ogni turno **e a ogni tool**: togliere uno strumento vale subito, anche a turno partito.
- Un ruolo in uso non si elimina (409 `in_use`).

## 2. Gli strumenti che un ruolo può avere

Solo `web_search` e gli strumenti dei server MCP, per nome esatto. **Mai** quelli che leggono o cambiano i dati dell'amministratore (memoria, conversazioni, calendario, appunti, progetti, posta, automazioni, task, casa per livelli), il codice, i comandi, `http_get`, gli agenti esterni.

| Natura (la decide il codice, dalle classi della modalità auto) | Si può dare | Valori |
| :--- | :--- | :--- |
| Lettura | sì | solo `free`: di una lettura approvata dopo l'utente non vedrebbe il risultato |
| Modifica leggera, azione su una cosa, o un'azione che l'amministratore ha già messo a «Libero» per sé nelle impostazioni MCP (una luce che il suo server dichiara distruttiva); quest'ultima non vale per l'infrastruttura | sì | `free`, `ask` |
| Distruttiva, sconosciuta, infrastruttura leggera | sì | solo `ask` |
| Host, infrastruttura (anche fermare o cancellare), comandi, automazioni, agenti esterni, leggere un indirizzo qualunque | no, anche per nome dietro un altro server e qualunque cosa il server dichiari | |

- `free`: parte da solo. Averlo messo nel ruolo è l'approvazione dell'amministratore; restano i blocchi (Tier 1, tool bloccato) e il controllo delle uscite di dati, che per un utente rifiuta senza chiedere.
- `ask`: diventa una richiesta (sezione 3).
- Le due regole valgono al salvataggio **e** all'esecuzione: uno strumento che cambia natura dopo (il server lo dichiara distruttivo) segue la natura di adesso.
- `private: true` nell'elenco: lo strumento può essere `free` e ciò che restituisce è classificato sopra `public`. Chi ha il ruolo lo legge: la pagina lo dice.

## 3. Le richieste all'amministratore

Tabella `user_requests` in `users.db`. Quando il modello chiama uno strumento `ask`, il tool non parte: nasce una richiesta e il turno va avanti e finisce, dicendo che è stata inviata. Non si sospende niente, quindi l'amministratore può rispondere dopo ore e dopo un riavvio.

- Stati: `pending`, `running`, `done`, `failed`, `denied`, `expired` (24 ore). Una uguale (stesso utente, strumento e argomenti) già in attesa non si ripete; al massimo 5 in attesa per utente.
- Approvarla esegue **quegli** argomenti, una volta: il passaggio da `pending` a `running` è una sola istruzione. Una rimasta `running` dopo un riavvio diventa `failed` («interrotta: controlla se è stata fatta»).
- **L'amministratore vede tutto ciò che parte.** Argomenti che lo strumento non dichiara, oltre 4.000 caratteri o troppo annidati non diventano una richiesta; i caratteri invisibili si scrivono per esteso.
- La richiesta porta l'etichetta di ciò che gli argomenti possono contenere. Un segreto non si chiede; se il servizio di norma non riceve quei dati la scheda lo dice (`warning`), e approvare vale anche per questo.
- Se nel frattempo l'utente non ha più quello strumento, o il suo accesso è scaduto, approvare non esegue niente (`failed`).
- L'esito torna nella conversazione da cui è nata, se il ruolo le conserva, e nell'elenco delle richieste dell'utente. È una frase fissa: il risultato dello strumento non si mostra all'utente e non passa da un modello.
- Ciò che l'amministratore legge (`detail`) l'ha scritto un altro: è testo semplice, mai Markdown, e la pagina dice di chi è.
- L'audit dice che lo strumento è partito, senza le parole dell'utente: lo leggono anche i lavori che imparano dall'uso dell'amministratore. Il testo resta in `user_requests`.
- L'eliminazione dell'utente cancella le sue richieste.

## 4. API

Amministratore, solo dal browser (`in_browser`):

| Route | Corpo e risposta |
| :--- | :--- |
| `GET /v1/roles` | `{roles: [Role + {builtin, users}], tools: [{name, title, description, server, kind: "read"\|"write", access: ["free"] \| ["ask"] \| ["free","ask"], private, one_way}]}`. `one_way`: il servizio dà dati che non può ricevere (di solito perché non ha ancora un livello in Impostazioni > Server MCP), quindi dopo la prima lettura si ferma. `server` è `null` per `web_search`. Uno strumento di un ruolo che ora non c'è (server spento) resta nel ruolo e non compare in `tools` |
| `POST /v1/roles` | `{label, tools, turns_per_day, turn_seconds, max_input_chars, max_answer_tokens, keep_days}` → 201 `{role}`; 409 `exists`; 422 `bad_tool` con `{tool}` |
| `PUT /v1/roles/{id}` | lo stesso corpo → `{role}`; 403 `builtin`; 404 `not_found` |
| `DELETE /v1/roles/{id}` | 204; 403 `builtin`; 409 `in_use` |
| `POST /v1/auth/users` | come prima, più `role` (id, predefinito `guest`; mai `admin`: 422 `bad_role`) |
| `PUT /v1/auth/users/{id}/role` | `{role}` → `{user}` |
| `GET /v1/auth/users` | ogni utente ha anche `role_label` |
| `GET /v1/user-requests?all=false` | `{requests: [{id, user_name, role_label, tool, question, detail, warning, status, outcome, created_at, expires_at, decided_at}]}`, le nuove prima |
| `POST /v1/user-requests/{id}/approve`, `/deny` | `{request}`; 409 `closed` se non è più in attesa, 404 |

Utente:

| Route | Cosa |
| :--- | :--- |
| `GET /v1/guest` | in più `role_label`, `max_input_chars`, `keep_days`, `tools: [{title, access}]` |
| `POST /v1/guest/message` | `{text, keep, chat}`; `chat`: l'id di una propria conversazione salvata, o `null` per cominciarne una. Con `keep_days = 0` non si accetta (422). Di un altro o eliminata: 404 `not_found` |
| evento `{type: "chat", id}` | primo evento di un turno di un ruolo che conserva |
| evento `{type: "step", tool, title}` | `title` è il nome leggibile dello strumento |
| `GET /v1/guest/chats` | `{chats: [{id, title, updated_at}]}`, le recenti prima |
| `GET /v1/guest/chats/{id}` | `{id, title, messages: [{from: "user"\|"assistant", text, at}]}` |
| `DELETE /v1/guest/chats/{id}` | 204 |
| `GET /v1/guest/requests` | `{requests: [{id, question, status, outcome, created_at}]}`, solo le proprie |

`DELETE /v1/guest/chat` dimentica quella in memoria; le salvate restano.

## 5. Interfaccia

- **Impostazioni > Accesso.** «Utenti» al posto di «Ospiti»: chi c'è, con che ruolo, e la scelta del ruolo alla creazione e dopo. «Ruoli»: elenco, «Nuovo ruolo», «Copia», modifica, eliminazione con conferma. L'editor mostra gli strumenti per server, con «No / Chiede a te / Libero», e per quelli `private` la riga «Chi ha questo ruolo legge ciò che restituisce».
- **Richieste degli utenti** nella pagina delle approvazioni, con il loro numero nel conteggio che c'è già: chi chiede, la domanda, il dettaglio come testo semplice, «Approva» e «Rifiuta».
- **Pagina dell'utente:** come quella dell'ospite; la riga in alto dice cosa può fare quel ruolo e per quanto si tengono le conversazioni. Se si tengono: elenco delle conversazioni (un pannello sul telefono), apertura, eliminazione. «Le tue richieste» con lo stato, se ce ne sono.
- 390 px, tastiera, tema chiaro e scuro, testi in italiano.

Le conversazioni oltre il tempo del ruolo si tolgono all'avvio, ogni sei ore, a ogni modifica di un ruolo e quando l'utente torna.

## 6. Prove

Ogni «solo», «mai» e «non può» di questo documento ha un test che fallisce togliendo la regola. Restano verdi tutti quelli di U3. In più: un utente con `act` non riceve nel prompt niente dell'amministratore; due utenti con lo stesso id di conversazione; un ruolo cambiato a turno partito; due «Approva» insieme; un riavvio durante l'esecuzione; un `chats.db` mancante.

## 7. Revisione del server (30/12/2026)

Una revisione indipendente non ha trovato un modo di arrivare ai dati dell'amministratore, a uno strumento fuori dal ruolo o alle cose di un altro utente. Ha trovato nove difetti, provandone sette: argomenti nascosti dal taglio del dettaglio, una richiesta annidata che bloccava l'elenco, l'etichetta persa nella richiesta, strumenti dell'host concedibili se il server li dichiara in un certo modo, richieste nate dalla ricerca preventiva, richieste che sopravvivevano al ruolo, conversazioni tenute oltre il tempo, una risposta che poteva finire nella conversazione sbagliata, file rimasti dopo un'eliminazione. Corretti, ognuno con un test.

## 8. Provato (30/12/2026)

Su una copia, in Chromium (1280 e 390 px), con il modello di casa e un server MCP finto: ruolo creato dalla pagina, login dell'utente, lettura libera, richiesta inviata e approvata, strumento eseguito una volta con gli argomenti mostrati, esito conosciuto dal turno dopo, conversazione ritrovata dopo una ricarica, route dell'amministratore chiuse, niente dell'amministratore nelle risposte. La prova ha fatto cambiare tre testi: l'avviso al modello, che lo ripeteva all'utente; l'esito nella conversazione, che non si capiva; l'avviso per un servizio senza livello di riservatezza. Non provato: Safari, un server MCP vero.
