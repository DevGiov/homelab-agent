# Correzioni del 6/12/2026: contratto dei lavori

**Stato:** costruito, unito e verificato dal vivo il 6/12/2026 (`635299a`); esito nella [sezione 4](#4-esito-6122026).
**Base:** `dev` a `9505e0a`, più le decisioni qui sotto. La diagnosi, con file e righe, è in [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md). Questo documento dice chi fa cosa, quali interfacce condividono i lavori e quando un lavoro è finito.

## 0. Decisioni dell'utente (6/12/2026)

1. **Modello locale predefinito:** Strata-Qwen4-35B-A3B-Compact. È un'impostazione dell'istanza e si cambia dalla scheda Provider. Il codice non lo scrive da nessuna parte.
2. **Un fatto di memoria rende privati i dati in uscita solo se esce davvero.** Il livello di un'uscita (gli argomenti di un tool verso una destinazione) non sale per un fatto richiamato nel contesto, se gli argomenti non ne rivelano il contenuto. Lo decide il modello, non un confronto di parole ([AGENTS.md](../../AGENTS.md), "Decisions by the model"). Se la verifica fallisce, si chiede l'approvazione come oggi.
3. **Approvazioni e task in attesa: un'ora.**
   - Un'approvazione di chat o di task scade dopo 3600 s. Prima erano 1800; per le run restano 24 h.
   - Alla scadenza, un task fermo su quell'approvazione esce dall'attesa: `failed`, con il motivo "approvazione scaduta", e una notifica.
4. **Niente euristiche a parole chiave** per capire una richiesta: la regola è in [AGENTS.md](../../AGENTS.md). La scorciatoia del catalogo dei tool ([ISS-59](06-USAGE-2026-12-06.md#iss-59)) si toglie.

## 1. Interfacce condivise

Valgono per tutti i lavori; nessuno le cambia da solo.

### 1.1 Stream SSE del turno

Riguarda `POST /v1/invoke_stream`, `GET /v1/threads/{id}/stream` e la ripresa dopo un'approvazione.

| Evento | Chi lo emette | Significato | Il frontend |
| :--- | :--- | :--- | :--- |
| `{"type":"mode","mode":"ask"}` | backend, subito dopo il router; anche nello snapshot `sync` (`mode`, `null` finché non è deciso) | La modalità instradata del turno | Aggiorna la modalità del messaggio in corso e la diagnostica live |
| `{"type":"content_reset"}` | backend, quando un testo già trasmesso viene scartato (nuovo tentativo, pseudo-chiamata di tool) | Il contenuto del messaggio in corso riparte da zero | Svuota `content` del messaggio in corso; il ragionamento resta |
| `{"type":"progress","text","index"}` (W18, ISS-64) | backend, quando il modello scrive del testo insieme alle chiamate ai tool (subito dopo il `content_reset`); anche nello snapshot `sync` (`progress_note`) | La nota di avanzamento del passo `index`: al massimo 300 caratteri, senza dati oltre a ciò che il modello ha scritto, e mai con un segreto. Gli eventi `step` di quel passo portano la stessa `note` | La mostra come riga sotto l'indicatore di attesa (al posto del testo generico) finché non arriva altro testo; resta nella traccia del messaggio |
| `: ping` (commento SSE) | backend, ogni 15 s di silenzio | Heartbeat | Lo ignora come evento, ma conta come attività dello stream |
| `step`, `status`, `approval_required` | già esistenti | | `step`: fase e tool nell'indicatore di attesa. `status`: pausa e ripresa decise da un altro dispositivo. `approval_required`: nessuna azione (la scheda arriva col `final`) |

- In `ask`, `act` e `plan` i delta `reasoning` e `content` arrivano **mentre il modello genera**. Non ci sono altri cambi di forma.
- **Header** delle tre `StreamingResponse`: `Cache-Control: no-cache` e `X-Accel-Buffering: no`.

### 1.2 Altre API

- **`GET /v1/threads`:** `last_message` è un'anteprima di al massimo 200 caratteri, con gli spazi compressi. Il resto è invariato.
- **`GET /v1/models`:** un modello cloud che ha risposto "non disponibile per l'account" (HTTP 403) ha `available: false` e `availability_note` con il motivo. La UI lo mostra già come non disponibile. Il segno resta finché la lista dei modelli del provider non cambia, o fino a un riavvio.
- **Approvazioni:** `APPROVAL_TTL_SECONDS = 3600`.

## 2. Lavori

Ogni lavoro ha un worktree e un ramo da `dev`, non fa push e non fa deploy. Gate: `make test`, `make lint`, `cd frontend && npm run build`, e `npx vitest run` per i file toccati. L'orchestratore unisce, ripete il gate, fa il deploy e verifica dal vivo.

### W1 — Streaming nel loop (backend) · ISS-47, ISS-49b/c, ISS-53 backend, ISS-59, ISS-52 backend, ISS-48 backend

**Si può toccare:** `backend/app/agent/` (loop, `llm_calls`, `tool_schemas`, nodi, `stream_session`, `respond`), `backend/app/api/agent_runner.py`, `api/routes/chat.py`, `routes/threads.py`, `routes/approvals.py`, `api/approval_resolution.py` e i test relativi.

1. **La selezione del tool non scrive la risposta.**
   - Togliere `final_answer` dallo schema di `ToolSelection`.
   - Con `tool_needed: false` la risposta viene da una chiamata in streaming (`stream_mode="all"`) con lo stesso contesto, compresi i risultati dei tool. Il ragionamento e il testo vanno sullo stream mentre arrivano.
   - Niente replay parola per parola.
   - Se il testo trasmesso si rivela una pseudo-chiamata di tool o va rifatto: `content_reset`, poi il nuovo tentativo.
   - Vale per `ask`, per `act` e per la sintesi finale dopo i tool.
2. **`remember_episode` e `distill` dopo il `final`**, in un thread a parte come il titolo.
3. **`StreamSession`.**
   - `mode` vale `None` finché il router non decide; poi `sess.mode` viene aggiornato e parte l'evento `mode`.
   - Lo stato finale e il broadcast avvengono in modo che un generatore non chiuda prima di aver consegnato il `final`. Uscita solo alla sentinella, oppure sotto lo stesso lock.
4. **`resolve_approval_endpoint`** non blocca l'event loop: route `def`, oppure il lavoro in `asyncio.to_thread`.
5. **Heartbeat e header** come al punto 1.1.
6. **`GET /v1/threads`** con l'anteprima breve.
7. **Togliere `is_tools_discovery_query`** e le sue scorciatoie (`agent_loop.py`, `nodes/ask.py`). Una domanda sul catalogo la risolve il modello, che ha il catalogo nel prompt.
8. **Errori.** Un turno interrotto da un errore del modello arriva nel `final` con `isError: true` (il frontend lo mostra già come errore), non come una risposta qualsiasi.

**Test:**
- delta `content` prima della fine della chiamata in `ask` con un modello finto;
- `content_reset`;
- evento `mode` e snapshot;
- `final` consegnato con un broadcast ritardato;
- `/v1/health` che risponde durante una risoluzione lenta;
- `: ping`;
- anteprima di 200 caratteri;
- una richiesta "fai due chiamate di tool … elenco" che va al loop.

### W2 — Stream, approvazioni, cronologia (frontend) · ISS-48, ISS-49a, ISS-52, ISS-53, ISS-60

**Si può toccare:** `frontend/src/hooks/useChat.ts`, `useTurnQueue.ts`, `useThreads.ts`, `api/sse.ts`, `api/chat.ts`, `utils/chatMessages*`, `App.tsx`, `ToolLog.tsx`, `ThreadList.tsx`, `components/ApprovalsPanel.tsx`, `components/chat/` (tranne `ChatOptionsBar.tsx`, che è di W3) e i test relativi.

1. **Riaggancio.**
   - Un errore di rete (non `ApiError`, non un abort dell'utente, non un evento `error`) o uno stream senza `final` non chiudono il turno.
   - Il messaggio in corso resta con l'avviso "Riconnessione…" e si chiama `loadThreadHistory(threadId)` (aggancio con lo snapshot `sync`), con un backoff fino a ~30 s.
   - Vale per invio, rigenerazione, aggancio e ripresa dopo un'approvazione.
2. **Visibilità.** Con `visibilitychange` a visibile, o `pageshow` con `persisted`: se lo stream è caduto, o non riceve byte da 45 s, abort e riaggancio. Lo stesso watchdog vale con la pagina visibile (heartbeat ogni 15 s).
3. **Eventi.** `mode`, `content_reset`, `step` (fase e tool nell'indicatore di attesa) e `status` come al punto 1.1.
4. **Approvazioni dal pannello.** `ApprovalsPanel` riceve `onResolved`. La risposta `{resumed, thread_id}` porta a `handleApprovalResolved`. La scheda nel messaggio viene segnata risolta con un aggiornamento di stato, non con una mutazione (`AssistantDetails`).
5. **Cronologia.**
   - La voce della conversazione nuova compare al primo invio.
   - `loadThreads()` a ogni `final` (invio, ripresa, coda), più una seconda lettura dopo ~6 s per il titolo generato.
   - L'intestazione usa `thread_title` del `final`.
6. **Diagnostica.** Azzerata all'inizio di ogni turno. Il pannello prende modalità e metriche dalla stessa fonte.
7. **Coda e stop.**
   - `onQueued` anche nell'invio normale: via le bolle ottimistiche, coda visibile, il turno accodato viene seguito.
   - `useTurnQueue.submit` si ferma al primo evento che non è `queued`.
   - Un `AbortController` per thread.
8. **Accessibilità.**
   - `aria-label` su Pausa, Riprendi, Interrompi, Allega e Invia (`aria-pressed` su Pausa).
   - Un ragionamento di soli spazi non lascia la bolla vuota.

**Test Vitest:**
- `read()` che rigetta con `TypeError('Load failed')` porta al riaggancio, senza messaggio di errore;
- stream senza `final`;
- visibilità;
- approvazione dal pannello che porta all'aggancio;
- voce nuova in lista senza reload;
- titolo aggiornato;
- diagnostica azzerata;
- `onQueued` nell'invio.

### W3 — Modelli, impostazioni, mobile (frontend) · ISS-54, ISS-56, ISS-57, ISS-58

**Si può toccare:** `frontend/src/components/ModelSelector.tsx`, `ModelChoiceSelect.tsx`, `chat/ChatOptionsBar.tsx`, `MarkdownRenderer.tsx`, `components/settings/`, `utils/providerKinds.ts`, `hooks/useModelCatalog.ts`, `hooks/useChatOptions.ts`, `components/chat/Chat.tsx` (solo selezione del modello e conferma all'invio), `main.tsx`, `index.html`, `theme/`, `AmbientBackground.tsx` e i test relativi.

1. **Modello di partenza.** `useModelCatalog` espone `startModel`: se il provider predefinito è locale e un suo modello è caricato, quel modello; altrimenti il predefinito. `Chat` usa `startModel` per una conversazione nuova.
2. **Conferma prima di scaricare un modello.**
   - Nel selettore: provider locale, modello scelto non caricato né in caricamento, un altro modello dello stesso provider caricato.
   - Anche all'invio, se il modello della conversazione non è quello caricato.
   - Testi: "Caricare un altro modello?" / "«{caricato}» è ora in memoria sulla GPU. Caricare «{scelto}» lo scarica: risposte o lavori in corso con quel modello potrebbero interrompersi, e il caricamento richiede da alcuni secondi a qualche minuto." / "Carica «{scelto}»" e "Annulla" (predefinito).
   - Usa `useConfirm`/`ConfirmDialog`.
3. **Selettore.**
   - Un errore di caricamento è visibile, e la selezione torna alla precedente.
   - Un solo `EventSource` per l'app, con l'URL da `apiUrl`, solo per llama.cpp e con `?provider=`. Si chiude dopo qualche errore, con il polling come ripiego mentre un modello è in caricamento.
   - Preferiti e caricamento indicizzati da (provider, modello).
   - Righe raggiungibili da tastiera: ruolo `option`, Invio, Esc che chiude.
4. **Menu a 390 px.**
   - Ancorato a destra, larghezza `min(28rem, 100vw - 1.5rem)`, altezza in `dvh`.
   - Sotto `sm`, nome su due righe e badge sotto.
   - Nessuno scorrimento orizzontale della pagina.
5. **Tabelle.** Scorrono di lato invece di stringersi: `min-w-full w-max` sulla tabella, celle `min-w-[7rem] max-w-[22rem] [overflow-wrap:break-word]`.
6. **Impostazioni.**
   - Il campo "Modello predefinito" diventa una lista con ricerca dal catalogo del provider, con la voce "Nessuno: usa il modello caricato" (valore vuoto). Il testo libero resta come ripiego, con un avviso se il nome non è in elenco.
   - Alla chiusura delle impostazioni la chat ricarica il catalogo.
7. **Primo paint.**
   - Il render non aspetta `/config.json`: solo le chiamate API lo aspettano, con un timeout di 3 s.
   - Tema applicato prima del paint (script inline in `index.html` che legge il tema salvato).
   - `<meta name="theme-color">`.
   - `AmbientBackground` spento con `prefers-reduced-motion`.

**Test:**
- `startModel`;
- la conferma (appare, "Annulla" non carica, un modello cloud o già caricato non chiede);
- classi del menu e delle tabelle;
- il campo modello nelle impostazioni;
- il render con `/config.json` appeso.

### W4 — Bedrock e provider cloud (backend) · ISS-55

**Si può toccare:** `backend/app/llm/` (`providers.py`, `reasoning.py`, `provider_config.py`, `model_availability.py`), `backend/app/registry/vision.py`, `api/routes/providers.py` e i test relativi.

1. **Regole per modello cloud** in `CloudOpenAIProvider._build_payload`.
   - Una tabella dichiarativa (id o famiglia del modello → regole): `fixed_temperature` (Amazon Ergo: 1), `no_sampling`.
   - Mai `temperature` e `top_p` insieme, mai `presence_penalty` verso un cloud.
   - I profili di campionamento locali (`reasoning.PROFILES`) valgono solo per i provider locali.
2. **Rete di sicurezza.** Su un 400 il cui JSON d'errore indica un parametro di campionamento (campo `param`, o `code` `invalid_value`/`unsupported_parameter`, letti dalla struttura, non da parole nel testo): un solo nuovo tentativo senza quel parametro, e la regola ricordata per il modello fino al riavvio.
3. **403 "not available for this account"** segna il modello come non disponibile nel catalogo (punto 1.2).
4. **Messaggi distinti** per "modello non abilitato sull'account", "parametro non accettato dal modello" e "sovraccarico, timeout, rete". Niente "scegli un modello più leggero" per i primi due.
5. **`inspect_image`** controlla `reasoning_controls` prima di usare il budget di ragionamento.

**Test** (`test_cloud_provider.py`):
- Ergo con `temperature: 1`;
- un nome Qwen su Bedrock senza `presence_penalty` né `top_p` insieme a `temperature`;
- un 400 di campionamento ritentato una volta sola, con un 400 diverso non ritentato;
- un 403 che segna il modello;
- `inspect_image` su un cloud con `max_tokens` 4096.

### W5 — Task, progetti, Telegram · ISS-51, ISS-61

**Si può toccare:** `backend/app/tasks/`, `backend/app/projects/`, `backend/app/channels/`, `backend/app/security/approvals.py` (solo il TTL e la scadenza), `frontend/src/components/tasks/`, `components/projects/`, `components/chat/TaskControls.tsx`, `TaskCard.tsx`, `TaskNoteForm.tsx`, `hooks/useTaskLive.ts`, `useTaskActions.ts`, `api/projects.ts`, `api/tasks.ts` e i test relativi.

1. **Scadenze** (decisione 3).
   - `APPROVAL_TTL_SECONDS = 3600`.
   - Alla scadenza di un'approvazione di task: il task passa da `input_required` a `failed` con il motivo "approvazione scaduta". Parte l'evento del task, e la notifica in Web UI e Telegram, come per un task finito.
2. **Riavvio.**
   - All'avvio, un task `input_required` con un'approvazione ancora valida resta in attesa.
   - Se l'utente la approva dopo il riavvio, il task riparte dal checkpoint, come la ripresa di un turno (`start_turn_resume`).
   - Se la ripresa dal checkpoint non è fattibile in modo pulito, il task viene segnato `failed` con "Riprova" e il motivo è scritto nel report.
   - I task `working` restano `failed`, con "Riprova".
3. **Progetti.**
   - T-1: niente cambio di fase con lavori `running`; prima "Ferma".
   - T-2: da In esecuzione, Verifica e Fatto solo tramite `advance` o dopo uno stop.
   - `set_plan` rifiuta con lavori `running`.
   - `title` del lavoro facoltativo: se manca, si ricava dalla richiesta (i primi ~60 caratteri).
4. **Controlli.**
   - T-3: "Pausa" solo per `working`, e 409 `not_working` altrimenti.
   - T-5: su Telegram, per un task con `executor`, solo "Annulla". Ogni codice d'errore ha il suo testo.
5. **Note.** T-4: una nota che non può uscire verso l'esecutore lo dice, nella UI e nel canale, con il motivo.
6. **Piano.** T-6: un lavoro di progetto fermo su un'approvazione appare "in attesa di conferma", con il collegamento alla conversazione del progetto.
7. **Schede.**
   - T-7: l'elenco dei passi segue lo stream senza contare due volte.
   - T-8: la conferma del ritorno indietro dal pannello Attività elenca le modifiche.

**Test** per ogni punto: pytest per il backend e Vitest per le schede e i controlli.

### W6 — Meno approvazioni (backend, sicurezza) · ISS-50

**Si può toccare:** `backend/app/security/` (`flows.py`, `policy.py`, `detectors` e i moduli della provenienza), `backend/app/registry/manager.py`, `backend/app/mcp/` (le annotazioni dei tool), `backend/app/agent/nodes/retrieve_memory.py` (solo per rendere disponibili i fatti richiamati al controllo), `docs/sensitivity/SENSITIVITY_DESIGN.md` e i test relativi.

1. **`readOnlyHint`.** Un tool MCP con l'annotazione `readOnlyHint: true` è di sola lettura quando il rischio nelle impostazioni è `auto`. Un rischio scelto dall'utente vince sempre.
2. **Provenienza.** Le parole che compaiono nella richiesta dell'utente del turno (o nei suoi messaggi della conversazione) non contano come testo esterno trasportato negli argomenti. Il controllo resta deterministico, perché è un controllo di sicurezza.
3. **Fatti di memoria** (decisione 2).
   - Quando un'uscita sarebbe fermata solo perché il tag del turno contiene parti `memoria:*`, si fa una verifica: il tag senza quelle parti passerebbe verso la destinazione.
   - La verifica è una chiamata al modello locale (destinazione `private`), con i fatti richiamati e il testo in uscita (`outgoing_preview`). La domanda: questo testo rivela informazioni da questi fatti?
   - Se la risposta è "no", l'uscita passa senza approvazione, e l'audit registra `flow: "memory_not_disclosed"`.
   - Con "sì", con un errore o con un modello non locale, si chiede l'approvazione come oggi.
   - Il profilo dell'utente e i riassunti seguono la stessa regola dei fatti.
4. **Log.** `Guardrail [DANGEROUS]` per una chiamata già approvata diventa "eseguito con l'approvazione <id>".
5. **Documentazione.** Aggiornare `SENSITIVITY_DESIGN.md` con la regola nuova.

**Test:**
- `readOnlyHint`;
- parole della richiesta ignorate e parole esterne vere ancora fermate;
- fatto non rivelato (modello finto "no"), che passa senza approvazione;
- fatto rivelato o errore del modello, che porta all'approvazione;
- destinazione che non riceverebbe nemmeno la richiesta, che porta all'approvazione senza chiamare il modello.

## 3. Ordine di unione e verifica

1. **Unione:** W4, W5 e W6 per primi (toccano poco in comune), poi W1 e W2 insieme (lo stream), infine W3.
2. **Verifica dal vivo** dopo il deploy:
   - `ask` con Strata-Qwen4-35B-A3B-Compact: primo `content` entro 3 s;
   - due approvazioni in Safest, approvate una dalla scheda e una dal pannello;
   - lo stream interrotto (rete spenta per qualche secondo nel browser), che si riaggancia;
   - conversazione nuova in lista e titolo;
   - modalità live;
   - selettore che parte dal caricato e conferma prima dello swap;
   - menu e tabelle a 390 px, axe 0;
   - Ergo in `ask`, un modello 403 segnato;
   - un task con approvazione lasciata scadere (TTL ridotto solo nel test);
   - una ricerca web in una conversazione con un fatto richiamato, che passa senza approvazione.
3. **Scout** dichiara `readOnlyHint` sui suoi tool di ricerca: è una modifica nel suo repository, fatta dall'orchestratore.

## 4. Esito (6/12/2026)

**Gate su `dev` (`635299a`):** pytest 1935, runner 211, Vitest 1219 (79 file). Lint e build sono puliti. Deploy sull'istanza live con backend e frontend.

### 4.1 Verificato dal vivo

- **W1, `ask` con Strata-Qwen4-35B-A3B-Compact.** Il testo arriva a pezzi mentre il modello genera (prima arrivava tutto alla fine). Evento `mode` a 0,1 s, header `Cache-Control: no-cache`. `act` dall'API diventa un task, come da design.
- **W2 a 390 px.**
  - Una conversazione nuova compare subito nella lista con il titolo generato.
  - Con un `pageshow` persistente a metà turno (il caso iOS) lo stream viene interrotto e riagganciato con `GET /threads/{id}/stream`; il testo continua senza errori.
  - Due approvazioni consecutive in Safest riprendono il turno senza ricaricare.
- **W3 a 390 px.**
  - Il menu dei modelli resta nello schermo (21-369 px) e i nomi lunghi si leggono interi.
  - La conferma "Caricare un altro modello?" compare con il testo del contratto, e "Annulla" lascia il modello caricato.
  - Le tabelle scorrono di lato (colonne di almeno 121 px).
  - axe: 0 violazioni.
- **W4.** Ergo risponde in `ask`. `gpt-6-luna` dà "Il modello scelto non è abilitato sull'account", con `isError`, e nel catalogo ha `available: false` con la nota.
- **W6.** Una `web_search` in una conversazione con 9 fatti richiamati passa senza approvazione: dal log, "Verifica dei ricordi verso search:web: non rivelati (3 ricordi)". Il log di una chiamata approvata ora dice "eseguito con l'approvazione apr_…".
- **Modello predefinito.** Impostato su Strata-Qwen4-35B-A3B-Compact dalla scheda Provider.

### 4.2 Non verificato dal vivo

- **W5** (scadenza dei task, fasi dei progetti, Telegram) è coperto solo dai test. La prova al telefono resta all'utente.
- **Il comportamento reale di Safari su iOS.** WebKit di Playwright non parte su questa macchina; la prova resta all'utente.

### 4.3 Resta aperto

- **In `ask` la scelta del tool resta muta per circa 10 s su Strata.** Strata non trasmette nulla con `response_format` json_schema né json_object. Con i `tools` nativi trasmette il ragionamento da 0,3 s. Proposta: selezione con il tool calling nativo.
- **Decisione 2.** Un testo di una pagina web potrebbe tentare di ingannare la verifica dei ricordi; la mitigazione sono i delimitatori e "se non sei sicuro, sì". In alternativa si può spegnere il rilassamento nei turni non attendibili, al prezzo di più approvazioni.
- **ISS-50 punto 4.** Le due schede per la stessa chiamata (tool e uscita di dati) restano separate.
- **Note.** Una nota trattenuta per il livello dei dati non offre ancora "conferma l'uscita".
- **Riaggancio.** Una rigenerazione interrotta e riagganciata perde la versione nel carosello. Un invio il cui POST non è mai arrivato non si distingue da un turno già finito.
- **Euristiche a parole chiave.** Restano quella di "chi sei" in `nodes/chat.py` e le parole delle automazioni in `nodes/plan.py`: è debito, secondo [AGENTS.md](../../AGENTS.md).
- **Preferiti dei modelli.** Quelli salvati nel formato vecchio (solo il nome) vanno rimessi.
