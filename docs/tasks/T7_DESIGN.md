# T7 — Dai pensieri ai progetti, e il lavoro che passa da una macchina all'altra

**Data:** 24 dicembre 2026. **Stato:** proposta, con decisioni aperte ([sezione 6](#6-decisioni)). Viene dopo T4 e T5 ([T5_DESIGN.md](T5_DESIGN.md)).

## 1. Cosa vuole l'utente

1. Ciò che emerge ogni giorno (in chat, per email, da un microfono) può diventare un progetto. Se lo nota l'agente, si ferma a una **proposta**.
2. Da un progetto si lancia in fretta un agente di programmazione (Claude Code, agy, Grok, OpenCode).
3. Il lavoro passa da una macchina all'altra: lo lascio dal PC, lo continua un agente sul server, lo riprendo dal PC.

## 2. Cosa c'è oggi

Progetti con cartella di file, fasi, piano con dipendenze ed esecuzione dopo l'approvazione (T4a, T4b); lavori esterni in una worktree, con diff, test e pubblicazione del ramo (T5a, T5b). Costruiti e provati il 1° dicembre, **mai usati** da allora.

| Limite | Conseguenza |
| :--- | :--- |
| Il progetto è il primo gradino: non c'è un posto per un'idea | Per un appunto serve creare un progetto, quindi non si appunta |
| Un lavoro parte dalla copia locale del repository, senza `git fetch` | L'agente può lavorare su codice di settimane prima |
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

- **La scheda** è un file Markdown nel repository del progetto (obiettivo, stato, prossimi passi, decisioni, comandi di verifica, trappole): lo stesso formato che le sessioni a mano già scrivono. Il progetto ne tiene il percorso.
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

| # | Domanda | Raccomandazione |
| :--- | :--- | :--- |
| 1 | Cosa si sincronizza: rami e schede con git, una cartella condivisa, o tutto sul server via SSH | Git |
| 2 | Gli agenti sul server possono eseguire comandi | Sì, nell'area protetta |
| 3 | Il server pubblica da solo i rami | Sì, solo `agent/*`; mai il ramo principale |
| 4 | Quali repository | I propri; quelli di lavoro uno per uno, su autorizzazione |
| 5 | OpenCode con quale modello | Quello locale |
| 6 | L'agente può avviare da solo un agente di programmazione | No: propone, l'utente avvia |

## 7. Passi

| Passo | Cosa | Dipende da |
| :--- | :--- | :--- |
| T7.0 | Il lavoro parte dal codice aggiornato, e dice da quale commit | – |
| T7.1 | Schede: progetto collegato, lasciare e riprendere dal PC, rami `agent/*` pubblicati | 1, 3 |
| T7.2 | CLI come configurazione, OpenCode | 5 |
| T7.3 | Appunti e proposte di progetto | Percezione P1 |
| T7.4 | Area protetta con i comandi | 2 |
| T7.5 | Pagina del progetto e Telegram: avviare un agente in due tocchi, stato, eliminare | T7.1 |
