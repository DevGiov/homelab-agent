# T5b — Pubblicare il ramo di un lavoro esterno: contratto

**Data:** 1° dicembre 2026. Passo T5b di [T5_DESIGN.md](T5_DESIGN.md#6-ordine-di-costruzione), sopra T5a ([T5A_CONTRACT.md](T5A_CONTRACT.md)) e T4a.
**Stato:** costruito e verificato dal vivo il 1° dicembre 2026 (merge `51b5ab5`): esito nella [sezione 5](#5-esito-della-verifica-1122026).

Un lavoro esterno finisce con un commit sul ramo `agent/<job_id>`, nel repository del runner, senza push. T5b aggiunge il passo dopo: l'utente pubblica quel ramo sul remoto `origin` del repository, dalla Web UI e con una conferma. Poi può aprire la pull request sul sito del remoto.

Le scelte:
1. **Pubblica solo l'utente.** Lo fa dalla Web UI, con conferma. L'agente non ha un tool per pubblicare, né in chat né nei task.
2. **Si pubblica solo il ramo del job:** `refs/heads/agent/<job_id>`, con lo stesso nome sul remoto. Mai `--force`, mai altri rami. Il ramo principale non si tocca.
3. **Il ritorno indietro** di un task con il ramo pubblicato elimina anche il ramo remoto, e solo quello (`git push origin --delete agent/<job_id>`).
4. **La conferma dice dove va il codice:** l'indirizzo del remoto, e l'avviso che un repository pubblico lo rende visibile a tutti. La visibilità del repository il runner non la conosce, quindi decide l'utente.

---

## 1. Il runner

- **Store:** una colonna `published_at` (TEXT NULL) in `jobs`, con un ALTER per i database vecchi. `summary()` la include, e un evento `published` registra `{"remote", "compare_url"}`.
- **`POST /jobs/{id}/publish`** (con il token):

  | Condizione | Risposta |
  | :--- | :--- |
  | Job non finito | `409 job_running` |
  | Nessun commit nel risultato (`result.commit` nullo) | `409 nothing_to_publish` |
  | Ramo eliminato o assente | `404 branch_not_found` |
  | Nessun remoto `origin` | `409 no_remote` |
  | Il remoto rifiuta, compreso il non fast-forward | `409 publish_rejected`, con il motivo |
  | Errore di rete o timeout di 60 s | `502 publish_failed`, con il motivo |
  | Riuscito | `200 {"job_id", "branch", "remote", "compare_url", "published_at"}` |

- **Il push** è `git push origin refs/heads/agent/<id>:refs/heads/agent/<id>`, sotto `runner.lock(repo)`, con un timeout di 60 s. Mai `--force`.
- **Ripubblicare** un ramo già pubblicato rifà il push, che non cambia niente, e risponde `200` con il `published_at` di prima.
- **`remote`** è l'URL di `origin` senza credenziali. Da `https://user:token@host/...` si toglie `user:token@`.
- **`compare_url`** esiste solo se `origin` è su GitHub, nelle forme `git@github.com:<o>/<r>(.git)` e `https://github.com/<o>/<r>(.git)`. Vale `https://github.com/<o>/<r>/compare/<base_sha>...agent/<id>?expand=1`; altrimenti è `null`.
- **`DELETE /jobs/{id}/branch`:** se il job ha `published_at`, prima del ramo locale prova `git push origin --delete refs/heads/agent/<id>`, con un timeout di 60 s. La risposta guadagna `"remote_deleted": true|false|null` (`null` se il ramo non era pubblicato) e `"remote_error"`. Se il ramo remoto non si elimina, quello locale si elimina lo stesso e la risposta lo dice.
- **Test:** si usano un repository con un remoto `--bare` locale e un remoto finto su GitHub. Coprono:
  - le condizioni della tabella;
  - il push, che crea solo `agent/<id>` sul remoto;
  - un remoto con un `agent/<id>` divergente, che dà `publish_rejected` senza forzare;
  - l'URL con credenziali, che viene ripulito;
  - le forme di `compare_url`;
  - la cancellazione, che toglie anche il ramo remoto, e un errore remoto che lascia la cancellazione locale;
  - la ripubblicazione.

## 2. L'agente

- **Il client del runner** ha in più `publish(job_id)`.
- **`POST /v1/tasks/{task_id}/publish`** (con la chiave API):
  - Il task deve essere esterno (`409 not_external`), con un commit (`409 nothing_to_publish`), non annullato e col ramo non eliminato (`409 branch_deleted`).
  - Gli errori del runner passano con il loro codice. Un runner che non risponde dà `502 runner_unreachable`.
  - Se riesce, aggiunge l'evento di task `published` con `{remote, compare_url, at}` e restituisce il `TaskSummary`.
- **`TaskSummary.external`** guadagna `published: {"remote", "compare_url", "at"} | null`.
- **Nessun tool:** `publish` non è un tool, e non va nel catalogo, nei registry o nei flow.
- **Il ritorno indietro:** `external_delete_branch` resta l'inversa, e il runner elimina anche il ramo remoto. Il messaggio del ritorno indietro dice "anche il ramo pubblicato su <remote>" quando c'era.

## 3. La Web UI

- **Il pulsante.** Nella riga di un task esterno (`TaskRow`), con un commit, il ramo non eliminato e non ancora pubblicato, c'è il pulsante "Pubblica il ramo". Apre una conferma:
  - **Titolo:** "Pubblicare il ramo agent/<id>?".
  - **Testo:** "Il ramo va sul remoto <remote>, così com'è, senza toccare il ramo principale. Se il repository è pubblico, il codice sarà visibile a tutti." L'indirizzo del remoto si legge dal task, se c'è; altrimenti la conferma dice "sul remoto origin del repository <repo>".
  - **Pulsante di conferma:** "Pubblica".
- **Dopo la pubblicazione** la riga mostra "Pubblicato su <remote>" con la data, e un link "Apri il confronto" a `compare_url` (in una nuova scheda, `rel="noopener noreferrer"`) quando c'è. Il pulsante sparisce.
- **"Elimina il ramo"** su un ramo pubblicato chiede conferma con un testo che dice che si elimina anche il ramo remoto.
- **Gli errori** (`nothing_to_publish`, `branch_deleted`, `no_remote`, `publish_rejected`, `publish_failed`, `runner_unreachable`, `not_external`) hanno messaggi in italiano accanto alla riga.
- **Le pagine:** funziona nel pannello Attività e nella pagina del progetto, che usa lo stesso `TaskRow`. A 390 px non c'è scorrimento orizzontale, e axe dà 0.

## 4. Verifica (orchestratore)

- **Gate:** `make test`, `make lint`, `npm run build`.
- **Dal vivo:**
  - un job su `agent-projects`, pubblicato dalla Web UI, con il ramo che compare su GitHub e il link di confronto che si apre;
  - il ritorno indietro, che elimina il ramo locale e quello remoto;
  - un job senza modifiche, che dà `nothing_to_publish`;
  - la Web UI a 1280 e 390 px.

## 5. Esito della verifica (1/12/2026)

- **Gate:** backend 1742 test, runner 211, frontend 1066. Lint e build sono puliti.
- **Pubblicazione:** un job di Claude Code su `agent-projects` pubblicato dall'API della Web UI.
  - Sul remoto è comparso solo `refs/heads/agent/<id>`, con lo stesso commit del ramo locale.
  - `compare_url` punta al confronto su GitHub, a partire da `base_sha`.
- **Ritorno indietro:** ha eliminato il ramo locale e quello remoto. Il messaggio dice "anche il ramo pubblicato su <remote>".
- **Job senza modifiche:** `409 nothing_to_publish`.
- **Web UI a 1280 e 390 px:** "Pubblica il ramo" nella riga del task, anche nella pagina del progetto. La conferma ha il testo del contratto, e axe dà 0 sia sulla pagina sia sulla finestra.
- **Resta aperto:**
  - se il ramo locale non c'è più, il runner risponde 404 prima di toccare il remoto, e il ritorno indietro chiede di eliminare a mano il ramo pubblicato;
  - la conferma usa lo stile "pericolo" di `ConfirmDialog`, che non ha una variante neutra.

