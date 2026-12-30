# Login, utenti e ruoli

Stato: fase 1 (login) in uso dal 29/12/2026; fase 2a (ospite) costruita e rivista il 29/12/2026 ([contratto](U3_GUEST_CONTRACT.md)). Le scelte della sezione 8 sono approvate come consigliate. Fase 2b, prima parte (ruoli dalla Web UI, richieste all'amministratore, conversazioni salvate): [contratto](U4_ROLES_CONTRACT.md). Le conversazioni degli altri stanno in un file per utente, quindi `owner_id` (sezione 5) non serve.

## 1. Com'è oggi

- Una chiave sola (`API_SECRET_KEY`) per tutto. `/config.json` la serve a chiunque apra la pagina: chi è in rete è amministratore.
- La stessa chiave cifra le credenziali salvate dalla Web UI (`security/secret_box.py`). Chi l'ha letta e ottiene una copia del database le legge.
- Conversazioni, memoria, calendario, appunti, progetti, automazioni e task non hanno un proprietario.
- I dispositivi hanno già una chiave propria, che vale solo per i loro endpoint. Telegram ha un elenco di utenti ammessi, tutti uguali.

## 2. Tre domande separate

| Domanda | Chi risponde |
| :--- | :--- |
| **Chi sei** | Una sessione (browser), una chiave con nome (script), una chiave di dispositivo, un id Telegram. Tutte portano a un utente |
| **Cosa puoi fare** | Il ruolo dell'utente: un insieme di permessi, modificabile dalla Web UI |
| **Di chi è** | Il proprietario di ogni dato. Un ruolo non dà mai accesso ai dati di un altro |

Regola per tutte e tre: **ciò che non è dichiarato è negato**. Una route nuova senza permesso dichiarato è solo dell'amministratore, un tool nuovo non è in nessun ruolo, una riga senza proprietario è dell'amministratore.

## 3. Fase 1: il login

**Attivazione.** Finché non esiste un utente, l'app funziona come oggi e in Impostazioni c'è «Crea il tuo accesso». Creato il primo utente, che è l'amministratore, il login vale per tutti da subito. Nessuno resta fuori per un aggiornamento.

**Dopo l'attivazione:**
- `API_SECRET_KEY` non apre più niente: resta solo la chiave di cifratura. `/config.json` non la serve più. Il contenitore del frontend la riceve ancora, perché prima dell'attivazione serve.
- `LOGIN_REQUIRED=1` nel `.env` fissa la regola fuori dai dati: senza, un `users.db` perso o ripristinato da una copia vecchia riaprirebbe tutto con la chiave di prima.
- Gli script usano **chiavi con nome**, create e revocate dalle impostazioni, mostrate una volta e salvate come impronta.
- Dispositivi, webhook delle automazioni e `GET /v1/health` restano come sono.

**Sessione.** Un cookie `HttpOnly`, `SameSite=Strict`, `Secure` quando la pagina è in https. Il valore è casuale (256 bit), nel database c'è solo l'impronta. Dura 30 giorni dall'ultimo uso, 90 in tutto. Le impostazioni elencano le sessioni aperte, con «Esci» per una o per tutte. Cambiare la password chiude le altre e rinnova questa. Uno stream o una chiamata aperti si fermano entro pochi secondi da quando la sessione, o la chiave, viene chiusa.

**Password.** `scrypt` della libreria standard, con sale per utente e parametri salvati nella riga. Almeno 10 caratteri, nessun'altra regola. Dopo 5 errori sullo stesso nome si aspetta (30 s, poi il doppio, fino a 15 minuti); un nome che non esiste costa lo stesso tempo e dà la stessa risposta. Un browser da cui si è già entrati (un secondo cookie, che da solo non fa entrare) e una sessione aperta hanno un conto loro: chi sbaglia apposta sul nome del proprietario non chiude fuori lui. Più di sei password da controllare insieme: si risponde subito di riprovare.

**Richieste da altri siti.** Ogni richiesta che cambia qualcosa, e ogni WebSocket, con il cookie deve avere un `Origin` uguale all'indirizzo della pagina o tra le origini configurate.

**Emergenza.** Chi può entrare nel contenitore può rimettere una password con `python -m app.users reset <nome>`, che chiude tutte le sessioni e revoca le chiavi; `create <nome>` crea il primo utente quando non ce n'è nessuno. Nessuna domanda segreta e nessuna email.

**Dopo: l'identità unica.** Un utente ha una o più identità (`local`, poi `oidc`): Pocket ID, se si installa, diventa un altro modo di entrare nello stesso utente, e i suoi gruppi possono assegnare il ruolo. L'accesso locale resta per le emergenze.

## 4. Fase 2: i ruoli

Un ruolo è una scheda con questi campi. L'amministratore ne crea quanti vuole, anche copiandone uno.

| Campo | Esempi |
| :--- | :--- |
| **Tool** | Per tool o per server MCP: libero, chiede all'utente, chiede all'amministratore, assente |
| **Argomenti fissi** | Un tool può valere solo con un valore legato all'utente: «dai un oggetto» solo al proprio nome Minecraft |
| **Modalità** | Chat, ricerca, azione, piano; chiamata vocale; task in background |
| **Modelli** | Quali; se può usare quelli a pagamento e con che tetto al giorno |
| **Quote** | Turni al giorno, durata di un turno, una richiesta alla volta, file caricati |
| **Precedenza** | Chi passa prima quando il modello locale è occupato |
| **Casa** | Quali cose e fino a che livello. Le cose protette restano dell'amministratore |
| **Conversazioni** | Per quanto si tengono; se l'utente può cancellarle |
| **Memoria personale** | No, oppure propria (fase 3) |
| **Pagine** | Quali sezioni dell'app si vedono |
| **Scadenza** | Un accesso può finire a una data |

**Ruoli pronti:**

| Ruolo | Per chi | Cosa può |
| :--- | :--- | :--- |
| **Amministratore** | Il proprietario | Tutto |
| **Famiglia** | Chi vive in casa | Conversazione, ricerca web, voce, luci e TV, download di film (con conferma dell'amministratore, se vuole). Memoria e calendario propri dalla fase 3 |
| **Giocatore** | I giocatori del server Minecraft | Conversazione breve e i tool di Minecraft su sé stesso: oggetti da un elenco con quantità massima, stato del server, regole |
| **Ospite** | Dimostrazione | Conversazione e ricerca web con quota bassa, niente file, conversazioni cancellate dopo un giorno, accesso che scade |
| **Energia** | Chi guarda i consumi | Solo lettura dei consumi, senza conversazione. Serve al futuro servizio per l'energia |

**Dove si applica.** In quattro punti, tutti nel codice e mai nel prompt:
1. **Route:** ogni route dichiara il permesso. Un test elenca le route e fallisce se una non lo dichiara.
2. **Catalogo dei tool:** il modello vede solo i tool del ruolo.
3. **Esecuzione del tool:** il ruolo si controlla di nuovo, con gli argomenti veri. Un nome inventato o rimasto nella conversazione non passa.
4. **Scelta del modello e coda.**

**Chi approva.** Un utente approva solo ciò che il ruolo gli lascia approvare. Per il resto la richiesta arriva all'amministratore, nella pagina Automazioni e su Telegram, con il nome di chi chiede.

**Un ruolo restringe e basta.** Le regole di oggi (uscite di dati, revisore, livelli della casa, comandi bloccati) valgono prima e per tutti.

## 5. Fase 2: di chi sono i dati

- **Conversazioni:** un proprietario per conversazione (`thread_metadata.owner_id`). Ogni route con `{thread_id}` lo controlla, e per chi non è il proprietario la conversazione non esiste (404). Vale anche per task, richieste di conferma, file caricati, immagini e audio, che appartengono alla conversazione.
- **L'amministratore non legge le conversazioni degli altri** dalla Web UI. Vede quante sono, quota e tool usati. Chi amministra la macchina può comunque leggere il database: la pagina di accesso lo dice.
- **I lavori in background che leggono tutte le conversazioni** (memoria, episodi, profilo, procedure, proposte, ricerca nelle conversazioni) considerano solo quelle dell'amministratore. Senza questa regola le parole di un ospite entrerebbero nella memoria del proprietario, e da lì nelle sue conversazioni.
- **Dati di oggi:** diventano tutti dell'amministratore.

## 6. Fase 3: memoria, calendario e appunti di altri utenti

Due strade:

| | Colonna `owner_id` in ogni tabella | Una cartella di dati per utente |
| :--- | :--- | :--- |
| Una query che dimentica il filtro | Mostra i dati di un altro | Non trova niente |
| Modifiche | Circa 40 tabelle e ogni query | Il punto in cui si apre un database |
| Dati condivisi (calendario di casa) | Naturali | Vanno previsti a parte |
| Esportare o cancellare un utente | Una query per tabella | Una cartella |

Consiglio la seconda: l'errore tipico diventa «non trovo» invece di «ho letto i dati di un altro». I dati condivisi restano in uno spazio comune dichiarato, a cui un ruolo dà accesso.

Finché la fase 3 non c'è, gli altri ruoli non hanno i tool di memoria, calendario, appunti e progetti.

## 7. Rischi da coprire con test

- **Permessi vecchi in una conversazione aperta:** ruolo e sessione si rileggono a ogni turno e a ogni tool, non solo all'inizio. Lo stesso vale per una chiamata vocale.
- **Automazioni e task:** girano con i permessi di chi li ha creati, riletti all'avvio.
- **Testo di altri utenti:** ciò che scrive un ospite è «non attendibile» quando arriva all'amministratore (una richiesta di conferma, per esempio).
- **Minecraft:** un tool che manda testo libero in chat può mandare anche comandi. I giocatori ricevono tool con argomenti chiusi, mai quello.
- **Un solo modello locale:** un ospite non deve far aspettare il proprietario. Precedenza e quota servono dal primo giorno in cui esiste un secondo utente.

## 8. Scelte dell'utente

| # | Scelta | Consiglio |
| :--- | :--- | :--- |
| 1 | L'amministratore vede le conversazioni degli altri? | No, solo i conteggi. Per l'ospite dimostrativo si può attivare, detto chiaramente nella pagina |
| 2 | Chi approva le azioni dei ruoli intermedi? | L'utente per ciò che riguarda solo lui, l'amministratore per il resto |
| 3 | Gli ospiti usano modelli a pagamento? | No |
| 4 | Accesso da fuori casa per gli altri utenti | No finché le fasi 1 e 2 non sono provate; poi solo in https |
| 5 | Dati degli altri utenti | Una cartella per utente (fase 3) |

## 9. Ordine

| Fase | Cosa | Finita quando |
| :--- | :--- | :--- |
| 1 | Login, sessioni, chiavi con nome, un amministratore | Senza accesso nessuna route risponde, tranne quelle elencate; revisione di sicurezza indipendente |
| 2a | Proprietario delle conversazioni, permessi dichiarati sulle route, ruolo Ospite | Un ospite non legge, non trova e non altera niente dell'amministratore |
| 2b | Editor dei ruoli, conferme all'amministratore, quote e precedenza, Telegram e dispositivi legati a un utente | Un ruolo nuovo si crea senza toccare il codice |
| 2c | Tool Minecraft con argomenti legati al giocatore | Un giocatore non può agire su un altro |
| 3 | Dati personali per gli altri utenti | Due utenti con memoria propria |
| 4 | Pocket ID come secondo modo di entrare | Disattivare un utente lì gli chiude l'accesso qui |

## 10. Revisione della fase 1 (28/12/2026)

Una revisione indipendente non ha trovato un modo di entrare. Ha provato otto difetti, corretti e coperti da test:

| Difetto | Correzione |
| :--- | :--- |
| Cento login insieme fermavano tutta l'app | Due calcoli alla volta, quattro in attesa, gli altri riprovano |
| Chiunque in rete poteva tenere fuori il proprietario sbagliando la sua password | Conto separato per i browser conosciuti e per le sessioni; una password nuova riparte da zero |
| Un `users.db` perso riapriva tutto | `LOGIN_REQUIRED` |
| Dopo un furto, le chiavi e una copia del cookie sopravvivevano al cambio di password | Cookie rinnovato, chiavi revocabili; `reset` le revoca sempre |
| Uno stream aperto continuava dopo la chiusura della sessione | Si ricontrolla ogni 5 secondi |
| Molti nomi inventati azzeravano l'attesa | Chi aspetta non si dimentica |
| Un corpo enorme si leggeva prima del controllo di accesso | Limite di 64 MB |
| Elenco delle API visibile, app incorniciabile da altri servizi | Spento fuori dallo sviluppo; `frame-ancestors 'self'` |

Resta: `GET /v1/models/events` non si ferma alla chiusura della sessione. Dice solo i nomi dei modelli e il loro stato.

## 11. Revisione della fase 2a (29/12/2026)

Una revisione indipendente non ha trovato un modo per arrivare a una route, a un tool o alla memoria dell'amministratore. Ha provato, eseguendoli, questi difetti. Sono corretti, ognuno con un test che fallisce senza la correzione:

| Difetto | Correzione |
| :--- | :--- |
| Una pagina trovata da una ricerca poteva far leggere un servizio di casa: il nome si risolveva una volta per il controllo e un'altra per la connessione, e gli indirizzi di Tailscale contavano come pubblici. **Valeva già prima, per tutti** | Una connessione verso il web risolve il nome una volta e si collega solo a indirizzi di Internet (`search_security.connect_public`), anche a ogni reindirizzamento e in `http_get` |
| Le chiamate interne di una ricerca (giudice, riparazione) non si fermavano: l'amministratore aspettava fino a 10 s | Si interrompono come la risposta |
| Le automazioni aspettavano un ospite | Qualunque chiamata al modello di casa che non sia di un ospite lo ferma |
| Se `/auth/me` non rispondeva subito dopo il login di un ospite, sotto restava visibile l'app dell'amministratore | Si toglie quando entra un altro o non si sa chi |
| Un ospite entrato da un browser dell'amministratore gli toglieva la protezione dai tentativi sbagliati | Quel cookie non si dà agli ospiti |
| Il nome di un tool inventato dal modello restava nell'audit, forse con parole dell'ospite | Si scrive un nome fisso |
| L'amministratore poteva seguire dal vivo il turno di un ospite | 404 |

Restano: i registri del motore di ricerca di casa hanno le ricerche degli ospiti; una chiamata senza streaming già partita finisce sul server del modello; un corpo di richiesta si legge prima del controllo di accesso (limite 64 MB).
