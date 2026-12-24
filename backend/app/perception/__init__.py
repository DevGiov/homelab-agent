"""La percezione: molti ingressi, un filtro leggero, un modello grande, proposte per l'utente
(docs/perception/PERCEPTION_DESIGN.md).

fonte → osservazione (`contract`) → regole (`rules`) → filtro (`gate`) → episodio (`episodes`) → estrazione
(`extraction`) → proposte (`proposals`). `pipeline` li mette in fila; `store` è l'archivio; `model` le chiamate al modello
locale. Nessun passo sa da quale fonte viene un'osservazione: la fonte è al più una chiave per raggruppare.
"""
