# 04 — Roadmap

Sostituisce [ROADMAP.md](../../ROADMAP.md) (fasi 0–9, storico). Le fasi sono sequenziali: ognuna parte quando la precedente ha la CI verde ed è verificata su CT 125.

```
A. Consolidamento ──► B. Refactor ──► C. Frontend ──► D. Funzionalità ──► E. Memoria ──► F. Agente affidabile ──► G. Rilascio e misure
       ✅                 🟡             ✅             ✅ (D5 solo se serve)   ✅            ✅                    🟡 (G1 ✅)

H. Interfaccia ──► P. Provider ──► R. Impostazioni ──► C. Canali ──► T. Task e progetti ──► W. Uso reale e modalità auto
       ✅              🟡 (P3–P5 aperti)   ✅                  🟡 (C4, C5 aperti)   🟡 (T4c, T6 aperti)      ✅ in corso (sempre aperta)
```

Stato al 2026-12-24: le fasi A, C (Frontend), D (senza D5), E, F e H sono chiuse. B e G restano parziali: G2 (matrice dei modelli) va rifatta sui modelli in uso, G3 ha ancora 17 funzioni sopra le 100 righe. R è finita il 24/12/2026. P, Canali e T sono costruite fino a dove dicono le loro tabelle. Il lavoro nato dall'uso reale (W7–W25, modalità auto) è nella [fase W](#fase-w--uso-reale-e-modalità-auto). Ultimo deploy: `dev` @ `541f717` il 2026-12-24.

Stato al 2026-11-02 (storico): fuori dalla roadmap sono stati fatti anche la correzione di [ISS-28](02-ISSUES.md#iss-28), la selezione del modello caricato nelle chat, la scelta del modello nelle automazioni (default, caricato al momento, preciso) e la programmazione del consolidamento dalla UI (orario e modello). Le attività su host e CT 100 stanno nel backlog infrastrutturale delle docs dell'homelab (`docs/infrastructure-backlog.md`).

## Fase A — Consolidamento

Obiettivo: base affidabile su cui costruire. Dettagli in [03-FIX_PLAN.md](03-FIX_PLAN.md).

| # | Attività | Issue | Stato |
| :--- | :--- | :--- | :---: |
| A1 | Hotfix: retention automazioni, `logger`, lista thread su DB vuoto | ISS-01, 02, 03 | ✅ 2026-10-26 |
| A2 | Ambiente dev ricreato (venv 3.12, `requirements-dev.txt`), test eseguibili nel container | ISS-07, 15, 16, 17 | ✅ 2026-10-26 |
| A3 | Test in `tests/`, marker `live`, timeout, isolamento DB | ISS-04, 05, 19–22 | ✅ 2026-10-26 |
| A4 | Ruff e oxlint puliti, CI backend + frontend versionata e bloccante | ISS-06, 08, 12 | ✅ 2026-10-26 |
| A5 | Merge `dev` → `main`, tag `v0.9.0`, docs allineate | ISS-13, 14 | ✅ 2026-10-26 |

**Uscita**: `pytest` verde in meno di 60 s, CI verde, nessun errore nei log di CT 125 per 24 ore.

## Fase B — Refactor architetturale

Obiettivo: codice navigabile e senza legacy, in modo da poter aggiungere feature senza far crescere i monoliti. Breaking change ammessi (AGENTS.md).

| # | Attività | Issue |
| :--- | :--- | :--- |
| B1 | ~~Backend in pacchetto `app/`: `api/` (router per dominio), `agent/`, `registry/`, `automations/`, `calendar/`, `memory/`, `core/`~~ ✅ 2026-10-27 (in più: `security/`, `llm/`, `mcp/`; `sdk/` resta fuori perché pubblico) | ISS-09 |
| B2 | ~~Dividere `graph.py` in un modulo per nodo, più `execution_log` (Saga/WAL) separato~~ ✅ 2026-10-27 (in più: `state.py`, `llm_calls.py`, `memory/transcript.py`) | ISS-09 |
| B3 | ~~Dividere `automations/db.py` per aggregato (definitions, runs, approvals, artifacts)~~ ✅ 2026-10-27 (in più: `breaker_states`, `integrations`; rimossi la migrazione `_ensure_v2_columns` e gli alias `*_automation`) | ISS-09 |
| B4 | ~~Rimuovere il client MCP legacy: solo SDK ufficiale, con retry e reset di sessione~~ ✅ 2026-10-27 (Streamable HTTP; rimossi anche il fallback OpenAPI del catalogo e `METAMCP_URL_HTTP`) | ISS-10 |
| B8 | ~~Router via provider astratto invece di `requests` diretto~~ ✅ 2026-10-27 (`json_mode` nei provider; rimossi `classify_mode` e il doppione di `is_purely_visual_request`) | ISS-23 |
| B9 | ~~Decisione e fix sul fallback non isolato della sandbox codice~~ ✅ 2026-10-26 (fallback previa approvazione) | ISS-18 |
| B5 | ~~`config.py` solo Pydantic Settings, eliminate le costanti di retrocompatibilità~~ ✅ 2026-10-27 (anche SearXNG e lingue di ricerca nelle settings) | ISS-10 |
| B6 | ~~Startup unico (lifespan FastAPI): init di tutti gli schemi DB, scheduler, registry~~ ✅ 2026-10-27 (`app/startup.py`; nessuna inizializzazione all'import) | ISS-03 |
| B7 | ~~Database in una directory dati unica (`DATA_DIR`), niente `.db` nella radice del codice~~ ✅ 2026-10-27 | ISS-09 |
| B10 | ~~Pulizia: rimuovere `backfill_from_state_history` e `repair_missing_web_prefetch` da `thread_store`, `verify_api_key` unica con confronto a tempo costante, duplicato `_parse_natural_duration`, alias `SAFE_TOOLS`~~ ✅ 2026-10-27 (in più: lista thread dallo store dei messaggi, i thread incogniti non compaiono più) | ISS-25 |
| B11 | ~~`automations/runner.py`: un gestore per tipo di step (`automations/steps/`) e helper di template in `templating.py`~~ ✅ 2026-10-27 (in più: `run_secrets.py`; corretto l'avvio di un'automazione dalla chat) | ISS-09 |
| B12 | ~~`agent/agent_loop.py`: `run_agent_loop` (536 righe) diviso in fasi di una classe `AgentLoop`; verifica live~~ ✅ 2026-10-27 (prompt in `agent_prompts.py`) | ISS-09 |
| B13 | ~~`automations/router.py` in un router per dominio (`automations/routes/`); `guardrails.py` diviso in `security/policy.py` e `security/approvals.py`~~ ✅ 2026-10-27 (in più: `routes/common.py` con runner e sincronizzazione scheduler; rimossi `check_shell_command` e `HIGH_RISK_TOOLS`) | ISS-09 |
| — | ~~Agent loop sui modelli locali: prompt riusabili dalla cache, storico dei tool limitato, nessun retry dopo un timeout, output strutturato vincolato da grammatica~~ ✅ 2026-10-27 lato backend; resta il preset LLM di CT 100 | ISS-26 |

Valutazione dei file sopra 600 righe (2026-10-27): `calendar/db.py`, `registry/calendar_tool.py`, `registry/automations_tool.py` e `llm/providers.py` restano come sono (coesi; negli strumenti metà file sono schemi JSON statici).

**Uscita**: nessuna funzione sopra ~100 righe e un modulo per responsabilità, invece del solo limite di ~600 righe per file; Dockerfile e compose aggiornati; test verdi dopo ogni spostamento.

## Fase C — Frontend

| # | Attività | Issue |
| :--- | :--- | :--- |
| C1 | ~~Code-splitting con `React.lazy` per le viste Automations, Calendar, Knowledge e Settings; highlight.js caricato on demand~~ ✅ 2026-10-27 (chunk iniziale 947 → 291 kB; in più: card delle proposte lazy, chunk vendor `react`, header di cache in nginx) | ISS-11 |
| C2 | ~~`api.ts` diviso per dominio (`api/chat.ts`, `api/automations.ts`, …)~~ ✅ 2026-10-27 (in più: client `fetch` con `ApiError` al posto di axios, parser SSE unico in `api/sse.ts`, rimosse 8 funzioni inutilizzate) | ISS-11 |
| C3 | ~~`Chat.tsx`, `AutomationsView.tsx`, `CalendarView.tsx` divisi in sotto-componenti con hook dedicati~~ ✅ 2026-10-27 (in più: `useChat` 830 → 436 righe; restano 6 componenti tra 504 e 938 righe fuori dall'elenco) | ISS-11 |
| C4 | ~~Test frontend minimi (Vitest) per `useChat` (parsing SSE) e per i client API~~ ✅ 2026-10-27 (58 test, ~1 s; in CI e in `make test`) | — |
| C5 | ~~Divisione dei 6 componenti rimasti sopra le 500 righe~~ ✅ 2026-10-28 (8 bug corretti, vedi [ISS-11](02-ISSUES.md#iss-11); test a 81) | ISS-11 |

**Uscita**: chunk iniziale sotto i 400 kB, nessun componente sopra le ~500 righe. ✅ Raggiunta il 2026-10-28 (chunk iniziale 293 kB, file più grande 492 righe).

## Fase D — Nuove funzionalità (backlog prioritizzato)

| # | Funzionalità | Valore | Dipende da |
| :--- | :--- | :--- | :--- |
| D1 | ~~**Server MCP dinamici**: registrazione e hot-reload di nuovi server MCP dalla UI, oltre a ProxmoxMcp (per esempio creative-suite), con permessi per tool~~ ✅ 2026-10-28 (registro nell'agente con MetaMCP come server predefinito; tool attivabili e rischio `auto`/`view`/`confirm`/`blocked`; registry rinominato `mcp`) | Estende l'agente senza deploy | B4 |
| D2 | ~~**Osservabilità**: metriche per run (latenza, token, errori tool), dashboard in Diagnostics, health dei provider nel tempo~~ ✅ 2026-10-28 (turni di chat e run in `metrics.db` con token, cache e velocità di llama.cpp; salute di llama.cpp, Letta, SearXNG e server MCP ogni minuto; vista Metriche dedicata invece di Diagnostics) | Debug e tuning dei modelli | B6 |
| D3 | ~~**Memory explorer**: viewer di fatti, entità e relazioni (sqlite-vec / Letta), con modifica e cancellazione~~ ✅ 2026-10-28 (entità estratte con i fatti nella stessa chiamata; relazioni per co-occorrenza; sqlite-vec unica fonte dei fatti, Letta solo per le conversazioni; vista Memoria con ricerca, modifica, rinomina e unione di entità) | Controllo della memoria a lungo termine | B1 |
| D4 | ~~**Eval harness**: i test `live` diventano una suite di valutazione ripetibile (routing, tool selection, rollback) con report per modello~~ ✅ 2026-10-28 (`app/evals`: suite routing, tools, planning, rollback, memory senza effetti collaterali; report JSON per modello e confronto Markdown; `make eval`; test live dei modelli rimossi) | Confronto tra modelli su CT 149 | A3 |
| D5 | **Auth multi-utente / RBAC**: solo se l'accesso esce dalla LAN | Sicurezza | B1 |

## Fase E — Memoria

Dalla [ricerca sulla memoria degli agenti](../memory/MEMORY_RESEARCH.md): una politica di memoria per modalità, poi episodi, procedure e consolidamento. Ogni passo si misura con le suite di valutazione.

| # | Passo | Misura | Dipende da |
| :--- | :--- | :--- | :--- |
| E1 | ~~**Memoria tutta interna**: rimozione di Letta, cronologia solo da `thread_store`, riassunto incrementale nel database~~ ✅ 2026-10-29 | test | D3 |
| E2 | ~~**Suite `recall`**: aggiornamenti, domande temporali, astensione, richiamo tra thread e su thread lunghi, su un database temporaneo~~ ✅ 2026-10-29 (12 casi; Qwen3.6-35B 75%, i fallimenti sono di recupero: domande temporali e aggregazione) | baseline | D4 |
| E3 | ~~**Memoria per modalità**: composizione dopo il routing, budget per modalità in `ModePolicy`, profilo utente precaricato e modificabile, memoria stabile all'inizio del prompt~~ ✅ 2026-10-29 (`recall` 75%: l'aggregazione ora passa, la preferenza tra thread è al limite della soglia di somiglianza; memoria di chat 1–2 ms contro 16 ms di ask) | `recall`, latenza di chat | E1, E2 |
| E4 | ~~**Episodi di esecuzione** per act e plan, ricavati dalle tracce; ricerca ibrida FTS5 + vettori; tool `search_conversations` per ask, act e plan~~ ✅ 2026-10-29 (`recall` 100%, `tools` 100% con il caso `search_conversations`) | `tools`, `planning`, `rollback`, `recall` | E3 |
| E5 | ~~**Memoria procedurale**: note sui tool e piani modello, proposti dall'agente e approvati nella UI~~ ✅ 2026-10-29 (proposte dal tool `propose_procedure` e dalle esecuzioni istruttive; scheda Procedure; episodi visibili e cancellabili nella scheda Episodi) | `planning`, `tools` | E4 |
| E6 | ~~**Consolidamento notturno**: estrazione dei fatti in blocco al posto di quella a ogni turno, deduplicazione, validità temporale dei fatti~~ ✅ 2026-10-29 (`recall` 100% su 13 casi, `memory` 100%; turno senza chiamata di estrazione) | `memory`, `recall` | E2 |
| E7 | ~~**Budget di ragionamento per modello**: i valori per modalità dipendono dal modello (alcuni non ragionano, altri ne hanno bisogno per i tool). Ricerca: [REASONING_RESEARCH.md](../reasoning/REASONING_RESEARCH.md)~~ ✅ 2026-10-29 (profili per modello e livelli per fase; Qwen3.6: `tools` 100%, `planning` 100%; matrice sugli altri modelli da fare) | tutte le suite | D4 |
| E8 | ~~**Pensiero tra i passi dell'agent loop**: piano testuale passato al piano strutturato, suite `multistep`, loop a messaggi con il pensiero dei passi precedenti dietro un interruttore per profilo. Ricerca: [INTERLEAVED_THINKING.md](../reasoning/INTERLEAVED_THINKING.md)~~ ✅ 2026-10-30 (Qwen3.6 `multistep` 70% contro 63% senza, −38% di token generati, più chiamate che eseguono comandi; `tools` e `planning` 100%) | `multistep`, `tools`, `planning` | E7 |

## Fase F — Agente affidabile

Obiettivo: un compito con tool e approvazioni arriva in fondo, in chat, nei piani e nelle automazioni.

Verificata il 2026-11-02 con prove reali su CT 125 (Qwen3.8-27B-Atomic-Vision-64K): chat con approvazione e con rifiuto, piano di tre passi, automazione con step agentico.

| # | Passo | Issue | Stato |
| :--- | :--- | :--- | :--- |
| F1 | **Stato del loop salvato**: alla richiesta di approvazione il loop salva il suo stato e riprende da lì, approvata o rifiutata; in chat la ripresa è in streaming | [ISS-30](02-ISSUES.md#iss-30) | ✅ 2026-11-02 |
| F2 | **Piani sospesi**: un'approvazione sospende il piano senza rollback, che riparte dal passo in attesa | [ISS-31](02-ISSUES.md#iss-31) | ✅ 2026-11-02 |
| F3 | **Step agentici con i tool**: agent loop vero con allowlist, registry e budget dell'automazione; approvazioni dentro lo step | [ISS-29](02-ISSUES.md#iss-29) | ✅ 2026-11-02 |
| F4 | **Run che riprendono**: l'approvazione esegue il tool in attesa e la run continua; richieste legate alla run, con la sua scadenza | [ISS-32](02-ISSUES.md#iss-32) | ✅ 2026-11-02 |

## Fase G — Rilascio e misure

| # | Passo | Note |
| :--- | :--- | :--- |
| G1 | ~~**Rilascio `dev` → `main`** con un nuovo tag, verificando la CI~~ ✅ 2026-11-11 (`v0.10.0`, 98 commit dopo `v0.9.0`, fast-forward; CI verde; in più: `make test` non dipende più dalla cache in `/tmp`) | Dopo F |
| G2 | **Matrice dei modelli**: tutte le suite su Qwen3.8 e Gemma 4, `multistep` a 20 casi su Qwen3.6, le suite vecchie di LFM2.5-Fast | **Da rifare sui modelli in uso**, non da eseguire così com'è: il modello di uso reale dal dicembre 2026 è Strata-Qwen4-35B-A3B ([06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md), ISS-47 e ISS-54) e i modelli elencati qui non sono più quelli usati. Con Purpur spento (circa 4 ore a modello). Verifica anche ISS-28 sui report |
| G3 | **Criterio di uscita della fase B**: funzioni sopra le 100 righe ([ISS-09](02-ISSUES.md#iss-09)). ~~`normalize_proposal`~~ ✅ 2026-11-14: da 327 righe a un ingresso di 19 che chiama passi con nome in `automations/proposal_normalization.py` (il più lungo 22 righe), comportamento invariato (287 casi fissati prima della divisione, 20 mutazioni colte su 20, stesso risultato su 60.000 payload casuali) | Restano 17 funzioni, da dividere quando si toccano quei file. I comportamenti dubbi fissati dai test sono in [ISS-33](02-ISSUES.md#iss-33) |
| G4 | ~~**`confirm()` nativi** rimasti: migrazione a `ConfirmDialog`~~ ✅ 2026-11-14, con H2d: erano 10, e un test fallisce se ne torna uno | |

**Rimandati**: revisione di ProxmoxMcp ([ISS-27](02-ISSUES.md#iss-27), tool composti) e tool calling nativo (opzione D di [INTERLEAVED_THINKING.md](../reasoning/INTERLEAVED_THINKING.md)), da decidere insieme dopo G2.

**Fatta, in osservazione**: sensibilità dei dati, cioè etichette sulle sorgenti e un controllo unico su ciò che esce dal backend ([SENSITIVITY_DESIGN.md](../sensitivity/SENSITIVITY_DESIGN.md)). Decisioni prese il 2026-11-13; fasi S0 (host ammessi) e S1 (etichette e controllo delle uscite) il 2026-11-13, S2 (interfaccia) e S3 (suite `flows`, vista delle uscite di dati) il 2026-11-14. Nell'uso reale quasi ogni uscita verso ricerca web e `scout` chiede conferma, per la memoria richiamata nel turno; le opzioni 1 e 2 della sezione 9.4 (episodi senza etichetta `internal`, fatti etichettati a mano) sono applicate dal 2026-11-14 ma non tolgono quelle conferme. Il 2026-11-14 anche l'opzione 3: gli argomenti di un'uscita che la destinazione non può ricevere li riscrive una chiamata che vede solo la richiesta e i dati che la destinazione può ricevere; e i fatti del consolidamento prendono l'etichetta di ciò che il modello ha letto per scriverli, con il blocco letto a livelli crescenti ([9.5](../sensitivity/SENSITIVITY_DESIGN.md#95-uscite-riscritte-e-fatti-per-provenienza)). Una revisione indipendente dello stesso giorno ha corretto cinque punti (fatti che potevano uscire meno riservati di ciò che il modello aveva letto, riscrittura limitata ai tool di sola lettura); resta aperto il canale nascosto nella scelta del tool. Dal 2026-11-14 i fatti scritti da contenuto esterno portano il segno "non attendibile": al modello arrivano come dati, e la vista Memoria li indica. Sempre dal 2026-11-14 (decisione 6): un permesso già dato per un'azione che modifica qualcosa non vale se i suoi argomenti portano testo letto da contenuto esterno e non scritto dall'utente ([9.6](../sensitivity/SENSITIVITY_DESIGN.md#96-comandi-che-portano-testo-non-attendibile)). Da misurare nell'uso reale con la colonna "Riscritte" della vista delle uscite. S4 arriva con il primo provider cloud.

L'uso reale del 20/11/2026 ha misurato un pezzo di questa osservazione e due guasti vicini: la ricerca web degradata, il modello Vision che si chiude per VRAM, e le conferme su ogni tool di Minecraft perché i due server non sono classificati. Diagnosi e piani, non ancora applicati: [05-USAGE-2026-11-20.md](05-USAGE-2026-11-20.md) ([ISS-38](02-ISSUES.md#iss-38), [ISS-39](02-ISSUES.md#iss-39), [ISS-40](02-ISSUES.md#iss-40)).

## Fase H — Interfaccia

Dall'analisi della Web UI del 2026-11-14 (schermate headless a 390–1920 px, axe-core): con le barre laterali fisse e la diagnostica sempre aperta la colonna della chat era il 31% della finestra a 1024 px e il 45% a 1280 px, sei controlli sotto la casella di testo andavano su 2–4 righe, il testo da 9–11 px compariva 367 volte.

| # | Passo | Note |
| :--- | :--- | :--- |
| H1 | ~~**Spazio**: diagnostica chiusa sotto i 1600 px (la scelta resta), opzioni dell'invio in un pannello con le sole scelte diverse dal default come chip, container query su intestazione e controlli, testo minimo 12 px~~ ✅ 2026-11-14 (colonna della chat 64% a 1024 px e 71% a 1280 px, zona di scrittura da 151–255 a 113 px; fascia della sensibilità su una riga e nascondibile) | |
| H2 | ~~**Coerenza e accessibilità**: tutto in italiano, focus visibile ovunque, conversazioni come pulsanti raggiungibili da tastiera, zoom non bloccato (campi a 16 px su mobile), `prefers-reduced-motion`, landmark (`main`, `nav`, `aside`), monospazio solo per codice e dati, font serviti dal bundle~~ ✅ 2026-11-14 (axe-core: 0 violazioni su chat, automazioni, memoria, metriche, calendario e impostazioni, anche con i dati reali; nessun host esterno contattato; 219 test) | Due cose cambiano l'aspetto: Inter e JetBrains Mono ora si vedono davvero (prima i font scaricati non venivano applicati), e il testo sopra il colore d'accento è scuro nei sette temi scuri (il bianco era a 2,1:1). Gli stati delle esecuzioni passano da `utils/runLabels.ts` |
| H2b | ~~**Resti di H2**: pulsanti con colore di stato a 4,5:1 anche al passaggio (`theme/statusFill.ts`), segnaposto e icone non più sbiaditi, cassetti chiusi su mobile fuori dall'ordine del Tab (`inert`), trappola e ritorno del focus in ogni finestra modale (`hooks/useModalFocus.ts`), avviso di errore che va a capo, striscia della diagnostica chiusa con il suo pulsante intero~~ ✅ 2026-11-14 (297 test; da tastiera a 390 px: 19 controlli falliti su 27 prima, 0 dopo; axe-core 0 violazioni con i dati reali) | I pulsanti di stato sono più scuri e al passaggio scuriscono; Esc ora chiude le finestre |
| H2c | ~~**Resti di H2b**: distintivi di stato e testo d'accento su fondo tinto a 4,5:1 in ogni tema (`--accent-text`), testo del messaggio dell'utente nel colore del suo fumetto, tabella delle esecuzioni con nomi accessibili, controlli che comparivano solo al passaggio del mouse visibili con il Tab e sugli schermi a tocco (`can-hover:`), URL lunghi che vanno a capo nel fumetto, container query al posto del breakpoint `xs:` mai definito, conferma con il focus su "Annulla", errori annunciati (`role="alert"`)~~ ✅ 2026-11-14 (469 test; axe-core su 8 temi × 2 larghezze con dati di prova: da 84 nodi di contrasto e 152 di altre regole a 0) | Il testo d'accento cambia leggermente in sette temi; su telefono elimina, aggiungi e copia sono sempre visibili |
| H2d | ~~**Resti di H2c**: ogni eliminazione (e la rigenerazione del token dei webhook) chiede conferma nella finestra dell'app e non in quella del browser, giorni ed eventi della vista mese raggiungibili da tastiera con un nome ("14 novembre, 2 eventi"), pulsante "Invia" della modifica del messaggio con i colori del fumetto invertiti (4,5:1 in ogni tema), blocchi di codice che seguono il tema (chiari nel tema chiaro, variabili `--code-*` da `theme/codeColors.ts`), intestazione delle automazioni che va a capo sotto i 400 px~~ ✅ 2026-11-14 (679 test; con i dati reali axe-core 0 violazioni; da tastiera la conferma sopra la finestra dell'evento tiene il focus e Esc chiude una finestra alla volta) | La conferma sta nel `body` sopra ogni finestra (`z-[70]`). Il "+" al passaggio sui giorni non è più una tappa del Tab |
| H2e | ~~**Resti di H2d**: `alert()` nativo quando si elimina un artefatto protetto, giorni ed eventi della vista settimana non raggiungibili da tastiera, anello del focus poco visibile sopra il fumetto dell'utente (modifica del messaggio), data ISO nel titolo del dettaglio del giorno su mobile, classe inesistente `py-0.2` sul distintivo delle schede, interruttore "Inattiva" tagliato nelle schede delle automazioni a 320 px~~ ✅ 2026-11-27: l'avviso dell'artefatto protetto passa dal feedback dell'app (e un test vieta `alert()` come già `confirm()`); giorni ed eventi della vista settimana sono pulsanti con nome ("14 novembre, 2 eventi", `dayLabel`); l'anello del focus nel fumetto prende il colore del testo del fumetto (`.in-user-bubble`); il dettaglio del giorno mobile ha la data estesa (`longDate`); `py-0.2` diventa `py-px` ovunque (5 punti); l'intestazione della scheda automazione va a capo e l'interruttore non si restringe. 780 test (+2 della vista settimana) | Dalla verifica di H2d |
| H3 | ~~**URL per vista e conversazione**~~ ✅ 2026-11-14: `/`, `/c/<id>`, `/automazioni`, `/calendario` (con `?evento=<uid>`), `/memoria`, `/metriche`; link diretti, ricarica che resta sul posto, avanti e indietro del browser, titolo della scheda (`utils/route.ts`, `hooks/useRoute.ts`, senza librerie). Viste e conversazioni sono link: si aprono in un'altra scheda (518 test; con i dati reali axe-core 0 violazioni). ~~**Migrazione a Tailwind 4**~~ ✅ 2026-11-26: plugin Vite e tema in CSS (`index.css`, `palette.css`), nessun file di configurazione JS; le utility che in Tailwind 4 cambiano significato sono state rinominate (`stack-y-*` al posto di `space-y-*`, `text-accent-text`, ...) e un test fallisce se tornano i nomi vecchi. Confronto con la build di Tailwind 3: 532.330 elementi in 1.700 stati (8 temi, 4 larghezze), 0 differenze negli stili calcolati; con i dati reali axe-core 0 violazioni. Serve Chrome 111+, Safari 16.4+ o Firefox 128+ | Aprire `/` dà una conversazione nuova (prima riapriva l'ultima); eliminare la conversazione aperta porta a `/`. Davanti al container un reverse proxy deve inoltrare ogni percorso e non mettere in cache `index.html` |

## Fase P — Provider di modelli

Provider cloud (prima AWS Bedrock, poi OpenRouter), costo di ogni chiamata, tetti di spesa dalla Web UI, scelta del provider per chiamata secondo etichetta, tetto e ruolo. Design e decisioni: [PROVIDERS_DESIGN.md](../providers/PROVIDERS_DESIGN.md). È anche la fase S4 della sensibilità dei dati.

| # | Passo | Note |
| :--- | :--- | :--- |
| P0 | ~~**Ruoli**: argomento `role` obbligatorio su ogni chiamata a un modello, colonna nelle metriche, riepilogo per ruolo~~ ✅ 2026-11-15 (13 ruoli; un test controlla ogni chiamata) | Aggiunto `summarize`, tolto `filter_memory` ([6.1](../providers/PROVIDERS_DESIGN.md#61-p0-e-p1-come-sono-state-costruite)) |
| P1 | ~~**Costo e tetti**: backend (prezzi e tetti in `mcp.db`, costo salvato a ogni chiamata, spesa del mese, API)~~ ✅ 2026-11-15; ~~costo e ruoli nelle Metriche, avviso di ripiego nel turno~~ ✅ 2026-11-26 ([5.7](../providers/PROVIDERS_DESIGN.md#57-interfaccia)) | La scheda "Provider" è passata a PU |
| P2 | ~~**Provider cloud**: `CloudOpenAIProvider`, variabili di Bedrock, `choose_provider` con ripiego sul modello locale per etichetta e per tetto~~ ✅ 2026-11-26 (rivisto e installato; spento finché mancano le credenziali) | Le prove vere chiedono le credenziali del maintainer |
| PU | ~~**Provider dalla Web UI** (decisioni 6–10, [5.8](../providers/PROVIDERS_DESIGN.md#58-provider-gestiti-dalla-web-ui-pu)): PU1 provider per richiesta, senza provider attivo globale; PU2 configurazione in `mcp.db` unita campo per campo al `.env`, livello legato all'indirizzo, credenziali cifrate, API; PU3 scheda "Provider" e selettore dei modelli raggruppato per provider~~ ✅ 2026-11-26 (installato su CT 125; regole provate sul database vero; axe 0 violazioni su selettore e scheda) | Provato dal vivo il 27/11: due turni in contemporanea, `llamacpp` (5,9 s) e Bedrock Qwen3 235B (11,3 s), ciascuno con il suo provider salvato. Nel turno su Bedrock `select_tool` è andato al modello locale perché un fatto della memoria rende il turno `private` e Bedrock è `public`: l'avviso di ripiego è arrivato e si è salvato col messaggio. Sette dei tredici modelli configurati rispondono; i profili `global.*` no (permesso IAM). Bedrock scrive il ragionamento dentro il testo (`<reasoning>`): separato anche in streaming dal 27/11. Ricerca dei modelli di Bedrock e OpenAI cloud dalla scheda ✅ 2026-11-26; credenziali legate all'indirizzo ([5.8.9](../providers/PROVIDERS_DESIGN.md#589-credenziali-legate-allindirizzo)), provider anche per automazioni, consolidamento e valutazioni ([5.8.10](../providers/PROVIDERS_DESIGN.md#5810-lavori-in-background-e-valutazioni)) ✅ 2026-11-26 ([5.8.8](../providers/PROVIDERS_DESIGN.md#588-ricerca-dei-modelli-dei-provider-cloud)), provata dal vivo con le credenziali |
| P3 | **Misura**: suite di valutazione su uno o due modelli cloud, quante volte scatta il ripiego | Costa crediti |
| P4 | **OpenRouter** | Chiede la chiave |
| P5 | **Preferenza per ruolo** (il cloud pianifica, il locale legge) | Solo se P3 lo giustifica |


## Fase R — Impostazioni dalla Web UI

Le impostazioni si cambiano dalla Web UI mentre il servizio gira, con il `.env` come valore di base (decisione del maintainer del 27/11/2026). Design: [RUNTIME_SETTINGS_DESIGN.md](../settings/RUNTIME_SETTINGS_DESIGN.md).

| # | Passo | Note |
| :--- | :--- | :--- |
| R1 | ~~**Canali**: modulo generico, Telegram dalla UI (token, utenti ammessi, livello, prova del bot), riavvio a caldo del canale, scheda "Canali"~~ ✅ 2026-11-27 (installato su CT 125; scheda provata nel browser a 1280 e 320 px, axe 0 violazioni; utente ammesso e indirizzo della Web UI impostati dalla UI con la conferma) | La prova con il bot vero aspetta il token, che il maintainer inserisce dalla scheda |
| R2 | ~~**Ricerca web, limiti dell'agente, watchdog, metriche, scheduler**: sezioni `search`, `agent`, `system`, scheda "Agente"~~ ✅ 2026-12-24 ([sezione 11](../settings/RUNTIME_SETTINGS_DESIGN.md#11-r2-come-è-stato-costruito-24122026); provata in locale nel browser a 320 e 1280 px, non ancora installata). Firecracker resta nel `.env` | |
| R3 | ~~**MetaMCP**: indirizzo e chiave del server predefinito dalla scheda "Server MCP", con prova, riconnessione e azzeramento di ciò che era stato scelto per il server di prima~~ ✅ 2026-12-24 ([sezione 12](../settings/RUNTIME_SETTINGS_DESIGN.md#12-r3-il-server-mcp-predefinito-24122026); provata con server finti, non ancora installata) | La fase R è finita |


## Fase C — Canali di interazione

Raggiungere l'agente fuori dalla Web UI (Telegram per primo) e permettergli di scrivere per primo, con la regola di sensibilità su tutto ciò che esce verso un canale. Design e decisioni: [CHANNELS_DESIGN.md](../channels/CHANNELS_DESIGN.md).

| # | Passo | Note |
| :--- | :--- | :--- |
| C0 | ~~**Interfaccia**: `start_turn` estratto dalla route di streaming, pacchetto `channels`, tabella `channel_threads`, destinazione `channel:*`, un canale finto nei test~~ ✅ 2026-11-15 ([7](../channels/CHANNELS_DESIGN.md#7-c0-come-è-stata-costruita)) | |
| C1 | ~~**Telegram, testo**: long polling, utenti ammessi, controllo della risposta con il pulsante per `private`, `/nuova`, `/stop`, `/link`~~ ✅ costruita 2026-11-27 ([8](../channels/CHANNELS_DESIGN.md#8-c1-come-è-stata-costruita)) | In uso dall'utente (dai log, [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md) 3.2). Resta da fare la prova dei pulsanti (task, approvazioni, notifiche) al telefono |
| C2 | ~~**Approvazioni** con i pulsanti, scadenza del canale~~ ✅ 2026-11-30 (con T2): Approva, Per questa chat, Rifiuta; anteprima solo se il livello del canale lo permette; il turno ripreso si consegna come un turno normale | Provate con il canale finto dei test; la prova con il bot vero al telefono è ancora da fare (come C1) |
| C3 | ~~**Notifiche**: `NotificationPolicy` letta dal runner delle automazioni~~ ✅ 2026-11-30 (con T2): esito della run secondo `on_success`/`on_failure`, approvazioni con `on_approval_needed`, niente per le prove; destinatario: il primo utente ammesso del canale | Come C2 |
| C4 | **Note vocali** ✅ 2026-12-22 (`VOICE_MODEL`, [8.1](../channels/CHANNELS_DESIGN.md#81-note-vocali-prima-parte-di-c4-22122026)); **foto** ✅ 2026-12-24 ([8.2](../channels/CHANNELS_DESIGN.md#82-foto-seconda-parte-di-c4-24122026)); **risposte vocali** ✅ 2026-12-24 ([8.3](../channels/CHANNELS_DESIGN.md#83-risposte-vocali-terza-parte-di-c4-24122026)) | Restano le prove dal telefono con una nota vocale, la sua risposta a voce, una foto e un album |
| C5 | **Altri canali** (push self-hosted, endpoint per Home Assistant, voce: [9.3](../channels/CHANNELS_DESIGN.md#93-voce-con-home-assistant-c5-e-t6)) | Dopo una misura dei tempi della voce |
| C6 | **Voce nella Web UI** ([VOICE_DESIGN](../channels/VOICE_DESIGN.md)): dettatura, lettura delle risposte e chiamata con i lavori lunghi in background ✅ 2026-12-23. Dalle prime chiamate vere: controllo delle parole sentite, server di ascolto, lunghezza secondo la richiesta ✅ 2026-12-24 | Impostazioni in «Voce e modelli» e Piper sulla CPU come seconda voce ✅ 2026-12-23. Il microfono vuole HTTPS. Prima della chiamata: un tool con cui il modello conosce i propri task |


## Fase T — Task in background e progetti

La conversazione resta libera mentre il lavoro agentico gira in background: task con stato ed eventi, esecutori (il nostro loop, le automazioni, poi agenti esterni), comandi per precisare, fermare, annullare e tornare indietro, progetti pianificati prima dell'esecuzione. Decisioni prese il 30/11/2026: [TASKS_DESIGN.md](../tasks/TASKS_DESIGN.md#9-decisioni-da-prendere). Ricerca: [TASKS_RESEARCH.md](../tasks/TASKS_RESEARCH.md).

| # | Passo | Note |
| :--- | :--- | :--- |
| T0 | ~~**Nessun messaggio perso**: coda per thread, Web UI e Telegram che accettano un messaggio durante un turno ([ISS-41](02-ISSUES.md#iss-41)); ISS-37, ISS-42~~ ✅ 2026-11-30: coda per thread con lock e passaggio atomico, "In coda" nella Web UI, Telegram in coda; in più ISS-43 (rollback tramite registry), ISS-44 (annullamento delle run), ISS-45 (automazione dalla chat in background). Provato dal vivo: API, Web UI a 1280 e 390 px (axe 0) | Coda in memoria: un riavvio la perde |
| T1 | ~~**Task del nostro loop**: tabelle `tasks` e `task_events`, `act` e `plan` delegati, risposta immediata, scheda e pannello "Attività", precedenza alla conversazione sulla GPU ([ISS-45](02-ISSUES.md#iss-45), ISS-34)~~ ✅ 2026-11-30 ([T1_CONTRACT.md](../tasks/T1_CONTRACT.md)); in più [ISS-46](02-ISSUES.md#iss-46). Provato dal vivo sul modello locale: il turno `act` diventa un task con la risposta in 0,2 s, una domanda in chat durante il task risponde in 1,0 s, il task finisce in 44 s con 2 passi e il risultato compare nella conversazione; Web UI a 1280 e 390 px, axe 0 | Due slot sul server dei modelli: da decidere con il maintainer (misura in TASKS_DESIGN 5.2) |
| T2 | ~~**Comandi sui task** da Web UI e Telegram, notifiche di fine task~~ ✅ 2026-11-30 ([T2_CONTRACT.md](../tasks/T2_CONTRACT.md)): note per un task in corso (lette prima del passo successivo; in un piano registrate come non applicate), pulsanti Pausa/Riprendi/Annulla su Telegram, risposta a un messaggio del task come nota, `/task` | Il riconoscimento in linguaggio naturale dei comandi resta fuori |
| T3 | ~~**Effetti e ritorno indietro**: inverse dichiarate dai tool, rollback tramite registry ([ISS-43](02-ISSUES.md#iss-43))~~ ✅ 2026-11-30 ([T3_CONTRACT.md](../tasks/T3_CONTRACT.md)): ogni modifica di un task è un effetto con la sua inversa (calendario: crea, modifica, cancella), "Annulla quello che ha fatto" nella Web UI e su Telegram; la conferma dell'utente vale come approvazione delle inverse (2.1) | |
| T4a | ~~**Progetti**: cartella di contesto nel repository dei progetti del runner, file attraverso il runner, fasi (`draft`…`done`), tool dell'agente, sezione "Progetti"~~ ✅ 2026-12-01 ([T4A_CONTRACT.md](../tasks/T4A_CONTRACT.md)): costruito e verificato dal vivo | Design in [T5_DESIGN.md](../tasks/T5_DESIGN.md) (sezione 5) |
| T4b | ~~**Il piano che si esegue**: conversazione del progetto, piano con dipendenze e un esecutore per lavoro, esecuzione dopo l'approvazione dell'utente~~ ✅ 2026-12-01 ([T4B_CONTRACT.md](../tasks/T4B_CONTRACT.md)): costruito e verificato dal vivo | Niente parte senza `/approve`; il piano si chiude all'approvazione |
| T4c | **Ricerca automatica** per le domande aperte; stato e notifiche dei progetti su Telegram | Non costruito ([T5_DESIGN.md](../tasks/T5_DESIGN.md), [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md) 3.2) |
| T5a | ~~**Esecutori esterni in abbonamento** (Claude Code, agy, Grok) attraverso un runner sulla macchina del workspace, con gli stessi wrapper delle deleghe di oggi~~ ✅ 2026-12-01 ([T5A_CONTRACT.md](../tasks/T5A_CONTRACT.md)): il runner (`runner/`, servizio REST) e il lato agente (tool, task esterni, ramo `agent/<job_id>`), verificati dal vivo | Design: [T5_DESIGN.md](../tasks/T5_DESIGN.md) |
| T5b | ~~**Pubblicare il ramo** di un lavoro esterno~~ ✅ 2026-12-01 ([T5B_CONTRACT.md](../tasks/T5B_CONTRACT.md)): pubblica solo l'utente dalla Web UI, con conferma; mai `--force`, mai il ramo principale | Costruito e verificato dal vivo |
| T6 | **Voce**: conferma immediata e annuncio a fine task | Con C5 |
| T7 | ~~**Dai pensieri ai progetti, e il lavoro che passa di mano**: appunti e proposte, schede tra PC e server, CLI come configurazione, area protetta con i comandi, avvio dalla pagina del progetto e da Telegram~~ ✅ 2026-12-25 ([T7_DESIGN.md](../tasks/T7_DESIGN.md)) | Verificato dal vivo; mancano OpenCode sul server e i pulsanti di Telegram da un telefono |

## Fase W — Uso reale e modalità auto

Il lavoro nato dall'uso reale dell'utente dopo il 6/12/2026: diagnosi, piani e cosa è stato costruito stanno nei documenti 08–11 di questa cartella e nel design della modalità auto, non qui. Una riga per gruppo.

| Gruppo | Cosa | Dove |
| :--- | :--- | :--- |
| W7–W10 | Selezione con il tool calling nativo, approvazioni e ricordi, ultime euristiche a parole chiave, ricerca web | [08-ROUND2-2026-12-06.md](08-ROUND2-2026-12-06.md) |
| W11–W14 | Provider Brave Search dalla UI, etichette decise dal modello, latenza (lavoro in background e avvio a freddo), meno contesto scelto dal modello | [09-ROUND3-2026-12-07.md](09-ROUND3-2026-12-07.md) |
| W15 | Modalità auto: il modello decide approva, rifiuta o chiedi (ruolo `auto_review`); decisa il 13/12/2026 | [AUTO_MODE_DESIGN.md](../security/AUTO_MODE_DESIGN.md) |
| W16–W19 | Delega `auto`/`always`/`never`, pagina del task, chat pulita con note di avanzamento, etichette del calendario e barre su mobile; installati il 14/12/2026 | [10-USAGE-2026-12-14.md](10-USAGE-2026-12-14.md) |
| W20–W25 | Tool delle etichette del calendario, visione dal server dei modelli, artefatti in chat, contesto visibile e `/compact`, grafici, diagrammi, schede e immagini nelle risposte | [11-USAGE-2026-12-15.md](11-USAGE-2026-12-15.md) |
| W26 | Il rifiuto del revisore diventa una domanda con il motivo, invece di un blocco ✅ 2026-12-24 | [AUTO_MODE_DESIGN.md 7](../security/AUTO_MODE_DESIGN.md#7-deny-semantics) |
| W27 | "Rifai con il provider scelto" dopo un ripiego sul modello locale, una risposta alla volta; i segreti restano fuori ✅ 2026-12-24 | [SENSITIVITY_DESIGN.md 9.10](../sensitivity/SENSITIVITY_DESIGN.md#910-rifare-una-risposta-con-il-provider-scelto) |
| W28 | La chat segue il testo che arriva finché non si scorre verso l'alto, con un pulsante per tornare in fondo ("Serve una conferma" se c'è un'approvazione); il testo già scritto non si ridisegna a ogni parola ✅ 2026-12-24 | `frontend/src/hooks/useStickToBottom.ts` |

Gli ISS-62…77 trovati in questo lavoro sono nella tabella di [02-ISSUES.md](02-ISSUES.md). Aperti oggi (secondo i documenti 10 e 11): la sandbox Firecracker (ISS-73, fuori da questo repository), le schede per i progressi di download, e il video, rinviato per decisione.

## Fase M — Telefono, orologio e altri utenti

| Gruppo | Cosa | Stato |
| :--- | :--- | :--- |
| U1 | ~~Login: sessioni, chiavi con nome, un amministratore~~ | **In uso** dal 29/12/2026 ([USERS_DESIGN.md](../users/USERS_DESIGN.md)) |
| U2a | ~~Ruolo ospite: una pagina sua, solo ricerca web, conversazioni in memoria~~ | **Fatto** il 29/12/2026, con revisione indipendente ([contratto](../users/U3_GUEST_CONTRACT.md)) |
| U2b.1 | ~~Ruoli creati dalla Web UI, richieste all'amministratore, conversazioni salvate per utente~~ | **Fatto** il 30/12/2026, con revisione indipendente ([contratto](../users/U4_ROLES_CONTRACT.md)) |
| U2b.2 | Telegram degli utenti, richieste su Telegram, precedenza ([contratto](../users/U5_TELEGRAM_CONTRACT.md)) | **In uso** dal 30/12/2026, con revisione indipendente; dispositivi legati a un utente: con il primo dispositivo vero |
| U2c.1 | Argomenti legati all'utente: uno strumento che vale solo per chi lo chiede ([contratto](../users/U6_FIXED_ARGS_CONTRACT.md)) | **In uso** dal 30/12/2026 |
| U2c.2 | Server MCP del gioco con argomenti chiusi: stato, chi è online, «dai un oggetto» da un elenco. Il nome di gioco accetta il punto dei giocatori Bedrock | **In uso** dal 31/12/2026 |
| U3–U4 | Dati personali per utente; identità unica | Da fare |
| M1 | ~~Interfacce generate dal modello (`show_ui`) nella Web UI~~ | **Fatto** il 29/12/2026 ([contratto](../mobile/M1_SHOW_UI_CONTRACT.md)) |
| M0, M2–M5 | App Android, orologio, registratore, iOS | Disegno ([MOBILE_DESIGN.md](../mobile/MOBILE_DESIGN.md)); M0 aspetta i dispositivi collegati |
| X2 | In chiamata, capire quando chi parla non si rivolge all'agente | Osservato nell'uso reale, da disegnare |

## Fase X — Idee dell'utente

Dagli appunti salvati fino al 30/12/2026. **Ordine approvato il 30/12:** X3 e X4, poi i ruoli (U2b), poi X5, X1 e X6; X7 rimandato.

| # | Idea | Cosa c'è già | Primo passo utile | Peso |
| :--- | :--- | :--- | :--- | :--- |
| X3 | ~~Più richieste insieme (modelli con 2 posti)~~ | **Fatto** il 30/12/2026 | I posti si leggono dal modello caricato (`parallel_slots`); uno resta alla chat, nell'altro va avanti un lavoro, tranne durante una chiamata a voce (`app.tasks.gate`). Misurato: con un lavoro accanto la chat passa da circa 120 a 78 token al secondo e la prima parola arriva 0,4 s dopo; mentre il lavoro legge un testo lungo, circa 41 | Piccolo |
| X4 | ~~Statistiche (token/s)~~ | **Fatto** il 30/12/2026, pagina Metriche | Velocità per fase, attesa della prima parola e della risposta, avvii a freddo, errori del server per tipo, da sola o insieme ad altre | Piccolo |
| X5 | ~~Revisione di sé: dalle conversazioni e dai log, regole e correzioni~~ **Fatto** il 31/12/2026 ([disegno](../review/REVIEW_DESIGN.md)), spenta finché l'utente non la accende | L'analisi fatta a mano in [12-USAGE-2026-12-30.md](12-USAGE-2026-12-30.md), le procedure approvabili, i progetti con gli agenti di coding | Un'analisi settimanale sul modello locale che scrive proposte con le prove; l'utente approva, e una correzione approvata diventa un lavoro su un ramo. Non cambia da sola regole di sicurezza né codice | Medio |
| X1 | Mappe e viaggi, dentro un **aggregatore di dati sul mondo** (servizio **Horizon**, in uso dal 31/12/2026: percorsi, soste, luoghi lungo la strada, calendario e telefono, meteo; seguono allerte, terremoti, aria): un servizio a sé, con la sua interfaccia per l'utente e un server MCP per l'agente | `show_ui`, ricerca web, calendario | Il servizio con le fonti a moduli e la prima, OpenStreetMap: luoghi, percorso, tappe e ordine migliore. Poi Google solo per traffico e orari, con un tetto di richieste. Il modulo deve bastare per aggiungere dopo meteo, satelliti, telecamere pubbliche e altro | Grande |
| X6 | ~~Scout: articoli completi, uscite di rete~~ **Fatto** il 31/12/2026 | `papers_get` legge i PDF ad accesso aperto di alcune fonti; profili di uscita configurabili | Unpaywall, Europe PMC e CORE per trovare una copia legale da un DOI, con i preprint e le versioni depositate dagli autori; stato e prova delle uscite | Medio |
| X7 | driftwm guidato dall'agente: aprire e disporre finestre, sfondo, interfacce | `driftwm msg` (JSON) legge e muove finestre, vista e segnalibri | **Rimandato** (30/12): prima gli esperimenti dell'utente sul suo PC; l'integrazione solo dopo un risultato. Come riprenderlo: sotto | Medio, sperimentale |

**Come riprendere X7.** `driftwm` è un compositore Wayland con una tela infinita (github.com/malbiruk/driftwm; nell'appunto dell'utente era scritto «DriftVM»). La sua documentazione, letta il 29 e 30/12/2026: `docs/ipc.md` (i comandi `driftwm msg`, risposte JSON), `docs/window-rules.md`, `docs/background.md`.

1. L'utente lo prova sul PC, in una finestra dentro la sessione che usa già. Domande a cui rispondere: è stabile con i suoi programmi e la sua scheda video? la tela serve davvero nel lavoro di ogni giorno? quali tre gesti vorrebbe chiedere all'agente?
2. A mano, `driftwm msg` per quei tre gesti: aprire un programma, disporre le finestre di un lavoro, tornare a un punto salvato.
3. Solo se 1 e 2 vanno bene: un piccolo server MCP sul PC con quei gesti e nient'altro (nessun comando libero, nessuna lettura del contenuto delle finestre), registrato come gli altri. Aprire un programma chiede conferma.

## Storico

| Periodo | Contenuto |
| :--- | :--- |
| ago 2026 | Fasi 0–9: hardening, provider, memoria/RAG, tool system, frontend, CI, streaming, web prefetch, vision ([ROADMAP.md](../../ROADMAP.md)) |
| set 2026 | Automazioni M0–M9 ([tracker](../automations/IMPLEMENTATION_TRACKER.md)), calendario nativo ([docs](../calendar/)) |
| ott 2026 | Selezione e visualizzazione del modello, diagnostica per messaggio, fix su router e deploy |
| 2026-10-26 | Assessment: questo documento |
