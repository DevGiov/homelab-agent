# Home Lab Agent — Frontend

Interfaccia web moderna basata su **React 19**, **Vite**, **TypeScript** e **Tailwind CSS** per interagire con l'agente LangGraph e orchestrare l'infrastruttura Homelab.

---

## 🚀 Caratteristiche Principali

- **Chat Streaming in Tempo Reale**:
  - Consumo flussi SSE tipizzati con aggiornamento istantaneo del testo e blocco di ragionamento collassabile (*Reasoning Phase*).
  - Visualizzazione metriche in tempo reale: velocità di generazione (tokens/sec), conteggio token e latenza totale.
  - Controlli di esecuzione integrati: pulsanti **Pausa**, **Riprendi** e **Interrompi**.
  - Riconnessione fluida multi-device tramite snapshot sync (`/v1/threads/{id}/stream`).
- **Supporto Multimodale (Vision)**:
  - Drag-and-drop e selettore file per immagini (JPEG, PNG, WebP, HEIC/HEIF).
  - Compressione e ottimizzazione client-side via Canvas prima dell'invio.
  - Miniature anteprima nell'input e rendering persistente dei messaggi utente anche dopo ricaricamento o cambio thread.
- **Visualizzazione Piani & Tracce di Esecuzione**:
  - `PlanViewer`: visualizzazione dei grafi d'azione multi-step con dipendenze topologiche (`depends_on`).
  - `ExecutionTraceViewer`: log dettagliato dei tool call eseguiti, compensazioni di rollback e stato delle azioni.
- **Pannello Diagnostica & Approvazioni Human-in-the-Loop (Tier 2)**:
  - `InlineApprovalCard`: Card interattiva direttamente nel flusso di chat con 4 scelte esplicite per i tool rischiosi:
    - *No (Rifiuta)*: respinge l'esecuzione senza crash.
    - *Sì (Una volta)*: autorizzazione singola per la chiamata.
    - *Sì (In questa chat)*: autorizzazione temporanea session-scoped per il thread.
    - *Sì (Sempre per il comando)*: autorizzazione permanente globale memorizzata su SQLite.
  - `ApprovalsPanel`: monitoraggio delle richieste pendenti e risoluzione rapida anche da pannello laterale.
- **Knowledge Base Integrata**:
  - Upload e gestione documenti (.md, .txt, .pdf), conteggio chunk e ricerca semantica con punteggio di similarità.
- **Impostazioni, Temi & Gestione Permessi di Sicurezza**:
  - `SettingsModal` con 4 schede: *Generale*, *Aspetto & Temi*, *Memoria* e *Sicurezza*.
  - Tab **Sicurezza**: panoramica dei guardrail automatici (Tier 1) e tabella di gestione/revoca dei permessi accordati (Tier 2).

---

## 🛠️ Sviluppo Locale

```bash
# Installa le dipendenze
npm install

# Avvia il server di sviluppo Vite verso il backend locale
VITE_API_BASE=http://localhost:8090/v1 npm run dev
```

Il server Vite espone la porta `5173`, già ammessa nei `CORS_ORIGINS` di default del backend. Senza `VITE_API_BASE` le chiamate vanno a `/v1` sulla stessa origine, come in produzione dietro nginx.

---

## 🗂️ Struttura

- `src/api/`: un modulo per gruppo di route del backend su un client `fetch` comune (`http.ts`: API key, timeout, `ApiError` con il `detail` di FastAPI già leggibile; `sse.ts`: parser degli stream).
- `src/components/`: viste e componenti; `chat/`, `automations/` e `calendar/` divisi per area. Le viste secondarie (automazioni, calendario, knowledge, impostazioni) sono caricate on demand con `React.lazy`.
- `src/hooks/`: stato e logica delle viste (`useChat`, `useChatOptions`, `useAutomationsData`, `useRunActions`, `useCalendarData`, `useCalendarNavigation`, …).
- `src/utils/`: funzioni pure (`chatMessages`, `calendarDates`, `messageAdapter`, `route`).

### URL

Vista e conversazione stanno nella URL, che è la fonte di verità: `src/utils/route.ts` (`parseRoute`, `formatRoute`, funzioni pure) e `src/hooks/useRoute.ts` (History API: `navigate` aggiunge una voce o, con `replace`, sostituisce quella corrente; indietro e avanti arrivano con `popstate`).

| URL | Posto |
|---|---|
| `/` | chat, conversazione nuova |
| `/c/<id>` | chat sulla conversazione `<id>` (codificato con `encodeURIComponent`) |
| `/automazioni`, `/memoria`, `/metriche` | le altre viste |
| `/calendario`, `/calendario?evento=<uid>` | calendario, con l'evento aperto da un link della chat |

Le correzioni automatiche sostituiscono la voce invece di aggiungerne una: un percorso sconosciuto torna a `/`, la conversazione nuova diventa `/c/<id>` al primo messaggio, una conversazione eliminata o inesistente torna a `/`, un evento chiuso o inesistente torna a `/calendario`. I link diretti richiedono che il server risponda con `index.html` a ogni percorso dell'app (vedi *Routing SPA* sotto); `vite` e `vite preview` lo fanno già.

### Grafici e diagrammi nella risposta

`MarkdownRenderer` disegna due blocchi di codice speciali, ovunque venga usato (chat, pagina del task, anteprima degli artefatti). Il blocco si disegna quando il recinto di chiusura è arrivato; durante lo streaming resta il codice.

**`chart`**: un oggetto JSON. Si valida in `src/utils/chartSpec.ts` (mai un'eccezione) e si disegna in SVG con i colori del tema (`src/components/charts/AnswerChart.tsx`, serie in `--chart-cat-1…12` di `index.css`). Niente viene valutato: i testi restano testo.

```chart
{"type": "line", "title": "Spesa mensile", "unit": "€", "x_label": "Mese", "y_label": "Costo",
 "labels": ["Gen", "Feb", "Mar"],
 "series": [{"name": "Cibo", "values": [310, 290, 350]}, {"name": "Casa", "values": [800, 800, 820]}]}
```

| Campo | Significato |
|---|---|
| `type` | `line`, `bar` (barre raggruppate), `area` (non impilata), `pie`, `scatter` |
| `title`, `x_label`, `y_label`, `unit` | opzionali; testi brevi (titolo 120 caratteri, il resto 60, unità 12) |
| `labels` | le categorie dell'asse x (testi o numeri); non serve per `scatter` |
| `series` | `[{name, values}]`; `name` opzionale. `line`, `bar`, `area`: un numero per etichetta. `pie`: una sola serie (le altre si ignorano), valori >= 0 con somma > 0. `scatter`: `values` sono coppie `[x, y]` |

- I valori sono numeri finiti (niente `null`, stringhe, `NaN`).
- Limiti: 12 serie, 5000 punti in tutto (divisi fra le serie), 24 fette per la torta, 500 righe nella tabella dei dati. Quando taglia, il grafico lo dice sotto.
- Un JSON non valido o una specifica che non passa la validazione mostra il blocco di codice com'è e una nota con il motivo.
- Il tasto **Dati** mostra gli stessi dati in una tabella; il tooltip compare al passaggio del mouse o al tocco; la legenda c'è con più di una serie (e per la torta); il grafico ha un nome accessibile.
- Lato agente: la regola del prompt è `RICH_ANSWER_RULE` in `backend/app/agent/agent_prompts.py` (solo Web UI); per i canali, `rich_blocks_to_text` in `backend/app/channels/render.py` trasforma il grafico in tabella.

**`mermaid`**: un diagramma Mermaid (flussi, sequenze, tempi, Gantt, torte…). `mermaid` si carica con `import()` solo quando compare un blocco (`src/components/charts/mermaidRender.ts`), quindi non pesa sul bundle principale. Impostazioni di sicurezza (il testo del diagramma non è attendibile): `securityLevel: 'strict'`, `startOnLoad: false`, `htmlLabels: false`, e le direttive `%%{init}%%` non possono cambiare `securityLevel`, `htmlLabels`, `dompurifyConfig` né `themeCSS` (elenco `secure`). Nella pagina entra solo l'SVG restituito da Mermaid, ripulito di nuovo da `sanitizeSvg` (niente script, attributi `on*`, URL `javascript:`). Il tema è quello dell'app (scuro o chiaro); ogni testo si disegna una volta e il risultato resta in una cache. Un errore di sintassi mostra il codice con una nota; il tasto **Codice** mostra il sorgente.

### Interfacce di `show_ui`

I blocchi che il modello descrive con `show_ui` (contratto: `docs/mobile/M1_SHOW_UI_CONTRACT.md`) arrivano in `ui_blocks` (evento `ui_block` dello stream, risposta salvata) e si disegnano in `src/components/ui-blocks/`, sopra il testo. I pulsanti di una `choice` mandano `ui_choice` (solo gli id) e valgono solo sull'ultima risposta. «Mostra come» (orologio, pannello) usa i limiti di `GET /v1/ui/surfaces`.

### Viaggi e mappe
Una risposta che ha calcolato un viaggio con Horizon (`<server>__trip_plan`, `trip_update`, `trip_get`) ne mostra la scheda (contratto: `docs/maps/TRIP_CARD_CONTRACT.md`): `components/chat/TripCards.tsx` sceglie i viaggi dalla trace, `TripCard.tsx` li rilegge da `GET /v1/trips/{id}`, `TripMap.tsx` li disegna con MapLibre GL. La scheda e la mappa sono pezzi a parte, caricati solo quando servono; il worker di MapLibre è un file di `/assets/` (`?worker&url`). La CSP di `nginx.conf` ammette come unico server esterno `https://tiles.openfreemap.org`: con un altro `map_style` in Horizon va cambiata anche lì.

### Colori e temi

- Stile con **Tailwind CSS 4**, collegato a Vite dal plugin `@tailwindcss/vite` (nessun PostCSS, nessun `tailwind.config.js`): tutta la configurazione sta in [src/index.css](src/index.css) e [src/palette.css](src/palette.css). `@source` dice dove cercare le classi (`index.html` e i sorgenti JS/TS, test compresi).
- I token (`bg`, `panel`, `border`, `fg`, `accent`, `input`, …) sono variabili CSS impostate dal tema (`theme/ThemeContext.tsx`) e definite nel blocco `@theme inline` di `index.css` come `--color-<nome>: var(--<variabile>)`, quindi i modificatori di opacità (`bg-accent/15`, `border-border/60`) funzionano. Per superfici e testi usare questi token, non colori fissi come `slate-*` o esadecimali.
- Il testo d'accento è `text-accent-text` (legge `--accent-text`, che ogni tema tiene leggibile sulle tinte dell'accento); `text-accent` non va usato, e un test lo controlla. Fondi, bordi e anelli restano `bg-accent`, `border-accent`, `ring-accent`.
- La palette dei colori fissi (`emerald`, `rose`, …) è quella di Tailwind 3 in esadecimale (`src/palette.css`): Tailwind 4 usa oklch con tinte un poco diverse, e così l'interfaccia non cambia. I test di contrasto leggono i valori da lì.
- I colori di stato si scrivono per i temi scuri (testi 100-400, fondi 900/950, bordi 700-900): le regole `body:not(.dark) :is(…)` in `index.css` (livello `utilities`) li rendono leggibili sui temi chiari. Sono scritte a mano per le sole classi usate: aggiungendo una classe di stato nuova il test in `themes.test.ts` dice quale regola manca.
- Varianti proprie (`@custom-variant` in `index.css`):
  - `can-hover:` vale solo sui dispositivi col passaggio del mouse (`@media (hover: hover)`): un controllo che compare al passaggio del mouse si nasconde con `can-hover:opacity-0`, e su telefoni e tablet resta visibile.
  - `hover:` ridefinita come `&:hover`, come in Tailwind 3: vale anche sui dispositivi touch (Tailwind 4 la limiterebbe a `@media (hover: hover)`).
  - `dark:` segue la classe `.dark` del body, non la preferenza del sistema.
- Container query (`@container/chat`, `@xl/chat:flex`) sono integrate in Tailwind 4; le soglie sono le `--container-*` predefinite, le stesse del plugin usato prima. I breakpoint (`sm`, `md`, …) sono i `--breakpoint-*` predefiniti.
- Utility proprie in `index.css` (`@utility`): `stack-y-N` / `stack-x-N` e `stack-divide-y` / `stack-divide-x` / `stack-divide-border/40` al posto di `space-y-N` e `divide-y`. Hanno le regole di Tailwind 3 (margine o bordo sui figli dal secondo in poi, specificità alta); quelle di Tailwind 4 mettono il margine sotto a tutti tranne l'ultimo con specificità zero, e dove un figlio ha un margine suo o la griglia ha le linee, il risultato cambia. `drop-shadow-soft` è l'ombra a due strati che in 3 era `drop-shadow`. Con `sm:text-sm` insieme a `leading-*` serve anche `sm:leading-5`: in 4 il `leading-*` vince sulle taglie con variante, in 3 no. `src/tailwindClasses.test.ts` controlla che le classi di Tailwind 3 cambiate o rimosse non rientrino (`space-y-*`, `divide-*`, `shadow` e `rounded` senza taglia, `bg-gradient-to-*`, `outline-none`, …).
- Le interlinee delle taglie di testo (`text-xs` = 1rem, `text-sm` = 1.25rem, …) sono assolute come in Tailwind 3: in 4 sono rapporti, e sui campi di testo che sotto i 768px vanno a 16px (regola in `index.css`) l'interlinea sarebbe cresciuta. Sono i `--text-*--line-height` nel blocco `@theme`.
- Nomi cambiati rispetto a Tailwind 3, da usare così: `shadow-xs` (era `shadow-sm`), `shadow-sm` (era `shadow`), `rounded-xs` (era `rounded-sm`), `rounded-sm` (era `rounded`), `backdrop-blur-xs` (era `backdrop-blur-sm`), `bg-linear-to-r/srgb` (era `bg-gradient-to-r`: `/srgb` per interpolare i colori come prima). Il test di sopra segnala i nomi vecchi. Il bordo predefinito (`border` senza colore) usa `--border`, e i pulsanti hanno il cursore `pointer`: stanno nel livello `base` di `index.css`.

---

## 📦 Compilazione & Typecheck

```bash
# Esegui typecheck e build di produzione
npm run build
```

L'output ottimizzato viene generato nella directory `dist/`.

---

## 🧪 Test

```bash
npm test
```

Vitest con jsdom; i test stanno accanto al modulo che verificano (`*.test.ts`) e usano il backend finto di `src/test/backend.ts` (router di `fetch`, risposte JSON e stream SSE). Coprono parser SSE, client HTTP, stream della chat, `useChat` e i calcoli puri. Girano anche in `make test` e in CI.

---

## 🌐 Deploy in Produzione (Docker & Nginx)

In produzione il frontend è compilato e servito tramite container Nginx dedicato (`agent-frontend`) orchestrato con `docker-compose.prod.yml`.

### Requisiti di Configurazione Nginx (`nginx.conf`):
1. **Supporto Streaming SSE**:
   ```nginx
   location /v1/ {
       proxy_pass http://backend:8090/v1/;
       proxy_http_version 1.1;
       proxy_set_header Connection '';
       proxy_buffering off;
       proxy_cache off;
       chunked_transfer_encoding on;
   }
   ```
2. **Payload Multimodali Grandi**:
   ```nginx
   client_max_body_size 50M;
   ```
   Necessario per consentire l'upload di immagini ad alta risoluzione convertite in base64 senza incorrere in errori HTTP 413 (*Payload Too Large*).
3. **Routing SPA**:
   ```nginx
   location / {
       try_files $uri $uri/ /index.html;
   }
   ```
   Ogni percorso dell'app (`/c/<id>`, `/memoria`, `/calendario?evento=…`) riceve `index.html`, che resta senza cache (`location = /index.html`, `Cache-Control: no-cache`); i chunk in `/assets/` sono immutabili e un chunk assente è un 404, non la pagina. Un reverse proxy davanti al container deve inoltrare tutti i percorsi, non solo `/`, e non mettere in cache `index.html`.
