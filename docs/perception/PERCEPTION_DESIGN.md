# Percezione: molti ingressi, un filtro leggero, un modello grande

Deciso dal maintainer il 24/12/2026: l'architettura è ispirata a EXAMEN, un progetto precedente, ma non ne riusa il codice né i servizi. Deve funzionare con **qualunque** ingresso (uno speaker, un orologio, degli occhiali, una telecamera, un sensore) e **solo con modelli locali**. Stato: la fase P1 è costruita nel backend (sezioni 10-13). Nella Web UI ci sono la pagina «Proposte» (`/proposte`, con il numero di quelle in attesa sulla navigazione) e la scheda «Ascolto e sensori» delle impostazioni. Non ci sono ancora il riepilogo del giorno, le notifiche, l'adattatore di Home Assistant e l'uso dei fotogrammi.

## 1. Il percorso

```
fonte → osservazione → regole → filtro → episodio → estrazione → Proposte → azione approvata
        (contratto)    (gratis)  (modello   (raggruppa) (modello    (l'utente    (i tool
                                 piccolo)               grande)     decide)      di sempre)
```

Ogni passo scarta. Il modello grande lavora solo su ciò che è passato, a episodio chiuso, e quando nessuno sta aspettando una risposta (`tasks.gate`).

## 2. L'osservazione

È il contratto: una fonte nuova scrive solo un adattatore che la produce.

| Campo | Cosa |
| :--- | :--- |
| `id`, `source_id`, `at`, `until` | Chi e quando |
| `kind` | `speech`, `event` (un sensore, una porta), `image`, `reading` (una misura), `message` (un'email: [MAIL_CONTRACT.md](MAIL_CONTRACT.md)) |
| `text` | Le parole trascritte, o la descrizione dell'evento |
| `data` | I campi strutturati dell'evento |
| `speaker` | `user`, `other`, `unknown`: senza un riconoscimento vero è `unknown` |
| `place` | La stanza del dispositivo, se c'è |
| `media` | Un riferimento temporaneo a un'immagine; mai l'audio |
| `requested` | Il dispositivo ha sentito il tasto o la parola di attivazione; predefinito no |

`at` e `until` stanno intorno all'ora del server: al più 7 giorni indietro e 5 minuti avanti, e `until` al più 24 ore dopo `at`. Un'osservazione fuori dalla finestra non entra, le altre del gruppo sì; il server le porta in UTC.

`POST /v1/observations`, fino a 100 alla volta. L'`id` vale dentro la sua fonte: l'invio è idempotente sulla coppia `source_id` e `id`, e due fonti possono usare lo stesso. Oggi chiede la chiave dell'API; le chiavi dei dispositivi ([DEVICES_DESIGN.md](../channels/DEVICES_DESIGN.md)) si accetteranno nello stesso punto (`observation_sender`).

Ogni osservazione è `private` e **non attendibile**: sono parole di altri. Non è mai un'istruzione, e niente di ciò che contiene fa partire un'azione.

## 3. Regole e filtro

- **Regole**, senza modello: doppioni, testo vuoto, limite per minuto, orari di silenzio della fonte, modalità di ascolto (sezione 6), soglie per le misure.
- **Filtro**: ruolo `gate`, il modello grande locale (predefinito) o uno piccolo: la scelta e le misure sono nella sezione 9. Risponde con le categorie: `task` (una cosa da fare), `commitment` (una promessa), `person`, `topic` (un argomento da ricordare), `done` (una cosa fatta), `alert` (richiede attenzione), o niente. Ciò che non ha categorie si cancella subito.
- Il filtro sbaglia in due modi con costi diversi: una frase inutile che passa costa un po' di modello grande, una utile persa non torna. Nel dubbio passa.

## 4. Episodi ed estrazione

- Le osservazioni passate, con quelle vicine come contesto, si raggruppano per fonte: un silenzio di 5 minuti o 60 osservazioni chiudono l'episodio.
- L'estrazione (modello grande, in background) produce **proposte**: `task`, `calendar_event`, `memory`, `note` (un'idea o un'informazione su cui tornare: un appunto), `question` (una domanda aperta a cui si può rispondere), `alert`. Ognuna con le parole da cui nasce, la data detta e quella calcolata, e perché. Una proposta senza una citazione che la sostiene si scarta.
- Un episodio non entra nella memoria a lungo termine da solo: ci entra una proposta `memory` accettata.

## 5. Proposte

- Le proposte di tipo `project` non vengono dall'ascolto: nascono dagli appunti ([T7_3_CONTRACT](../tasks/T7_3_CONTRACT.md)) e stanno nella stessa casella.
- Una proposta in attesa non sparisce in silenzio: resta 30 giorni. Dopo i giorni di conservazione perde le parole citate (restano titolo, dettagli, motivo e data). Ogni proposta dice quando scade (`expires_at`).
- Una casella nella Web UI, e un riepilogo al giorno sul canale scelto. Si accetta, si modifica o si scarta; accettare esegue il tool normale, con le sue conferme.
- **Interrompere è l'eccezione**: solo `alert`, con orari di silenzio e un massimo al giorno (predefinito 3).
- Accettate e scartate sono la misura di quanto serve, per fonte e per tipo.

## 6. Quando ascolta

Ogni fonte ha una modalità, scelta dall'utente:

| Modalità | Cosa manda |
| :--- | :--- |
| `on_request` (predefinita) | Solo ciò che segue un tasto o la parola di attivazione |
| `scheduled` | In certi orari (una lezione, una riunione) |
| `continuous` | Sempre, con una pausa evidente sul dispositivo e nella Web UI |

Il server impone ciò che può, e solo per il parlato (`speech`):

- `on_request`: passa solo un'osservazione con `requested: true`;
- `scheduled`: la fonte ha i suoi orari (`scheduled_hours`, `HH:MM-HH:MM`, ora di Roma). Dentro gli orari passa tutto; fuori, solo ciò che è `requested`. Senza orari vale come `on_request`;
- `continuous`: passa tutto.

Ciò che non passa non si salva: si conta (`mode_discarded`). Gli orari di silenzio valgono prima della modalità, anche per ciò che è `requested`.

L'audio non si conserva mai: si trascrive e si butta. Il testo che non passa il filtro si cancella subito, quello passato dopo 7 giorni; restano le proposte accettate, e quelle in attesa per 30 giorni senza le parole citate. Ascoltare altre persone ha regole di legge e di rispetto: `continuous` lo dice quando si accende, e nessuno si identifica dalla voce o dal viso.

## 7. Immagini

Una telecamera non manda video: chi riconosce il movimento o una persona è la telecamera stessa o un rilevatore dedicato. Arriva un `event` con un fotogramma, e il modello con la visione lo guarda solo se una regola lo chiede.

## 8. Fasi

| Fase | Cosa |
| :--- | :--- |
| P1 | Contratto, archivio, regole, filtro, episodi, estrazione, casella Proposte. Fonte: eventi di Home Assistant e testo dal simulatore |
| P2 | Parlato da un dispositivo (`on_request`, poi `scheduled`), riepilogo del giorno |
| P3 | Fotogrammi delle telecamere |

## 9. Verifica

Una suite `gate` in `app/evals` con frasi italiane inventate, comprese quelle ambigue (dubbi, ipotesi, frasi alla radio), e una `extraction` che conta proposte giuste, inventate e perse. Una proposta inventata vale il doppio di una persa. La suite `suggest` misura la ricerca dei progetti negli appunti: un gruppo sbagliato vale il doppio di uno mancato.

Ogni suite ha casi di sviluppo e casi tenuti da parte (`split: "held_out"`), riportati separati: `gate` 43 + 30, `extraction` 24 + 12, `suggest` 16 + 9. Sui tenuti da parte non si aggiustano i prompt. Nel `gate`, `noise` è la quota di tutti i casi in cui passa del rumore, `noise_rate` la quota dei soli casi di rumore.

Misura del 24/12/2026 del `gate`, sui 73 casi: con il modello grande locale nessuna frase utile persa, passa il 15% del rumore, 0,2 s a chiamata; con uno da 2 miliardi di parametri nessuna persa, ma passa l'85% del rumore. Nove varianti del prompt hanno tolto rumore a quello piccolo solo perdendo anche frasi utili: il prompt è rimasto. Il filtro usa quindi il modello grande (il predefinito); quello piccolo ha senso solo se il grande è troppo occupato. Da rifare su parlato vero.

Misura del 24/12/2026 di `extraction` con il modello grande locale: 36 su 36, nessuna inventata, nessuna persa (l'ultima correzione del prompt è stata fatta sui casi di sviluppo).

Misura del 24/12/2026 di `suggest` con il modello grande locale: sviluppo 15 su 16, nessun gruppo sbagliato e uno mancato; tenuti da parte 6 su 9, un gruppo sbagliato (incompleto) e tre mancati.

## 10. Cosa è costruito

Il pacchetto è `backend/app/perception/`. Ogni passo è un modulo con funzioni semplici, e nessuno sa da quale fonte arriva un'osservazione: `source_id` è solo una chiave per raggruppare.

| Modulo | Cosa fa |
| :--- | :--- |
| `contract` | L'osservazione, con limiti stretti: testo fino a 2000 caratteri, `data` fino a 20 valori semplici, campi sconosciuti rifiutati |
| `limits` | Che cosa si accetta di ciò che arriva: la finestra sull'ora e le quantità |
| `store` | L'archivio `perception.db` |
| `rules` | Le regole senza modello |
| `model` | La chiamata al modello: privata, non attendibile, locale, di fondo |
| `gate` | Il filtro |
| `episodes` | Il raggruppamento |
| `extraction` | Il modello grande e il controllo delle proposte |
| `proposals` | Unione dei doppioni, accettare, scartare |
| `pipeline` | La fila dei passi, la conservazione, il lavoratore |
| `sources`, `config` | Le fonti e le impostazioni |

Il lavoratore fa anche la ricerca dei progetti negli appunti (`app/notes/suggest.py`): è l'ultimo passo, gira anche a percezione spenta, usa la stessa chiamata al modello (ruolo `suggest`) e come l'estrazione aspetta i turni in corso.

### Regole

Nell'ordine: fonte spenta, osservazione vuota, doppione (stesso contenuto dalla stessa fonte entro 10 secondi), orari di silenzio della fonte, modalità di ascolto, più di 30 osservazioni al minuto per fonte, soglie delle misure.

Una misura è una `reading` con `data.value` numerico; il nome è `data.name`. Senza soglie passa quando il valore cambia. Con `min` e `max` passa quando esce dall'intervallo o ci rientra. Con `change` passa anche quando si allontana di tanto dall'ultimo valore passato.

### Quanto si accetta

Contano le osservazioni con un id mai ricevuto dalla sua fonte e l'ora nella finestra. Oltre un limite il gruppo si rifiuta intero e non se ne salva nulla.

| Limite | Valore | Oltre |
| :--- | :--- | :--- |
| Al minuto, sull'ora di arrivo, per dispositivo | 60 | 429 `too_many_observations`, con `Retry-After` |
| Al minuto per la chiave dell'API, un mittente solo | 600 | come sopra |
| Fonti di un dispositivo (`<id>` e `<id>:<nome>`) | 16 | 409 `too_many_sources` |
| Righe in attesa del filtro, in tutto | 2000 | 503 `queue_full` |

Il conto del minuto sta in memoria: un riavvio lo azzera. Un gruppo di un dispositivo con più di 60 osservazioni nuove non passa mai: va diviso.

### Modelli

- Ruoli `gate`, `extract` e `suggest`, ciascuno con il suo modello (impostazioni, sezione `models`). Senza, vale il modello predefinito del provider.
- Il provider è sempre quello di ripiego, cioè quello locale. Il predefinito non si usa: può essere un cloud. Se il locale manca o non può ricevere dati `private`, nessun altro riceve il testo.
- Locale lo dice l'indirizzo del server, non il tipo del provider: loopback, IP privato o link-local, IP di Tailscale (100.64.0.0/10), nome senza punti, o nome che finisce in `.local`, `.lan`, `.internal`, `.home.arpa`. Il nome non si risolve: un dominio pubblico si rifiuta (`NoLocalModel`) anche se in casa porta a un indirizzo privato; nel provider va messo l'indirizzo o un nome locale.
- Le chiamate hanno la precedenza più bassa (`app/tasks/gate.py`, classe di fondo): aspettano le conversazioni e i task. L'estrazione aspetta anche i turni in corso, al massimo 3 minuti.
- Il filtro vede le 3 osservazioni precedenti della stessa fonte, degli ultimi 5 minuti, anche scartate. Stanno solo in memoria.
- `event` e `reading` non passano dal modello.
- Se la chiamata non riesce o la risposta non è valida, l'osservazione passa e il contatore `gate_failed` sale.
- Un'osservazione che non si riesce a lavorare per un altro errore (non del modello, della rete, del disco o dell'archivio) si mette da parte (`failed`, contatore `observations_failed`) e il lavoro continua con le altre.

### Episodi ed estrazione

- Un episodio si chiude per 5 minuti di silenzio, 60 osservazioni o 16 000 caratteri, e allo spegnimento. All'avvio si chiudono quelli rimasti aperti.
- Si estrae un episodio alla volta. Una risposta non valida si riprova dopo 5 minuti, per 3 volte; poi l'episodio resta `failed`. Un modello spento non consuma tentativi. Con ogni altro errore (non della rete, del disco o dell'archivio) l'episodio si mette subito da parte (`failed`).
- Una proposta vale solo se la citazione sta in una sola osservazione dell'episodio.
- La data si calcola rispetto all'ora dell'osservazione, ora di Roma.
- Un doppione di una proposta in attesa (stesso tipo, date compatibili, stesso titolo o indicato dal modello) si unisce a lei.

### Accettare

| Tipo | Cosa succede |
| :--- | :--- |
| `calendar_event` | Si crea l'evento. Serve la data: senza, l'API la chiede |
| `memory` | Si salva un fatto `private`. Resta "non attendibile" se l'utente non ne ha riscritto il testo |
| `note` | Si crea un appunto `private` e non attendibile |
| `project` | Si crea il progetto, o si aggiungono gli appunti al suo `notes.md`; serve `allow_exit` se l'etichetta è sopra `internal` |
| `task`, `question` | Parte una conversazione con la proposta come primo messaggio, privata e segnata come testo di altri |
| `alert` | Se ne prende atto |

`interrupt` è vero per un `alert` nato fuori dagli orari di silenzio e sotto il massimo del giorno. Oggi nulla lo usa per inviare.

## 11. Tabelle e conservazione

| Tabella | Cosa | Quanto resta |
| :--- | :--- | :--- |
| `observations` | In attesa del filtro, passate o messe da parte (`failed`) | Scartata dal filtro: subito. Il resto: i giorni di conservazione |
| `seen` | Fonte, id e impronta, senza testo | I giorni di conservazione |
| `episodes` | `open`, `closed`, `done`, `failed` | I giorni di conservazione |
| `proposals` | `pending`, `accepting`, `accepted`, `dismissed` | Accettate: sempre. Scartate: i giorni di conservazione. In attesa: 30 giorni, senza citazione dopo quelli di conservazione |
| `proposal_notes` | Di una proposta `project`: gli appunti, il progetto a cui si aggiungono, l'etichetta | Quanto la proposta |
| `sources` | Modalità, orari, silenzio, soglie | Sempre |
| `readings` | Ultimo valore di ogni misura | Sempre |
| `counts`, `state` | Numeri per giorno e ultimo errore (solo il tipo) | Sempre |

Il testo cancellato viene sovrascritto (`secure_delete`). Nessun testo di un'osservazione va nei log: nemmeno quando il server del modello risponde con un errore che lo ripete (di quella risposta restano stato HTTP e tipo dell'errore). La pulizia gira ogni 10 minuti, anche a percezione spenta.

## 12. Impostazioni

Sezione `perception` (`GET/PATCH /v1/settings/perception`), con le variabili `PERCEPTION_*`.

| Campo | Predefinito | Cosa |
| :--- | :--- | :--- |
| `enabled` | no | Spenta: `POST /v1/observations` risponde 409 `perception_disabled` e nulla gira |
| `retention_days` | 7 | Da 1 a 90 |
| `alerts_per_day` | 3 | Da 0 a 20 |
| `quiet_hours` | `22:00-07:00` | Quando un avviso non interrompe (ora di Roma) |

## 13. API

| Route | Cosa |
| :--- | :--- |
| `POST /v1/observations` | `{"observations": [...]}`; risponde 202 con `received`, `queued`, `discarded`, `duplicates`, `out_of_time` (con un'ora fuori dalla finestra). Oltre i limiti di quantità 429, 409 o 503 (sezione 10). Con la chiave dell'API, o con quella di un dispositivo (`Authorization: Bearer`): allora `source_id` è il suo id o `<id>:<nome>`, altrimenti 403 `foreign_source`; senza `place` vale la sua stanza |
| `GET /v1/proposals?status=&limit=&offset=` | `{"proposals": [...], "total": n}`, dalla più recente |
| `POST /v1/proposals/{id}/accept` | Corpo facoltativo `title`, `details`, `date`, `allow_exit`; risponde `{"proposal": ..., "already": bool}` |
| `POST /v1/proposals/{id}/dismiss` | `{"proposal": ...}`; 409 se già accettata |
| `GET /v1/perception/sources` | `{"sources": [...]}`; una fonte compare al primo invio |
| `PATCH /v1/perception/sources/{source_id}` | `mode`, `enabled`, `quiet_hours`, `scheduled_hours`, `thresholds` (sostituisce tutte) |
| `GET /v1/perception/status` | Impostazioni, conteggi totali e di oggi, ciò che aspetta, ultimo errore |

Ogni proposta ha anche `expires_at` (ora UTC; nullo per le accettate). Una di tipo `project` ha in più `notes` (`[{"id", "text"}]`) e `project` (`{"slug", "title"}`, o nullo per un progetto nuovo).
