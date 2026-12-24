# L'identità dell'assistente

Deciso dal maintainer il 24/12/2026: l'agente è un assistente generale, da usare per ogni cosa; l'homelab è uno dei suoi argomenti. Il nome del repository resta `homelab-agent` per ora (un cambio di nome verrà dopo).

## 1. Il problema

Il progetto è nato per gestire un homelab, e i prompt lo dicevano: «You are the Homelab AI Management Agent», la specifica delle automazioni e i loro modelli in **ogni** risposta. Il modello leggeva l'argomento nel prompt e lo portava nelle risposte.

Misura del 24/12/2026: 13 domande che non c'entrano («Consigliami un progetto per il weekend», «Come posso organizzare meglio la mia settimana?»), due volte l'una, modello locale, nessuna memoria. Risposte che nominano homelab, Proxmox o le automazioni predefinite:

| Prompt | Prima | Dopo |
| :--- | ---: | ---: |
| Chat | 14 su 26 | 0 su 26 |
| Ask e act | 8 su 26 | 0 su 26 |
| Ask, con quattro tool dell'homelab nel catalogo | – | 3 su 26, di cui 2 a «Spiegami cos'è un container» |

Un riferimento all'homelab resta giusto quando viene dai **dati**: un ricordo, il calendario, un tool chiamato per la richiesta.

## 2. Le regole

1. **Nessun prompt comune nomina un ambito.** L'apertura è una sola (`app/agent/identity.py`, `opening`): chi è, che aiuta su tutto, che gli strumenti dicono cosa può toccare e non di cosa parlare. La usano chat, loop, piano, sintesi e approvazioni. Un test lo controlla.
2. **Le istruzioni di un gruppo di tool arrivano con quei tool** (`app/agent/tool_guides.py`). Le automazioni avevano 3.400 caratteri nel prompt di ogni turno: ora ci sono solo quando il router sceglie quel gruppo. Stanno in fondo al prompt, così la parte prima resta uguale e il server la riusa.
3. **Nome e carattere li decide l'utente** (sezione `assistant` delle impostazioni: `name` fino a 40 caratteri, `persona` fino a 600). Entrano in ogni prompt, anche verso un provider cloud: un testo con segreti o dati personali si rifiuta. I dati su di sé vanno nel profilo, che ha la sua etichetta.
4. **Mai dati finti.** Senza una casella configurata il tool delle email restituiva tre messaggi inventati sull'homelab, che il modello raccontava come veri. Ora dice che la casella manca.
5. **La memoria raccoglie tutto**, non «lo stato dell'infrastruttura»: preferenze, abitudini, studio, lavoro, persone, casa e sistemi.

## 3. Cosa resta con il nome vecchio

Il repository, i container, i percorsi, le chiavi in `localStorage`. Cambiarli è un lavoro solo, da fare insieme al nome nuovo.
