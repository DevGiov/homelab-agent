# X1: il viaggio nella chat (contratto)

> 31/12/2026. Quando l'assistente calcola un viaggio con Horizon (il servizio delle mappe, un progetto a parte, collegato via MCP), la chat mostra una scheda con la mappa. Horizon ha già la sua pagina: qui si vede, là si modifica.

## 1. Da dove nasce

- I passi riusciti di `<server>__trip_plan`, `<server>__trip_update` e `<server>__trip_get` il cui risultato ha `trip_id` (16 cifre esadecimali). Il nome del server MCP non è fisso.
- Se in una risposta lo stesso viaggio compare più volte, una scheda sola. Al massimo 3 schede per risposta, le ultime.
- La scheda mostra il viaggio **com'è adesso**: se è stato cambiato dopo, si vede quello nuovo; se è stato eliminato, lo dice.

## 2. Server

`GET /v1/trips/{trip_id}`, con la stessa autenticazione delle altre route: chiede a Horizon `GET {HORIZON_URL}/api/v1/trips/{trip_id}` e passa solo i campi della sezione 3.

- `HORIZON_URL`: impostazione nuova nel `.env`, vuota di base (vuota = 404 `not_configured`, e la scheda mostra solo il testo). Documentata in `.env.example` con un indirizzo inventato.
- `trip_id` si controlla con `^[0-9a-f]{16}$` prima di usarlo (422), così non può diventare un altro percorso.
- Niente redirect seguiti, 10 secondi al massimo, risposta oltre 3 MB rifiutata. Horizon spento o risposta non valida: 502 `unavailable`; 404 di Horizon: 404 `not_found`.
- Il viaggio non si scrive nei log.

## 3. Forma

`{id, title, seconds, stopped_seconds, meters, reordered, late, attribution, mode, map_style, break_notes?, stops: [{name, detail, lon, lat, minutes, unsure, rest?, hours?, seconds?, meters?, arrive?, leave?, line?}]}`. `rest`: una sosta trovata da Horizon, con `hours` se è aperta quando ci si arriva; `break_notes`: dove non ne ha trovate. `line`: `[[lon, lat], ...]` dal punto precedente. `map_style` è l'indirizzo dello stile della mappa, da `GET {HORIZON_URL}/api/v1/settings` (si tiene in memoria un'ora). Horizon risponde con `stops: [{place: {name, detail, lon, lat, ...}, minutes, unsure, seconds, meters, line, arrive, leave}]` e `asked.options.mode`.

## 4. Scheda

- Titolo, durata, distanza e modo; sotto, le tappe con gli orari (compatte: da 5 in su si aprono con «Mostra tutte le tappe»); l'avviso di una tappa incerta; «Tempi senza il traffico» con i crediti delle strade, che così restano anche senza mappa; il link «Apri in Horizon», che è `map_url` del risultato dello strumento, solo se è `http` o `https`.
- La mappa (MapLibre GL, caricato solo quando serve, in un pezzo a parte) con percorso a colori per tratto e segnaposti A, 1, 2, … B. Alta 240 px, larga quanto il messaggio, attribuzione visibile. Trascinare con un dito scorre la chat: per muovere la mappa servono due dita (`cooperativeGestures`), con i testi in italiano.
- La mappa di sfondo si chiede a un server esterno, che vede la zona. In **incognito** non parte da sola: «Mostra la mappa» con una riga che lo dice.
- Senza WebGL, o se lo sfondo non arriva: restano le tappe, senza errori rossi.
- I nomi dei luoghi vengono da fuori: solo testo, mai HTML.
- Accessibilità: la scheda è una `section` con il titolo; le tappe sono una lista ordinata; la mappa ha un nome e non cattura il focus della tastiera senza che la si scelga.
- **CSP** di `nginx`: solo le origini che servono allo sfondo (`https://tiles.openfreemap.org`) e il worker `blob:`/`self`, niente di più largo. I WebSocket delle chiamate si nominano (`ws://$host:*`, `wss://$host:*`): per alcune versioni di Safari `'self'` non li comprende.

## 5. Prove

Ogni «solo», «mai» e «non» ha un test. Backend: `tests/test_trips.py`. Frontend: scheda con e senza mappa, viaggio cambiato, eliminato, servizio non configurato o spento, incognito, link non valido, doppioni.

## 6. Come è stato costruito (31/12/2026)

Sul ramo `x1-card`. Provato con il frontend compilato, servito con la CSP di `nginx.conf`, il backend vero e un Horizon finto, in Chromium senza finestra; non ancora provato dal vivo, con lo sfondo vero o su un telefono.

- **Server**: [`app/trips/horizon.py`](../../backend/app/trips/horizon.py) e la route [`trips.py`](../../backend/app/api/routes/trips.py). I 10 secondi valgono per tutta la lettura, viaggio e stile insieme. I 3 MB si contano sui byte ricevuti. Anche uno stile che non è un indirizzo `http` o `https`, o delle impostazioni che mancano, sono 502 (mai «eliminato»). Un filtro toglie dal log di `httpx` le richieste di un viaggio, il cui indirizzo basta ad aprirlo; il log degli accessi del backend registra ancora `/v1/trips/<id>`.
- **Frontend**: [`TripCards.tsx`](../../frontend/src/components/chat/TripCards.tsx) (quali viaggi), [`TripCard.tsx`](../../frontend/src/components/chat/TripCard.tsx) (la scheda), [`TripMap.tsx`](../../frontend/src/components/chat/TripMap.tsx) (la mappa). Scheda e mappa sono pezzi a parte: il caricamento iniziale cresce di circa 1,7 kB (0,9 kB compressi), la mappa pesa circa 1 MB più 0,5 MB di worker e si scarica solo quando serve.
- **Il viaggio com'è adesso**: ogni scheda che compare lo rilegge, e ciò che arriva aggiorna tutte le schede dello stesso viaggio nella pagina. Un'eliminazione fatta in Horizon si vede alla rilettura successiva.
- **Senza indirizzo o senza Horizon**: la scheda ha il titolo letto dal turno e il link; con Horizon spento aggiunge che il viaggio non si può leggere.
- **Scelte dove il contratto taceva**: chiusa (da 5 tappe), la scheda mostra partenza, arrivo e le tappe da controllare. Mostra anche l'avviso di arrivo in ritardo, l'ordine cambiato, la sosta e il tratto dal punto precedente (con più di due tappe). La mappa non si ruota. Lo sfondo che non arriva entro 15 secondi lascia le tappe.
- **CSP**: `connect-src 'self' https://tiles.openfreemap.org` e `worker-src 'self' blob:`, anche sui file di `/assets/` perché un worker segue la CSP del proprio file. Prima la pagina non limitava le connessioni: ora un'installazione compilata con un `VITE_API_BASE` su un'altra origine non funzionerebbe senza aggiungerla.
