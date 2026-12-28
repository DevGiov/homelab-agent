import { describe, expect, it } from 'vitest';
import { clientName } from './clientName';

const webkit = (platform: string, tail: string) => `Mozilla/5.0 (${platform}) AppleWebKit/537.36 (KHTML, like Gecko) ${tail}`;

describe('clientName', () => {
  it.each([
    ['Safari su iPhone', webkit('iPhone; CPU iPhone OS 18_0 like Mac OS X', 'Version/18.0 Mobile/15E148 Safari/604.1')],
    ['Chrome su iPhone', webkit('iPhone; CPU iPhone OS 18_0 like Mac OS X', 'CriOS/140.0 Mobile/15E148 Safari/604.1')],
    ['Safari su iPad', webkit('iPad; CPU OS 18_0 like Mac OS X', 'Version/18.0 Safari/604.1')],
    ['Safari su Mac', webkit('Macintosh; Intel Mac OS X 10_15_7', 'Version/18.0 Safari/605.1.15')],
    ['Chrome su Android', webkit('Linux; Android 15; Pixel 9', 'Chrome/140.0 Mobile Safari/537.36')],
    ['Edge su Windows', webkit('Windows NT 10.0; Win64; x64', 'Chrome/140.0 Safari/537.36 Edg/140.0')],
    ['Firefox su Linux', 'Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0'],
    ['curl/8.10.1', 'curl/8.10.1'],
    ['Browser sconosciuto', ''],
  ])('%s', (name, userAgent) => {
    expect(clientName(userAgent)).toBe(name);
  });
});
