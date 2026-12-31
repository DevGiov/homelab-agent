# X1: il viaggio nella chat (contratto)

> 31/12/2026. Quando l'assistente calcola un viaggio con Horizon (il servizio delle mappe, un progetto a parte, collegato via MCP), la chat mostra una scheda con la mappa. Horizon ha già la sua pagina: qui si vede, là si modifica.

## 1. Da dove nasce

- I passi riusciti di `<server>__trip_plan`, `<server>__trip_update` e `<server>__trip_get` il cui risultato ha `trip_id` (16 cifre esadecimali). Il nome del server MCP non è fisso.
- Se in una risposta lo stesso viaggio compare più volte, una scheda sola. Al massimo 3 schede per risposta, le ultime.
- La scheda mostra il viaggio **com'è adesso**: se è stato cambiato dopo, si vede quello nuovo; se è stato eliminato, lo dice.

## 2. Server

`POST /v1/trips/read` con `{trip_id}`, con la stessa autenticazione delle altre route: chiede a Horizon `GET {HORIZON_URL}/api/v1/trips/{trip_id}` e passa solo i campi della sezione 3.

- `HORIZON_URL`: impostazione nuova nel `.env`, vuota di base (vuota = 404 `not_configured`, e la scheda mostra solo il testo). Documentata in `.env.example` con un indirizzo inventato.
- `trip_id` si controlla con `^[0-9a-f]{16}$` prima di usarlo (422), così non può diventare un altro percorso.
- L'id apre il viaggio a chi lo conosce: sta nel corpo della richiesta e mai in un indirizzo di questo servizio, perché gli indirizzi finiscono nei log degli accessi (del backend, di nginx, di un proxy davanti). Le righe degli accessi restano tutte.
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

- **Server**: [`app/trips/horizon.py`](../../backend/app/trips/horizon.py) e la route [`trips.py`](../../backend/app/api/routes/trips.py). I 10 secondi valgono per tutta la lettura, viaggio e stile insieme. I 3 MB si contano sui byte ricevuti. Anche uno stile che non è un indirizzo `http` o `https`, o delle impostazioni che mancano, sono 502 (mai «eliminato»). Un filtro toglie dal log di `httpx` le richieste di un viaggio, il cui indirizzo basta ad aprirlo.
- **Frontend**: [`TripCards.tsx`](../../frontend/src/components/chat/TripCards.tsx) (quali viaggi), [`TripCard.tsx`](../../frontend/src/components/chat/TripCard.tsx) (la scheda), [`TripMap.tsx`](../../frontend/src/components/chat/TripMap.tsx) (la mappa). Scheda e mappa sono pezzi a parte: il caricamento iniziale cresce di circa 1,7 kB (0,9 kB compressi), la mappa pesa circa 1 MB più 0,5 MB di worker e si scarica solo quando serve.
- **Il viaggio com'è adesso**: ogni scheda che compare lo rilegge, e ciò che arriva aggiorna tutte le schede dello stesso viaggio nella pagina. Un'eliminazione fatta in Horizon si vede alla rilettura successiva.
- **Senza indirizzo o senza Horizon**: la scheda ha il titolo letto dal turno e il link; con Horizon spento aggiunge che il viaggio non si può leggere.
- **Scelte dove il contratto taceva**: chiusa (da 5 tappe), la scheda mostra partenza, arrivo e le tappe da controllare. Mostra anche l'avviso di arrivo in ritardo, l'ordine cambiato, la sosta e il tratto dal punto precedente (con più di due tappe). La mappa non si ruota. Lo sfondo che non arriva entro 15 secondi lascia le tappe.
- **CSP**: `connect-src 'self' https://tiles.openfreemap.org` e `worker-src 'self' blob:`, anche sui file di `/assets/` perché un worker segue la CSP del proprio file. Prima la pagina non limitava le connessioni: ora un'installazione compilata con un `VITE_API_BASE` su un'altra origine non funzionerebbe senza aggiungerla.

## 7. In calendario e sul telefono (31/12/2026)

Da un viaggio della chat: un evento nel calendario dell'agente, o un messaggio su Telegram. Con un pulsante della scheda o a parole. Titolo, orari e tappe li legge il codice da Horizon in quel momento ([`share.py`](../../backend/app/trips/share.py)): né la pagina né il modello li ricopiano.

### 7.1 Route e strumenti

| Dalla scheda | A parole | Che cosa fa |
| :--- | :--- | :--- |
| `POST /v1/trips/calendar` → `{status: created \| updated, uid}` | `trip_to_calendar(trip_id?)` | Crea o aggiorna l'evento |
| `POST /v1/trips/phone` → 204 | `trip_to_phone(trip_id?)` | Manda il messaggio |

- Solo l'amministratore: le route sono dietro `verify_api_key`, e uno strumento di questo codice non si può dare a un ruolo (`grants.nature`).
- Senza `HORIZON_URL` i due strumenti non ci sono e la scheda non ha pulsanti.
- **L'id**: il risultato di uno strumento non si rilegge nel turno dopo, quindi per «mettilo in calendario» il modello di solito non ce l'ha. Senza id vale l'ultimo viaggio della conversazione, preso dagli stessi passi che fanno nascere la scheda (`<server>__trip_plan|update|get`, qualunque sia il nome del server). Se il viaggio è di questo stesso turno l'id si chiede: quello salvato sarebbe un altro.
- **Il viaggio di una risposta**: la cronologia che il modello rilegge ha, sotto quella risposta, una riga con il `trip_id` (`horizon.with_trip_note`), anche se il turno si è fermato a chiedere una conferma e anche in incognito. Trovato dal vivo il 31/12/2026: senza, «parto alle 10 invece» faceva un viaggio nuovo e un secondo evento.
- Il gruppo `trips` va al modello anche quando il router sceglie solo il calendario, se la conversazione ha un viaggio recente o il turno usa il server delle mappe.
- **Quando non si può** arriva una frase, mai un errore tecnico: `not_configured`, `not_found` (404), `unavailable` (502), `no_departure` (409), `calendar_failed` (502), `not_connected`, `no_chat`, `not_allowed` (409), `not_sent` (502). Se Telegram non è collegato il modello lo sa prima che si chieda una conferma (`BaseToolRegistry.cannot_run`).

### 7.2 L'evento

- Uno per viaggio: l'uid è ricavato dall'id con un hash (compare negli indirizzi e nei log, e da lì non si torna al viaggio). La seconda volta si aggiorna lo stesso; restano il calendario, l'etichetta e il promemoria scelti dall'utente. Se l'utente l'ha eliminato, si ricrea.
- Dalla partenza all'arrivo, in ora locale senza fuso come ogni evento. Senza l'ora di partenza non si inventa: la scheda dice che manca, e il modello la chiede.
- Descrizione: tappe con gli orari, distanza e durata, avvisi, link alla pagina del viaggio.
- **Non esce niente.** I calendari esterni si leggono soltanto (feed iCal): `sync_pending` si scrive ma nessuno lo manda. Se un giorno ci sarà una scrittura verso fuori, i viaggi seguiranno la regola di tutti gli eventi.
- Chi decide: come `calendar_create_event`, senza conferma, tranne in una chat isolata. In un task si annulla (`REVERSALS`).

### 7.3 Il messaggio

- Titolo, partenza e arrivo, distanza e durata, tappe con gli orari (sosta chiesta e pausa trovata da Horizon si distinguono), avvisi, crediti delle strade. Solo testo: i nomi dei luoghi li scrivono altri.
- «Apri in Google Maps»: un link con le sole coordinate, che Telegram non apre per l'anteprima. Google accetta 9 tappe intermedie nell'app e 3 nel browser di un telefono ([documentazione](https://developers.google.com/maps/documentation/urls/get-started), letta il 31/12/2026). Oltre 9 restano fuori prima le pause, poi le ultime tappe, e il messaggio le nomina; oltre 3 dice di aprirlo nell'app.
- «Apri il viaggio»: la pagina di Horizon, da `HORIZON_PUBLIC_URL` (vuota = `HORIZON_URL`). Fuori casa si apre solo se quell'indirizzo si raggiunge da lì.
- Va alla chat a cui l'agente scrive per primo (`owner_chat`).

### 7.4 Chi decide che un viaggio esca

Un viaggio è `private`, e Telegram riceve al massimo `internal` senza conferma ([CHANNELS_DESIGN](../channels/CHANNELS_DESIGN.md#3-decisioni), decisione 2).

- **Il pulsante** è la conferma, per quel messaggio: `ChannelHub.send_chosen`, con lo stesso limite di «Mostra qui» (`confirm_up_to`, mai un segreto) e la riga `approved` nell'audit.
- **Il modello** passa dal controllo delle uscite. L'argomento è solo un id, quindi l'etichetta di ciò che esce la dichiara lo strumento (`ToolFlow.sends`) e si unisce a quella della chiamata, anche se la chiamata non ne ha una. Serve il sì di una persona in ogni modalità, `dangerous` compresa; un permesso per la chat vale in quella chat e non dopo contenuto non attendibile.
- **Il revisore** della modalità auto non può approvarlo da solo (classe `data_exit_detected`): non vede il viaggio.
- **La richiesta** dice che cosa uscirebbe, senza nomi né orari: può arrivare anche su Telegram, e la legge il revisore.
- Esce il viaggio com'è quando parte, non com'era quando si è chiesta la conferma.

### 7.5 Scheda

«Metti in calendario» e «Manda sul telefono», accanto a «Apri in Horizon» ([`TripActions.tsx`](../../frontend/src/components/chat/TripActions.tsx)). Al lavoro e a cosa fatta restano raggiungibili con la tastiera (`aria-disabled`); una seconda pressione non fa niente. Fatto: «Apri nel calendario» (prende il fuoco solo se era sul pulsante) e «Inviato». Se il viaggio cambia tornano «Aggiorna il calendario» e «Manda sul telefono». Ciò che manca si legge sotto, in una regione `status`, senza rosso.

### 7.6 Prove

`tests/test_trip_share.py` (route, strumenti, chi decide, log con il server vero), `tests/test_trip_share_text.py` (testi, ore, Google Maps, evento), `TripActions.test.tsx`; casi `trip-*` nella suite `tools` delle valutazioni. Horizon e la Bot API sono finti: con il modello, Telegram e un telefono veri non è ancora provato.
