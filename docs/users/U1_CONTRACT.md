# Contratto della fase 1: login

Il perché è in [USERS_DESIGN.md](USERS_DESIGN.md), sezione 3. Qui cosa il backend promette alla Web UI.

## Come si entra

- Prima che esista un utente vale `X-API-Key` con la chiave di `/config.json`, come sempre.
- Dal primo utente in poi vale il cookie `agent_session` (`HttpOnly`: la pagina non lo legge, il browser lo manda da solo). `/config.json` risponde `{"login": true}` e non ha più `apiKey`.
- Una richiesta senza accesso valido riceve **401** con `detail.code`:
  - `unauthorized`: non c'è un login, la chiave manca o è sbagliata;
  - `login_required`: serve il login (mai entrato, sessione scaduta o chiusa).
- **403 `foreign_origin`**: la pagina non è di questa installazione.

## Route (`/v1/auth`)

| Route | Corpo | Risposta |
| :--- | :--- | :--- |
| `GET /open` | | 204 se non esiste un utente, 401 se esiste. La usa nginx |
| `GET /me` | | `{login, session_id, user: {id, name} \| null}`; `login: false` finché non esiste un utente |
| `POST /setup` | `{name, password}` | 201 `{user}` e il cookie; 409 `exists`. Vuole ancora la chiave |
| `POST /login` | `{name, password}` | 200 `{user}` e il cookie; 401 `wrong_credentials`; 429 `wait` o `busy` con `Retry-After`; 409 `no_user` se non esiste nessun utente |
| `POST /logout` | | 204 |
| `POST /password` | `{current, new, revoke_keys?}` | 204: chiude le altre sessioni e rinnova il cookie di questa; con `revoke_keys` toglie anche le chiavi; 401 `wrong_credentials`; 429 `wait` o `busy` |
| `GET /sessions` | | `{sessions: [{id, client, created_at, last_used_at, current}]}`; `client` è lo user agent |
| `DELETE /sessions` | | 204: tutte tranne questa |
| `DELETE /sessions/{id}` | | 204; 404 |
| `GET /keys` | | `{keys: [{id, name, created_at, last_used_at \| null}]}` |
| `POST /keys` | `{name}` | 201 `{key, value}`: `value` si vede solo qui; 409 `exists` |
| `DELETE /keys/{id}` | | 204; 404 |

Password: da 10 a 200 caratteri. Nome: fino a 60. Senza un utente `logout`, `password`, `sessions` e `keys` rispondono 409 `no_login`; con una chiave invece del cookie, 403 `browser_only`.

**Attenzione:** `POST /login` e `POST /password` rispondono 401 anche per una password sbagliata: quel 401 (`wrong_credentials`) non è una sessione finita e non deve portare alla pagina di login.

## Cosa resta fuori

Ruoli, altri utenti e proprietari dei dati (fase 2). Il dispositivo e il webhook di un'automazione hanno la loro chiave, che non cambia.
