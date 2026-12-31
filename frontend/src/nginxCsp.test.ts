// La CSP del sito servito da nginx (docs/maps/TRIP_CARD_CONTRACT.md, 4): solo ciò che serve allo sfondo delle mappe.
import { expect, it } from 'vitest';
import nginx from '../nginx.conf?raw';

const csp = /set \$csp "([^"]*)";/.exec(nginx)![1];
const directives = Object.fromEntries(csp.split(';').map((d) => d.trim().split(/\s+/)).map(([name, ...sources]) => [name, sources]));

it('la pagina si collega solo all’app e al server dello sfondo, con worker solo suoi', () => {
  expect(directives).toEqual({
    'img-src': ["'self'", 'data:', 'blob:'],
    // Le chiamate: per alcune versioni di Safari 'self' non comprende i WebSocket
    'connect-src': ["'self'", 'ws://$host:*', 'wss://$host:*', 'https://tiles.openfreemap.org'],
    'worker-src': ["'self'", 'blob:'],
    'frame-ancestors': ["'self'"],
  });
});

it('vale per la pagina e per i file di /assets/, dove sta il worker della mappa', () => {
  for (const location of ['location / {', 'location = /index.html {', 'location /assets/ {']) {
    const from = nginx.indexOf(location);
    expect(from, location).toBeGreaterThan(-1);
    expect(nginx.slice(from, nginx.indexOf('}', from)), location).toContain('add_header Content-Security-Policy $csp always;');
  }
});
