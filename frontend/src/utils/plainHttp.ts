/** La pagina viaggia in chiaro: ciò che si scrive si può leggere sulla rete. */
export const isPlainHttp = (): boolean => window.location.protocol === 'http:';
