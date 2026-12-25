# T7 — Dai pensieri ai progetti, e il lavoro che passa da una macchina all'altra

**Data:** 24 dicembre 2026. **Stato:** approvato il 25 dicembre 2026 ([sezione 6](#6-decisioni)); costruito lo stesso giorno; mancano OpenCode sul server e i pulsanti di Telegram provati da un telefono. Viene dopo T4 e T5 ([T5_DESIGN.md](T5_DESIGN.md)).

## 1. Cosa vuole l'utente

1. Ciò che emerge ogni giorno (in chat, per email, da un microfono) può diventare un progetto. Se lo nota l'agente, si ferma a una **proposta**.
2. Da un progetto si lancia in fretta un agente di programmazione (Claude Code, agy, Grok, OpenCode).
3. Il lavoro passa da una macchina all'altra: lo lascio dal PC, lo continua un agente sul server, lo riprendo dal PC.

## 2. Cosa c'è oggi

Progetti con cartella di file, fasi, piano con dipendenze ed esecuzione dopo l'approvazione (T4a, T4b); lavori esterni in una worktree, con diff, test e pubblicazione del ramo (T5a, T5b). Costruiti e provati il 1° dicembre, **mai usati** da allora.

| Limite | Conseguenza |
| :--- | :--- |
| Gli agenti esterni modificano file e basta: nessun comando | Non provano ciò che scrivono; i test li lancia il runner alla fine, una volta |
| Il risultato resta sulla macchina del runner finché non si preme «Pubblica» | Dal PC non si vede e non si riprende |
| Nessuno stato condiviso con le sessioni a mano | Le schede di `/handoff` e i progetti dell'agente non si conoscono |
| Le CLI sono tre, scritte nel codice | Aggiungerne una vuol dire cambiare backend, runner e interfaccia |
| Un progetto non si elimina; da Telegram non se ne sa niente | |

## 3. I gradini

```
appunto ──► proposta ──► progetto ──► lavoro ──► ramo pubblicato ──► unione (l'utente)
```

- **Appunto** (`note`): una frase, dove è nata, l'etichetta. Si crea in un colpo da chat, Telegram, voce o Web UI («segnatelo»). Non chiede niente.
- **Proposta** (`project`, nella casella Proposte di [PERCEPTION_DESIGN](../perception/PERCEPTION_DESIGN.md)): la fa l'agente quando più appunti, email o episodi parlano della stessa cosa. Dice da cosa nasce. Si accetta (nuovo progetto, o aggiunta a uno che c'è) o si scarta.
- **Progetto**: come oggi, più il collegamento a una **scheda di lavoro**.

## 4. Il passaggio di consegne

La cosa che si passa è **un ramo git e una scheda**, non una sessione: vale per ogni CLI e per una persona.

- **La scheda** è un file Markdown nella cartella del progetto, nel repository dei progetti (obiettivo, stato, prossimi passi, decisioni, comandi di verifica, trappole). Non sta nel repository di codice, che può essere pubblico.
- **Lasciare** (dal PC): si salva il lavoro a metà in un ramo `wip/<macchina>/<tema>`, si aggiorna la scheda, si pubblica. L'agente vede il progetto «pronto da continuare».
- **Continuare** (dal server): il lavoro parte da quel ramo aggiornato; il brief è la scheda più la richiesta. Alla fine l'agente esterno aggiorna la scheda, e il runner pubblica `agent/<id>`.
- **Riprendere** (dal PC): la scheda dice cosa è stato fatto e su quale ramo; si continua da lì.
- **Due mani sullo stesso lavoro:** la scheda dice chi lo tiene, da quando e su quale macchina. Un secondo avvio avvisa.

La sessione della CLI resta un di più: se è ancora sul server, si può riaprire là con il suo id.

## 5. Gli agenti di programmazione

- **Una CLI è una voce di configurazione del runner**: comando, come si riprende, cosa sa fare (comandi, sessioni), etichetta massima. Backend e interfaccia leggono l'elenco dal runner.
- **Comandi.** Dentro un'area protetta per ogni lavoro: solo la worktree in scrittura, nessuna credenziale oltre al login della CLI, rete limitata al servizio del modello e ai registri dei pacchetti, niente rete di casa. Il push lo fa il runner, da fuori.
- **OpenCode** può usare un modello locale: costa zero e può ricevere dati `private`.

## 6. Decisioni

Prese dall'utente il 25 dicembre 2026.

| # | Domanda | Decisione |
| :--- | :--- | :--- |
| 1 | Cosa si sincronizza: rami e schede con git, una cartella condivisa, o tutto sul server via SSH | Git: rami e schede |
| 2 | Gli agenti sul server possono eseguire comandi | Sì, nell'area protetta |
| 3 | Il server pubblica da solo i rami | Solo `agent/*`, e solo quando l'utente autorizza; da solo nei repository approvati |
| 4 | Quali repository | Quando l'utente autorizza, tranne un elenco di repository approvati; sempre e solo su altri rami |
| 5 | OpenCode con quale modello | Quello locale, con un profilo da 128K o 256K |
| 6 | L'agente può avviare da solo un agente di programmazione | No, solo proposte. Più avanti si valuta se permetterlo a OpenCode locale, a certe condizioni |
| 7 | Quale casella di posta leggere | Quelle vere arrivano dopo; il supporto deve essere pronto ([MAIL_CONTRACT](../perception/MAIL_CONTRACT.md)) |

## 7. Passi

| Passo | Cosa | Dipende da |
| :--- | :--- | :--- |
| T7.0 | Fatto: il lavoro parte dal codice aggiornato, e dice da quale commit ([T5A 1.1](T5A_CONTRACT.md)) | – |
| T7.1 | Fatto: schede, progetto collegato, lasciare e riprendere dal PC, rami `agent/*` pubblicati ([contratto](T7_1_CONTRACT.md)) | 1, 3 |
| T7.2 | Fatto: CLI come configurazione, OpenCode (stesso contratto); OpenCode provato con il modello vero dal PC, non dal server | 5 |
| T7.3 | Fatto: appunti e proposte di progetto ([contratto](T7_3_CONTRACT.md)) | Percezione P1 |
| T7.4 | Fatto: area protetta con i comandi ([contratto](T7_4_CONTRACT.md)) | 2 |
| T7.5 | Fatto: pagina del progetto e Telegram: avviare un agente in due tocchi, stato, eliminare (contratto di T7.1) | T7.1 |
