# Stato del progetto — homelab-agent

Assessment iniziale del 2026-10-26; indice riallineato il 2026-12-15 (documenti 01–11). `dev` @ `aa51cd4` su CT 125 dal 2026-12-15; l'ultimo rilascio su `main` è `v0.10.0` (2026-11-11). Cosa è fatto e cosa resta: [roadmap](04-ROADMAP.md).

> **Aggiornamento 2026-10-26 (storico)**: Fase A (consolidamento) completata, baseline `v0.9.0` su `main`. Resta solo da osservare il criterio delle 24 ore senza errori nei log di CT 125. Prossima fase: B (refactor architetturale). La sintesi qui sotto descrive lo stato dell'assessment iniziale.

| Documento | Contenuto |
| :--- | :--- |
| [01-CURRENT_STATE.md](01-CURRENT_STATE.md) | Architettura, sottosistemi, deploy e gate della codebase, con rimandi ai design (riallineato il 2026-12-15) |
| [02-ISSUES.md](02-ISSUES.md) | Problemi rilevati con evidenze e severità: ISS-01…ISS-77 (ISS-47…61 descritti in 06, ISS-62…66 in 10, ISS-67…77 in 11) |
| [03-FIX_PLAN.md](03-FIX_PLAN.md) | Piano di correzione passo-passo dell'assessment del 2026-10-26, con criteri di completamento (storico) |
| [04-ROADMAP.md](04-ROADMAP.md) | Roadmap per fasi: consolidamento, refactor, funzionalità, memoria, provider, canali, task e progetti, uso reale (fase W) |
| [05-USAGE-2026-11-20.md](05-USAGE-2026-11-20.md) | Uso reale del 20/11/2026: ricerca web, vision, approvazioni. Diagnosi e piani ([ISS-38](02-ISSUES.md#iss-38), [ISS-39](02-ISSUES.md#iss-39), [ISS-40](02-ISSUES.md#iss-40)); lo stato di ciascuna è in 02 |
| [06-USAGE-2026-12-06.md](06-USAGE-2026-12-06.md) | Uso reale fino al 6/12/2026: streaming, approvazioni, selettore dei modelli, Bedrock, mobile, task e Telegram. Diagnosi e piano F1-F10 ([ISS-47](06-USAGE-2026-12-06.md#iss-47)…[ISS-61](06-USAGE-2026-12-06.md#iss-61)) |
| [07-FIX_CONTRACT-2026-12-06.md](07-FIX_CONTRACT-2026-12-06.md) | Contratto dei lavori che correggono il 06: decisioni dell'utente, interfacce condivise (eventi SSE), esito. Costruito e verificato dal vivo il 6/12/2026 |
| [08-ROUND2-2026-12-06.md](08-ROUND2-2026-12-06.md) | Secondo giro del 6/12/2026: chat reali e lavori W7-W10 (tool calling nativo, approvazioni e ricordi, euristiche a parole chiave, ricerca web) |
| [09-ROUND3-2026-12-07.md](09-ROUND3-2026-12-07.md) | Round 3 (W11-W14): Brave Search, labels decided by the model, latency, less context; prompt cache investigated on 8/12/2026 |
| [10-USAGE-2026-12-14.md](10-USAGE-2026-12-14.md) | Real use up to 14/12/2026 (W16-W19): delegation auto/always/never, task detail page, chat clean-up, calendar on mobile ([ISS-62](10-USAGE-2026-12-14.md#iss-62)…[ISS-66](10-USAGE-2026-12-14.md#iss-66)) |
| [11-USAGE-2026-12-15.md](11-USAGE-2026-12-15.md) | Real use up to 15/12/2026 (W20-W25): calendar label tools, truncated event lists, context gauge and compaction, vision from the model server, artifacts in the chat, richer answers ([ISS-67](11-USAGE-2026-12-15.md#iss-67)…[ISS-77](11-USAGE-2026-12-15.md#iss-77-deleting-a-conversation-left-its-intermediate-data-found-and-fixed-15122026)) |
| [12-USAGE-2026-12-30.md](12-USAGE-2026-12-30.md) | Real use from 28 to 30/12/2026: images forgotten after the first answer, the note about "tomorrow", MCP tools missing in `ask`, too many confirmations for searches, cold start |

Il lavoro W15 (modalità auto) ha il suo design in [../security/AUTO_MODE_DESIGN.md](../security/AUTO_MODE_DESIGN.md).

## Sintesi dell'assessment del 2026-10-26 (storica)

Il prodotto è funzionalmente ricco e il deploy su CT 125 è sano (`/v1/health` → `ok`, container up). La qualità di base però è rimasta indietro rispetto alle feature:

- **Bug in produzione**: la retention delle automazioni va in errore a ogni ciclo (`bulk_delete_runs()` riceve un parametro che non esiste), quindi le run storiche non vengono mai pulite.
- **Test non affidabili**: la suite completa non termina; 7 file si bloccano (dipendenze da servizi live) e 5 test falliscono.
- **Nessuna CI attiva**: `.github/` non è versionato e il workflow non è mai stato eseguito. *(Risolto in A4: [ci.yml](../../.github/workflows/ci.yml) bloccante su ruff, pytest, oxlint e build.)*
- **Debito strutturale**: moduli monolitici (`graph.py` 1730 righe, `api.py` 1202), fallback legacy MCP, test e database nella radice del backend. *(In corso nella Fase B: `api.py` diviso in B1, `graph.py` in B2, client MCP unico in B4, config solo Pydantic Settings in B5, avvio unico in B6, dati in `DATA_DIR` in B7.)*

**Priorità**: prima il consolidamento (Fase A di [04-ROADMAP.md](04-ROADMAP.md)), poi il refactor a pacchetti, poi le nuove funzionalità.

## Come aggiornare questi documenti

- A ogni milestone chiusa, aggiornare lo stato in [02-ISSUES.md](02-ISSUES.md) e [04-ROADMAP.md](04-ROADMAP.md) e la data in cima a questo file.
- Il vecchio [ROADMAP.md](../../ROADMAP.md) nella radice è storico (fasi 0–9, fino ad agosto 2026); la roadmap attiva è qui.
