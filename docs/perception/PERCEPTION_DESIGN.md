# Percezione: molti ingressi, un filtro leggero, un modello grande

Deciso dal maintainer il 24/12/2026: l'architettura è ispirata a EXAMEN, un progetto precedente, ma non ne riusa il codice né i servizi. Deve funzionare con **qualunque** ingresso (uno speaker, un orologio, degli occhiali, una telecamera, un sensore) e **solo con modelli locali**. Stato: design.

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
| `kind` | `speech`, `event` (un sensore, una porta), `image`, `reading` (una misura) |
| `text` | Le parole trascritte, o la descrizione dell'evento |
| `data` | I campi strutturati dell'evento |
| `speaker` | `user`, `other`, `unknown`: senza un riconoscimento vero è `unknown` |
| `place` | La stanza del dispositivo, se c'è |
| `media` | Un riferimento temporaneo a un'immagine; mai l'audio |

`POST /v1/observations` (chiave del dispositivo, [DEVICES_DESIGN.md](../channels/DEVICES_DESIGN.md)), fino a 100 alla volta, idempotente sull'`id`.

Ogni osservazione è `private` e **non attendibile**: sono parole di altri. Non è mai un'istruzione, e niente di ciò che contiene fa partire un'azione.

## 3. Regole e filtro

- **Regole**, senza modello: doppioni, testo vuoto, limite per minuto, orari di silenzio della fonte, soglie per le misure.
- **Filtro**: ruolo `gate`, un modello piccolo sempre carico. Risponde con le categorie: `task` (una cosa da fare), `commitment` (una promessa), `person`, `topic` (un argomento da ricordare), `done` (una cosa fatta), `alert` (richiede attenzione), o niente. Ciò che non ha categorie si cancella subito.
- Misura del 24/12/2026, 30 frasi italiane, un modello da 2 miliardi di parametri su una GPU da 2 GB: 14 utili su 15 passate, 14 rumori su 15 scartati, 0,5 s a frase (al massimo 0,8 s). Da rifare su parlato vero.
- Il filtro sbaglia in due modi con costi diversi: una frase inutile che passa costa un po' di modello grande, una utile persa non torna. Nel dubbio passa.

## 4. Episodi ed estrazione

- Le osservazioni passate, con quelle vicine come contesto, si raggruppano per fonte: un silenzio di 5 minuti o 60 osservazioni chiudono l'episodio.
- L'estrazione (modello grande, in background) produce **proposte**: `task`, `calendar_event`, `memory`, `question` (una domanda aperta a cui si può rispondere), `alert`. Ognuna con le parole da cui nasce, la data detta e quella calcolata, e perché. Una proposta senza una citazione che la sostiene si scarta.
- Un episodio non entra nella memoria a lungo termine da solo: ci entra una proposta `memory` accettata.

## 5. Proposte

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

L'audio non si conserva mai: si trascrive e si butta. Il testo che non passa il filtro si cancella subito, quello passato dopo 7 giorni; restano le proposte accettate. Ascoltare altre persone ha regole di legge e di rispetto: `continuous` lo dice quando si accende, e nessuno si identifica dalla voce o dal viso.

## 7. Immagini

Una telecamera non manda video: chi riconosce il movimento o una persona è la telecamera stessa o un rilevatore dedicato. Arriva un `event` con un fotogramma, e il modello con la visione lo guarda solo se una regola lo chiede.

## 8. Fasi

| Fase | Cosa |
| :--- | :--- |
| P1 | Contratto, archivio, regole, filtro, episodi, estrazione, casella Proposte. Fonte: eventi di Home Assistant e testo dal simulatore |
| P2 | Parlato da un dispositivo (`on_request`, poi `scheduled`), riepilogo del giorno |
| P3 | Fotogrammi delle telecamere |

## 9. Verifica

Una suite `gate` in `app/evals` con frasi italiane inventate, comprese quelle ambigue (dubbi, ipotesi, frasi alla radio), e una `extraction` che conta proposte giuste, inventate e perse. Una proposta inventata vale il doppio di una persa.
