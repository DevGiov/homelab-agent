# Calendar Integration Architecture & Specifications

**Progetto:** `homelab-agent`  
**Data:** 24 Settembre 2026  
**Autore:** Homelab AI Engineering  
**Stato:** Specifica Tecnica & Architettura Attiva  
**Riferimenti:** [`docs/CALENDAR_INTEGRATION_RESEARCH.md`](file:///home/deggio/Desktop/coding/progetti/homelab/projects/homelab-agent/docs/CALENDAR_INTEGRATION_RESEARCH.md), [`odysseus`](file:///home/deggio/Desktop/coding/progetti/homelab/references/odysseus)

---

## 1. Visione d'Insieme & Diagramma dei Componenti

L'integrazione del Calendario in `homelab-agent` trasforma l'assistente in un gestore temporale proattivo. L'architettura adotta un pattern **Local-First**: tutte le interrogazioni e modifiche avvengono su un database SQLite locale ad alte prestazioni, con sincronizzazione trasparente verso calendari esterni (Google Calendar, Nextcloud, CalDAV, iCal) gestita in background.

```mermaid
flowchart TB
    subgraph UI_Layer [Frontend - React 19]
        ChatUI[Chat Interface\nMarkdown Anchor #event-uid]
        CalendarUI[CalendarView\nMonth / Week / Agenda]
        AutoUI[Automations Hub]
    end

    subgraph API_Layer [FastAPI Backend]
        Router[calendar_router.py\n/v1/calendar/*]
        ApiAuth[verify_api_key / X-API-Key]
    end

    subgraph Agent_Layer [Agent & Automation Runtimes]
        ReAct[Agent ReAct Loop\nask / act / plan]
        Registry[CalendarRegistry\ncalendar_tool.py]
        Runner[Automations Runner v2\nStepType.CALENDAR]
    end

    subgraph Data_Layer [Data & Storage]
        DB[(calendar.db\nSQLite WAL)]
        Guard[security/policy.py\nSafe View / High Risk Delete]
    end

    subgraph Sync_Layer [Sync & Integrations]
        SyncEngine[calendar_sync.py\niCal Feed / CalDAV Engine]
        IntMgr[IntegrationManager\nCifratura Fernet Credentials]
        RemoteProviders[Google Calendar / Nextcloud / Webcal]
    end

    CalendarUI -->|REST /v1/calendar| Router
    ChatUI -.->|Visualizza o Clicca Evento| CalendarUI
    Router --> DB

    ReAct --> Registry
    Registry --> Guard
    Registry --> DB

    AutoUI --> Runner
    Runner --> DB

    SyncEngine <--> DB
    SyncEngine --> IntMgr
    SyncEngine <--> RemoteProviders
```

---

## 2. Modello Dati & Database SQLite (`/data/calendar.db`)

Il database è gestito tramite SQLite in modalità WAL (`PRAGMA journal_mode = WAL`) con busy timeout a 30 secondi per garantire concorrenza pulita tra Agent loop, chiamate REST del frontend e worker di sincronizzazione.

### 2.1 Tabella `calendars`
Contiene la definizione dei calendari logici registrati:

```sql
CREATE TABLE IF NOT EXISTS calendars (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    color TEXT NOT NULL DEFAULT '#3b82f6',
    source TEXT NOT NULL DEFAULT 'local', -- 'local', 'caldav', 'google', 'ics_subscription'
    sync_url TEXT,
    account_id TEXT,                      -- FK logica verso integrations.id
    is_visible INTEGER NOT NULL DEFAULT 1,
    is_read_only INTEGER NOT NULL DEFAULT 0,
    last_synced_at TEXT,
    sync_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

### 2.2 Tabella `calendar_events`
Rappresenta i singoli eventi o appuntamenti:

```sql
CREATE TABLE IF NOT EXISTS calendar_events (
    uid TEXT PRIMARY KEY,
    calendar_id TEXT NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
    summary TEXT NOT NULL,
    description TEXT DEFAULT '',
    location TEXT DEFAULT '',
    dtstart TEXT NOT NULL,                -- ISO-8601 (YYYY-MM-DDTHH:MM:SS)
    dtend TEXT NOT NULL,                  -- ISO-8601 (YYYY-MM-DDTHH:MM:SS)
    all_day INTEGER NOT NULL DEFAULT 0,
    is_utc INTEGER NOT NULL DEFAULT 1,
    rrule TEXT DEFAULT '',                -- RFC-5545 RRULE per eventi ricorrenti
    recurrence_exdates TEXT DEFAULT '[]', -- JSON array di date escluse
    category TEXT DEFAULT 'general',      -- 'meeting', 'personal', 'homelab', 'flight', 'reminder'
    label_id TEXT DEFAULT NULL,           -- etichetta (§2.4); nessuna chiave esterna: si toglie via codice
    importance TEXT DEFAULT 'normal',     -- 'low', 'normal', 'high', 'critical'
    status TEXT DEFAULT 'confirmed',      -- 'confirmed', 'tentative', 'cancelled'
    reminder_minutes INTEGER DEFAULT NULL,
    remote_href TEXT,                     -- URL o path remoto per sync CalDAV/Google
    remote_etag TEXT,                     -- ETag per evitare sovrascritture concorrenti
    sync_pending TEXT DEFAULT NULL,       -- 'create', 'update', NULL
    source_type TEXT DEFAULT 'manual',    -- 'manual', 'agent', 'automation', 'sync'
    source_id TEXT DEFAULT NULL,          -- run_id automazione o URL feed
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cal_events_dt ON calendar_events(dtstart, dtend);
CREATE INDEX IF NOT EXISTS idx_cal_events_cal ON calendar_events(calendar_id);
CREATE INDEX IF NOT EXISTS idx_cal_events_cat ON calendar_events(category);
CREATE INDEX IF NOT EXISTS idx_cal_events_label ON calendar_events(label_id);
```

`label_id` è l'unica colonna aggiunta dopo la prima versione dello schema: `init_calendar_db` la crea sui database più vecchi con `ensure_columns` (`app/core/sqlite_utils.py`), senza toccare gli eventi. `category` resta quello che era (testo libero, filtro, `CATEGORIES` dell'import iCal): l'etichetta è un'altra cosa, con nome e colore, e non lo sostituisce.

### 2.3 Tabella `calendar_tombstones`
Traccia le cancellazioni avvenute in locale che devono essere propagate al server remoto:

```sql
CREATE TABLE IF NOT EXISTS calendar_tombstones (
    uid TEXT PRIMARY KEY,
    calendar_id TEXT NOT NULL,
    remote_href TEXT,
    deleted_at TEXT NOT NULL,
    sync_attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
```

### 2.4 Tabella `calendar_labels` (etichette, W19)
Un'etichetta raggruppa gli eventi dello stesso genere ("Lavoro teatro") e ne dà il colore. Un evento ne ha al massimo una (`calendar_events.label_id`).

```sql
CREATE TABLE IF NOT EXISTS calendar_labels (
    id TEXT PRIMARY KEY,                  -- 'lbl_' + 10 esadecimali
    name TEXT NOT NULL,                   -- 1-40 caratteri, unico senza badare alle maiuscole
    color TEXT NOT NULL,                  -- esadecimale minuscolo, sempre uno della tavolozza
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_cal_labels_name ON calendar_labels(name COLLATE NOCASE);
```

- **Tavolozza fissa di dieci colori** in `app/calendar/labels.py` (`PALETTE`: chiave, nome italiano, esadecimale, colorId di Google più vicino): rosso, arancione, giallo, verde, turchese, blu, indaco, viola, rosa, grigio. Il frontend ne tiene la copia in `frontend/src/utils/calendarLabels.ts` (`LABEL_PALETTE`); un test del backend le confronta. Un colore si accetta come esadecimale, chiave o nome (`"blu"`) e si salva sempre come esadecimale; fuori dalla tavolozza è un errore 422.
- **Colore di un evento (`display_color`).** Ogni risposta con eventi (`list_events`, `get_event`, `check_conflict`, quindi anche l'API e i tool) porta `label` (`{id, name, color}` o `null`) e `display_color`: il colore dell'etichetta, altrimenti `calendar_color`. Il campo `color` dell'evento (esistente, mai usato dalla UI) non entra nel calcolo.
- **Eliminazione.** `DELETE /labels/{id}` mette a `NULL` il `label_id` degli eventi che la usavano nella stessa transazione: gli eventi restano, col colore del calendario. Un `label_id` che non esiste (più) vale "nessuna etichetta" anche in `save_event`.
- **Sync.** Il sync aggiorna un evento con i soli campi del feed: l'etichetta (e `color`) dell'evento esistente restano.

---

## 3. Specifiche Strumenti Agent (`CalendarRegistry`)

L'agente ha accesso a strumenti granulari senza dipendere da mega-funzioni ambigue. Ogni tool è tipizzato con schema JSON conforme alle mode policies di `homelab-agent`.

| Nome Tool | Scopo | Parametri Principali | Rischio / Guardrail |
| :--- | :--- | :--- | :--- |
| `calendar_list_calendars` | Elenca calendari configurati **e le etichette** (`labels`: id, nome, colore) | Nessuno | `SAFE_TOOLS` (`calendar.read`) |
| `calendar_list_events` | Ricerca eventi in un intervallo temporale; risposta compatta e a pagine (vedi sotto) | `start_date`, `end_date`, `calendar_id`, `category`, `query`, `limit` (200, massimo 500), `offset` | `SAFE_TOOLS` (`calendar.read`) |
| `calendar_get_event` | Recupera dettagli completi evento | `event_id` (UID) | `SAFE_TOOLS` (`calendar.read`) |
| `calendar_create_event` | Crea uno o più eventi con deduplicazione | `summary`, `start_time`, `end_time`, `duration`, `location`, `description`, `category`, `label`, `calendar_id`, `events` (batch) | `SAFE_TOOLS` (`calendar.write`) |
| `calendar_update_event` | Aggiorna campi di un evento esistente | `event_id`, `summary`, `start_time`, `end_time`, `location`, `description`, `category`, `label`, `status` | `SAFE_TOOLS` (`calendar.write`) |
| `calendar_delete_event` | Rimuove un evento | `event_id` | `HIGH_RISK_TOOLS` (`calendar.destructive` — richiede conferma/approval) |
| `calendar_list_labels` | Elenca le etichette (nome, colore come chiave della tavolozza, numero di eventi) e le chiavi dei colori | Nessuno | `SAFE_TOOLS` (`calendar.read`) |
| `calendar_create_label` | Crea un'etichetta | `name`, `color` (chiave o nome italiano/inglese della tavolozza; blu se manca) | `SAFE_TOOLS` (`calendar.write`) |
| `calendar_update_label` | Rinomina o ricolora un'etichetta | `label` (nome, senza badare alle maiuscole), `name`, `color` | `SAFE_TOOLS` (`calendar.write`) |
| `calendar_delete_label` | Elimina un'etichetta; i suoi eventi restano senza | `label` | `HIGH_RISK_TOOLS` (`calendar.destructive` — richiede conferma/approval), come `calendar_delete_event` |
| `calendar_label_events` | Mette l'etichetta a molti eventi in una chiamata; `label` vuota la toglie | `label`, `event_ids` (al massimo 500) | `SAFE_TOOLS` (`calendar.write`) |
| `calendar_check_availability` | Calcola matematicamente gli slot liberi | `date`, `duration_minutes`, `start_hour`, `end_hour`, `calendar_id` | `SAFE_TOOLS` (`calendar.read`) |

**Etichette nei tool.** `label` è il *nome* di un'etichetta esistente, senza badare alle maiuscole ("aggiungi il turno come lavoro teatro"). Un nome sconosciuto è un errore che elenca le etichette che esistono (nel batch, per quell'elemento soltanto: gli altri si creano) e non crea né modifica nulla; in `calendar_update_event` la stringa vuota toglie l'etichetta, e un aggiornamento senza `label` la lascia. Le etichette si creano e si gestiscono con i cinque tool sopra (W20); `calendar_list_calendars` continua a elencarle (id, nome, colore esadecimale), ma l'elenco da usare è `calendar_list_labels`.

**Gestione delle etichette (W20).** Stesso codice dell'API REST (`app/calendar/labels.py`): un colore sconosciuto è un errore che elenca chiave e nome italiano di ognuno dei dieci colori, un nome già usato (senza maiuscole) dice che l'etichetta esiste, un nome non trovato elenca le etichette che esistono. `calendar_label_events` lavora su una lista di uid (massimo 500 per chiamata, i doppioni contano una volta) e risponde con `changed`, `unchanged` (l'avevano già) e gli uid sconosciuti (`unknown`, `unknown_ids`, i primi venti); `label` è obbligatoria: senza, non si toglie niente per sbaglio. Nessuna etichetta cambia gli altri campi dell'evento.

**Classificazione.** I flussi dati sono `PRIVATE` (nessun risultato non attendibile) come per gli altri tool del calendario. In modalità normale le letture e le tre scritture (`create`, `update`, `label_events`) non chiedono conferma, come `calendar_create_event` e `calendar_update_event` (sono in `VIEW_TOOLS`); `calendar_delete_label` la chiede, come `calendar_delete_event`. In modalità auto (classi di `docs/security/AUTO_MODE_DESIGN.md` 12.2) le tre scritture sono `light_write` e l'eliminazione è `destructive` (bloccata, mai approvata dal revisore).

**Ritorno indietro (T3).** Ogni scrittura ha l'inversa in `app/agent/tool_catalog.py`: `create_label` → `calendar_delete_label`; `update_label` → `calendar_update_label` col nome e il colore di prima (letti prima di eseguire); `label_events` → un `calendar_label_events` per ogni etichetta di prima (anche "nessuna"), solo per gli eventi che sono cambiati; `delete_label` → il tool interno `calendar_restore_label`, che ricrea l'etichetta (stesso nome e colore, id nuovo) e la rimette agli eventi che l'avevano (se nel frattempo ne esiste una con lo stesso nome, usa quella). `calendar_restore_label` non è esposto al modello, come `calendar_restore_event`. Il ritorno indietro di `calendar_update_event` con `label` resta com'era (il nome di prima, o `""`).

**`calendar_list_events` per il modello (W20).** Prima restituiva l'evento intero (colori, id doppi, campi di sincronizzazione): per qualche mese di eventi 47.071 caratteri, e il ciclo dell'agente taglia i risultati di un turno a `TRUNCATION_LIMIT` (40.000 caratteri in tutto), così il modello credeva la lista incompleta e la rileggeva a pezzi. Ora ogni evento ha solo `uid`, `summary`, `start`, `end`, `all_day`, e quando ci sono `location`, `label` (il nome), `calendar` (il nome), `status` (se non è `confirmed`), `recurring` e `description` (accorciata a 120 caratteri). La risposta ha `total` (gli eventi che corrispondono ai filtri), `returned` e, se `limit` (200, massimo 500) o il tetto di 28.000 caratteri (`LIST_CHAR_BUDGET`: la lista si ferma prima che il ciclo la tagli) ne lasciano fuori, `truncated: true` con `hint`: restringere le date o leggere la pagina dopo con `offset` (ordine: inizio, poi uid, stabile tra le pagine). Con eventi di 300-400 caratteri una pagina ne porta circa 70-90, quindi `returned` può essere sotto `limit`. `GET /v1/calendar/events` non cambia: la UI riceve l'evento intero.

### Caratteristiche Fondamentali mutuate da Odysseus
1. **Smart Deduplication:** Prima di inserire un nuovo evento, il tool esegue `find_existing_event(summary, dtstart)`. Se esiste già un evento identico, restituisce `status: "already_exists"` e il link all'evento esistente, prevenendo la moltiplicazione di eventi al riesame di email o task.
2. **Durate Naturali:** Gestione integrata di valori come `"30m"`, `"45min"`, `"1h"`, `"1h30m"`. Se `end_time` non è fornito, viene calcolato determinando il delta matematico senza chiedere calcoli aritmetici all'LLM.
3. **Ancore Markdown:** Ogni risposta di creazione/modifica include il tag Markdown `[Titolo](#event-<uid>)`.

---

## 4. Specifiche API REST (`/v1/calendar`)

Tutte le richieste richiedono autenticazione tramite header `X-API-Key`.

### Calendari
- `GET /v1/calendar/calendars` → Lista calendari con statistiche evento.
- `POST /v1/calendar/calendars` → Creazione di un calendario.
- `PUT /v1/calendar/calendars/{calendar_id}` → Modifica proprietà calendario (nome, colore, visibilità).
- `DELETE /v1/calendar/calendars/{calendar_id}` → Cancellazione calendario e dei suoi eventi a cascata.

### Etichette
- `GET /v1/calendar/labels` → `{labels: [{id, name, color, event_count}], palette: [{key, name, color, google_color_id}]}`, in ordine alfabetico.
- `POST /v1/calendar/labels` `{name, color?}` → 201 con l'etichetta (colore predefinito: blu). Nome vuoto, oltre 40 caratteri o già usato (senza maiuscole), e colore fuori dalla tavolozza: 422.
- `PUT /v1/calendar/labels/{id}` `{name?, color?}` → rinomina o ricolora (404 se non c'è). Il colore cambia subito negli eventi che la usano.
- `DELETE /v1/calendar/labels/{id}` → elimina e toglie l'etichetta dagli eventi.

### Eventi
- `GET /v1/calendar/events?start_date=...&end_date=...&calendar_id=...&label_id=...&query=...` → Ricerca ed estrazione eventi per la griglia o agenda.
- `GET /v1/calendar/events/upcoming?days=7` → Eventi imminenti nei successivi N giorni.
- `GET /v1/calendar/events/{event_id}` → Dettaglio evento singolo.
- `POST /v1/calendar/events` → Creazione evento con deduplicazione automatica. `label_id` opzionale (404 se non esiste).
- `PUT /v1/calendar/events/{event_id}` → Aggiornamento evento. `label_id` cambia l'etichetta; `"label_id": null` esplicito la toglie, se manca dal corpo resta quella che c'è.
- `DELETE /v1/calendar/events/{event_id}` → Eliminazione evento (con generazione tombstone se remoto).

### Disponibilità & Sync
- `GET /v1/calendar/availability?start_time=...&duration=30m` → Controllo conflitti per uno slot orario.
- `POST /v1/calendar/sync` → Forza la sincronizzazione immediata dei feed e provider configurati.

---

## 5. Specifiche Frontend UI (`CalendarView.tsx`)

Il componente `CalendarView` è progettato in conformità al design system React 19 di `homelab-agent` (Dark Glassmorphism, Tailwind CSS, transizioni fluide):

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                             CalendarView Header                             │
│ [ < ] [ Oggi ] [ > ]  Settembre 2026      [ Mese | Settimana | Agenda ]     │
│                                           [ + Nuovo Evento ]  [ ⟳ Sync ]   │
├─────────────────────┬───────────────────────────────────────────────────────┤
│ Sidebar Filtri      │ Griglia Calendario (Mese / Settimana / Agenda)        │
│                     │                                                       │
│ [ ] Ricerca rapida  │  Lun    Mar    Mer    Gio    Ven    Sab    Dom      │
│                     │  ────────────────────────────────────────────────     │
│ CALENDARI           │  [ 21 ] [ 22 ] [ 23 ] [ 24 ] [ 25 ] [ 26 ] [ 27 ]     │
│ [x] 🔵 Personale    │                       ┌─────────────┐                 │
│ [x] 🟣 Homelab      │                       │ 10:00 Team  │                 │
│                     │                       │ 15:00 Call  │                 │
│ CATEGORIE           │                       └─────────────┘                 │
│ [x] Meeting         │                                                       │
│ [x] Manutenzioni    │                                                       │
│ [x] Personale       │                                                       │
└─────────────────────┴───────────────────────────────────────────────────────┘
```

- **Integrazione Navigazione:** Aggiunta opzione `'calendar'` al selettore in [`ThreadList.tsx`](file:///home/deggio/Desktop/coding/progetti/homelab/homelab-agent/frontend/src/ThreadList.tsx) (`Chat Agent | Automations | Calendario`).
- **Modale Evento:** Form moderno per titolo, calendario di appartenenza, data e ora inizio/fine (o flag Tutto il giorno), luogo/URL meeting e note descrittive.
- **Responsività Mobile:** Vista compatta a riga di giorni con lista sottostante per schermi smartphone.

### 5.1 Etichette, colori e corsie (W19)
- **Colore.** Ogni vista (mese, settimana, agenda, dettaglio del giorno su mobile) disegna un evento con `display_color` (`eventColor()` in `utils/calendarLabels.ts`); il nome dell'etichetta compare nell'agenda, nella settimana, nel dettaglio del giorno e nel `title` delle pillole.
- **Gestione.** Il pannello "Gestisci Calendari" ha la scheda **Etichette**: elenco, aggiunta, rinomina e colore in linea, eliminazione con conferma (che dice quanti eventi restano). Il `ColorPicker` è lo stesso dei calendari, senza il selettore libero (`allowCustom={false}`), con i dieci colori per nome. Nella `EventModal` il campo **Etichetta** ha "Nessuna (colore del calendario)" e le etichette.
- **Corsie** (`utils/calendarLanes.ts`, funzioni pure con test). Per ogni riga (settimana) della griglia mensile: prima gli eventi di più giorni e "tutto il giorno", per primo giorno (nella riga) e poi dal più lungo; poi gli eventi con orario, per ora di inizio. Ognuno prende la prima corsia libera in tutti i suoi giorni della riga e la tiene. `daySlots()` dà a un giorno una cella per corsia (vuota dove non c'è nulla, perché le barre non cambino altezza), con il limite di corsie visibili e il conteggio dei nascosti.
- **Giorni di un evento** (`eventSpan()`): l'ultimo giorno è quello di `dtend`, salvo una fine a mezzanotte o senza orario (esclusiva, come `DTEND` di iCalendar), che non conta; al massimo 62 giorni. `groupByDate` mette un evento di più giorni in ognuno dei suoi, quindi anche la vista settimanale e il conteggio del giorno lo vedono.
- **Mobile (< 640 px).** Al posto dei puntini, una barra sottile per evento (`h-1`) a tutta larghezza della cella, impilate dall'alto nell'ordine delle corsie: tre al massimo, poi "+N" (con "altri eventi" per i lettori di schermo). Dove la cella è larga (container query `@[5rem]`, 80 px) la barra è alta `h-4` e mostra l'inizio del titolo (solo nel primo giorno della barra in quella riga). Gli estremi sono arrotondati solo dove l'evento comincia e finisce; ogni barra è `role="img"` con "titolo, orario". Il tocco passa alla cella, che apre il dettaglio del giorno (invariato: titoli e orari, ora col colore e il nome dell'etichetta).
- **Desktop.** Le stesse corsie, con pillole coi titoli: un evento di più giorni è un unico pulsante nel primo giorno (e all'inizio di ogni riga) e nei giorni dopo una barra continua senza margini; i giorni liberi di una corsia sono celle vuote della stessa altezza.

### 5.2 Colori e sync
Il sync (`app/calendar/sync.py`) è oggi solo in lettura: scarica un feed iCal per URL e ne legge `UID`, `SUMMARY`, `DESCRIPTION`, `LOCATION`, `DTSTART`, `DTEND`, `STATUS` e `CATEGORIES`. Non legge `COLOR` (RFC 7986) né il `colorId` di Google e non scrive niente verso CalDAV o Google (le colonne `remote_href`, `remote_etag`, `sync_pending` e la tabella dei tombstone sono pronte, ma nessun codice le consuma). Perciò le etichette e i loro colori restano locali; la tavolozza porta già il `google_color_id` più vicino per quando ci sarà un'esportazione.

