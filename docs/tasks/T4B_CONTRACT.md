# T4b — Il piano che si esegue: contratto

**Data:** 1° dicembre 2026. Secondo passo dei progetti ([TASKS_DESIGN 5.7](TASKS_DESIGN.md#57-i-progetti)), sopra T4a ([T4A_CONTRACT.md](T4A_CONTRACT.md)) e T5b.
**Stato:** costruito e verificato dal vivo il 1° dicembre 2026 (merge `c5d379f` e `4d561db`, correzioni fino a `d1686dd`): esito nella [sezione 8](#8-esito-della-verifica-1122026).

T4a ha dato ai progetti cartella, file, fasi e tool. T4b fa partire il lavoro:
- **La conversazione del progetto:** i task che nascono lì appartengono al progetto.
- **Il piano eseguibile:** un elenco di lavori con le loro dipendenze, ciascuno con il suo esecutore (l'agente locale, o Claude Code, agy, Grok).
- **L'esecuzione:** dopo l'approvazione dell'utente i lavori partono da soli, quando le loro dipendenze sono finite.

Le scelte:
1. **Niente parte senza l'utente.** Solo `/approve` porta un progetto in esecuzione. `running` non si imposta più con `PATCH` (`422 use_approve`), e lo scheduler avvia lavori solo con la fase `running`.
2. **Il piano si cambia solo prima dell'approvazione.** Con la fase `approved` o successiva, il piano è chiuso (`409 plan_locked`).
3. **L'approvazione del piano vale come conferma delle uscite dei suoi lavori esterni,** come `allow_exit`, fino a `private`. Un lavoro con un segreto non parte mai: diventa `failed` con il motivo. La finestra di approvazione dice quanti lavori esterni riceveranno testo sopra `internal`.
4. **Un lavoro fallito ferma i suoi dipendenti,** non il progetto. L'utente lo riprova o lo salta dalla pagina del progetto.
5. **Fuori da T4b** (sono T4c):
   - la ricerca automatica, cioè un task `ask` per ogni domanda aperta;
   - le notifiche e le domande sullo stato del progetto da Telegram.

---

## 1. Dati (in `tasks.db`)

**Colonna `thread_id`** (TEXT NULL) in `projects`: la conversazione del progetto.

**Tabella `project_items`:**

| Colonna | Contenuto |
| :--- | :--- |
| `id` | `pi_<12 hex>` |
| `slug` | Il progetto |
| `position` | L'ordine nel piano |
| `key` | La chiave data dal piano, unica nel progetto |
| `title` | Al massimo 200 caratteri |
| `request` | Da 1 a 8.000 caratteri |
| `executor` | `local`, `claude`, `agy` o `grok` |
| `repo` | Obbligatorio per gli esecutori esterni |
| `mode` | `act` o `ask`, solo per `local`; il default è `act` |
| `depends_on` | Lista JSON di `key` |
| `tag` | JSON: l'etichetta della chiamata che ha scritto il piano |
| `status` | `planned`, `running`, `done`, `failed`, `canceled` o `skipped` |
| `reason` | Il motivo di un `failed` |
| `task_id` | L'ultimo task del lavoro |
| `created_at`, `updated_at` | |

**Colonna `project_item`** (TEXT NULL) in `tasks`.

**`TaskSummary`** ha in più `project_item`.

**`ProjectSummary`** ha in più `thread_id` e `items`, con il numero di lavori per stato: `{planned, running, done, failed, canceled, skipped}`.

## 2. Il piano

**Validazione** (`422 bad_plan`, con il motivo):
- da 1 a 30 lavori;
- chiavi uniche, con lo stesso formato degli slug;
- ogni dipendenza esiste;
- nessun ciclo;
- l'esecutore è noto;
- per un esecutore esterno, `repo` è fra quelli del runner;
- `mode` vale solo per `local`.

Il piano si **sostituisce** per intero: niente modifiche voce per voce.

**Tool `project_set_plan(slug, items)`**, nel registry `projects` (act, plan):
- `items` è una lista di oggetti `{key, title, request, executor, repo?, mode?, depends_on?}`.
- È un'azione e chiede l'approvazione in modalità normale.
- `ToolFlow(Label.PUBLIC)`, senza uscita: il piano resta nel database. Il suo `tag` è `flows.current_call_tag()`.
- Il ritorno indietro rimette il piano di prima (snapshot e inversa interna `project_restore_plan`).
- Con la fase `approved` o successiva risponde `{"error", "code": "plan_locked"}`.

**`project_read`** senza `path` include anche i lavori.

**API:** `PUT /v1/projects/{slug}/plan` `{"items": [...]}` per la Web UI, con le stesse regole. `GET /v1/projects/{slug}` include `items` (le righe complete) e `thread_id`.

## 3. La conversazione del progetto

- **`POST /v1/projects/{slug}/thread`** restituisce `{"thread_id"}`. Crea la conversazione alla prima chiamata, con il titolo `Progetto: <title>` e un messaggio dell'assistente che spiega cos'è. Le chiamate dopo restituiscono la stessa.
- **I task nati in quella conversazione** hanno `project = slug`, sia quelli di un turno act/plan delegato a un task sia quelli di `start_external_task`. Se un `project` è indicato esplicitamente, quello esplicito vince.
- **Le istruzioni del turno** in quella conversazione hanno una riga in più: "Questa è la conversazione del progetto <slug> (fase <fase>). Il contesto è nei file del progetto: usa project_read." Il contenuto dei file non si inietta.
- **I messaggi dell'esecuzione** (punto 4) si scrivono in questa conversazione. Se ancora non esiste, si crea.

## 4. L'esecuzione

**`approve`.** Dalla fase `plan` o precedenti:
- **con almeno un lavoro:** la fase diventa `running`, con un evento `phase` (`by: user`), e parte `advance(slug)`;
- **senza lavori:** resta `approved`, come in T4a.

**`/approve` da `approved`:**
- con dei lavori, porta a `running` (per esempio dopo `stop`);
- senza lavori, risponde `409 already_approved`;
- da `running` o oltre, risponde sempre `409 already_approved`.

Per cambiare il piano di un progetto approvato si riporta la fase a `plan` con `PATCH`, e il piano torna modificabile.

**Il cambio di fase a mano non scavalca l'esecuzione** (6/12/2026, `PATCH` e tool `project_set_phase`):
- con dei lavori `running` la fase non cambia: `409 items_running`. Prima si ferma il progetto (`stop`), che annulla i lavori;
- da `running`, `verify` e `done` non si danno a mano: `409 use_advance`. Arrivano da `advance` quando tutti i lavori sono finiti, oppure, dopo uno `stop` (fase `approved`), con `PATCH`;
- `set_plan` con dei lavori `running` risponde `409 items_running`.

**`advance(slug)`**
- **Quando non fa niente:** con una fase diversa da `running`.
- **Quando gira:** all'approvazione, alla fine di ogni task di un lavoro, alla ripresa di un lavoro, al salto di un lavoro e al riavvio (`recover`).
- **Come si chiude con un lock per progetto:**
  - Per ogni lavoro `planned` le cui dipendenze sono tutte `done` o `skipped`, crea il task e segna il lavoro `running`.
  - Poi chiama `manager.schedule()`. Le code e i posti restano quelli di oggi: il task può restare `submitted`.
  - Se tutti i lavori sono `done` o `skipped`, la fase diventa `verify` (`by: agent`) e la conversazione riceve "Tutti i lavori del piano sono finiti: controlla il risultato e porta il progetto a Fatto."

**I task che crea:**
- **Lavoro `local`:** `create_task(thread_id del progetto, request, mode, options, tag del lavoro, project=slug)`, e `project_item = id`. La richiesta ha in fondo: "Lavoro <key> del progetto <slug>. Il contesto è nei file del progetto (project_read)." Le opzioni sono quelle di default: provider e modello di default e la sicurezza `normal`.
- **Lavoro esterno:** passa dalla validazione di `executors.service.create`, con `allow_exit=True` (decisione 3), `project = slug` e `project_item = id`.
  - **Un errore** (CLI spenta, limite giornaliero, segreto, runner che non risponde) mette il lavoro in `failed` con il motivo e un messaggio nella conversazione, e ferma solo i suoi dipendenti.

**La fine di un task con `project_item`.** Un hook nel `TaskManager`, nello stesso punto in cui oggi il task chiude, per locali ed esterni:

| Il task | Il lavoro | Poi |
| :--- | :--- | :--- |
| `completed` | `done` | `advance` |
| `failed` | `failed`, con il motivo del task | Un messaggio nella conversazione: "Il lavoro <title> non è riuscito: <motivo>. Riprovalo o saltalo dalla pagina del progetto." |
| `canceled` | `canceled` | Nessun messaggio, se l'ha annullato l'utente |

Il ritorno indietro di un task non cambia lo stato del lavoro.

**Le azioni dell'utente** (API, Web UI):

| Route | Effetto |
| :--- | :--- |
| `POST /v1/projects/{slug}/items/{id}/retry` | Un lavoro `failed` o `canceled` torna `planned`, poi `advance` |
| `POST /v1/projects/{slug}/items/{id}/skip` | Un lavoro `planned`, `failed` o `canceled` diventa `skipped`, poi `advance` |
| `POST /v1/projects/{slug}/stop` | Annulla i task dei lavori `running`, che diventano `canceled`, e la fase torna `approved`. Per ripartire si chiama `/approve` da `approved`: con dei lavori, `/approve` accetta anche la fase `approved` e la riporta a `running` |

`retry` e `skip` richiedono la fase `running` o `verify`; se no rispondono `409 not_running`. Quando la fase è `verify`, un `retry` la riporta a `running`.

**`recover`** (al riavvio). I lavori `running` il cui task è finito si chiudono come nella tabella sopra. Poi `advance` su tutti i progetti `running`.

**Il controllo delle uscite del piano.** All'approvazione, i lavori esterni il cui `tag` è sopra `internal` (e non `secret`) sono contati in `approve_check`.

**`GET /v1/projects/{slug}/approve-check`** risponde `{"items": n, "external": n, "exits_above_internal": n, "secrets": n}`. La finestra di approvazione della Web UI lo mostra prima di confermare.

## 5. La Web UI

**Nella pagina del progetto:**
- **Il piano.**
  - Un elenco dei lavori, nell'ordine, con il titolo, l'esecutore (con il repository), le dipendenze (per chiave), lo stato con un badge e il motivo di un `failed`.
  - Il task di un lavoro si apre con il link alla sua riga nel pannello dei lavori del progetto.
  - Le azioni "Riprova" e "Salta" compaiono secondo lo stato. "Salta" chiede conferma.
- **La finestra "Approva il piano".**
  - Riassume i lavori (quanti, quanti esterni).
  - Se `exits_above_internal > 0` avverte: "N lavori esterni riceveranno testo di livello privato".
  - Se `secrets > 0` dice che quei lavori non partiranno.
  - Il pulsante di conferma è "Approva e avvia" se ci sono lavori, "Approva" se no.
- **Il pulsante "Ferma l'esecuzione"** compare con la fase `running` e chiede conferma.
- **Il pulsante "Conversazione del progetto".** Crea o apre la conversazione con `POST /thread` e va alla chat `/c/<thread_id>`.
- **Senza lavori**, al loro posto c'è il testo: "Nessun lavoro nel piano: chiedi all'agente, nella conversazione del progetto, di scriverlo con project_set_plan."

**Nella conversazione del progetto**, l'intestazione della chat mostra un'etichetta "Progetto: <title>", con il link a `/progetti/<slug>`.

**Le pagine** si leggono a 1280 e 390 px senza scorrimento orizzontale, con axe a 0 e i testi in italiano.

## 6. Test

**Backend:**
- **Il piano:** la validazione (dipendenze, cicli, esecutore, repo, limiti) e `plan_locked`.
- **Il tool:** l'approvazione e il ritorno indietro.
- **La conversazione del progetto:**
  - la crea una volta sola;
  - i task che nascono lì prendono il progetto;
  - la riga di istruzioni del turno c'è.
- **L'esecuzione:**
  - `approve` porta a `running` e avvia solo i lavori senza dipendenze;
  - un task completato avvia i dipendenti;
  - un task fallito ferma i dipendenti e scrive il messaggio;
  - `retry`, `skip` e `stop`;
  - tutti i lavori finiti portano a `verify`;
  - `recover` dopo un riavvio con un lavoro a metà;
  - un esecutore esterno con il limite giornaliero raggiunto fa fallire solo quel lavoro;
  - un segreto non parte mai;
  - `approve-check`;
  - `PATCH` a `running` dà `use_approve`;
  - il lock per progetto: due `advance` in parallelo non creano due task per lo stesso lavoro.

**Frontend:** l'elenco dei lavori con stati e azioni, la finestra di approvazione con i conteggi, "Ferma", la conversazione del progetto e l'etichetta in chat.

## 7. Verifica (orchestratore)

- **Gate** completo.
- **Dal vivo**, su un progetto con tre lavori:
  - **I lavori:**
    - A, locale, `ask`;
    - B, Claude Code, dipende da A;
    - C, locale, dipende da B.
  - **Il percorso:**
    - il piano scritto dall'agente nella conversazione del progetto;
    - l'approvazione dalla Web UI;
    - l'esecuzione in ordine, fino a `verify`.
  - **Un fallimento:** un lavoro fallito di proposito, con "Riprova".
  - **La Web UI** a 1280 e 390 px.

## 8. Esito della verifica (1/12/2026)

- **Gate:** backend 1829 test, runner 211, frontend 1096. Lint e build sono puliti.
- **Conversazione del progetto:** creata una volta sola (la seconda chiamata restituisce la stessa). Il task nato lì ha preso il progetto.
- **Piano scritto dall'agente** con `project_set_plan`: a1 locale `ask`, b1 Claude Code dopo a1, c1 locale `ask` dopo b1.
  - Il modello locale al primo tentativo ha dimenticato `title`. Lo schema lo ha rifiutato, e il secondo tentativo era corretto.
  - Dopo l'approvazione del tool il piano è stato salvato, con 3 lavori `planned`.
- **Approvazione:** `approve-check` ha contato 1 lavoro esterno con testo sopra `internal`. `/approve` ha portato il progetto a `running` e ha avviato solo a1.
- **Esecuzione:**
  - a1, b1 e c1 sono andati in ordine. c1 ha usato il risultato di b1.
  - Alla fine il progetto era in `verify`, con il messaggio nella conversazione.
- **Fallimento e ripresa:**
  - Un piano nuovo (x1 Grok, y1 locale dopo x1), con Grok spento nelle impostazioni: x1 `failed` con "Grok è spento nelle impostazioni.", e y1 non è partito.
  - Grok riacceso, poi "Riprova": x1 `done`, y1 `done`, `verify`.
- **Web UI a 1280 e 390 px:** il piano con stati e "Vai al task", "Conversazione del progetto", e l'etichetta "Progetto: <title>" in chat, che porta alla pagina del progetto. axe dà 0 e non c'è scorrimento orizzontale.
- **Corretto durante la verifica:**
  - i tipi delle risposte di piano, riprova e salta nella Web UI;
  - un test di T5b che dipendeva dai tempi (`test_a_task_still_running_has_nothing_to_publish`).
- **Resta aperto:**
  - ~~Se il progetto torna a `plan` con dei lavori `running`~~: risolto, la fase non cambia (`items_running`).
  - ~~Un lavoro locale che si ferma a un'approvazione resta `running`~~: resta `running`, ma il piano lo mostra "In attesa di conferma", con il pulsante per aprire la conversazione del progetto dove sta la scheda.
  - ~~`title` facoltativo~~: fatto, se manca è l'inizio della richiesta (primi 60 caratteri, tagliati a una parola).
  - La ricerca automatica e Telegram restano per T4c.

