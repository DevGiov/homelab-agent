import { describe, expect, it } from 'vitest';
import { imageHost, isLocalImageSource } from './imageSource';

const ORIGIN = 'http://agent.test';

describe('isLocalImageSource', () => {
  it.each([
    'data:image/png;base64,AAAA',
    'DATA:image/svg+xml;utf8,<svg/>',
    'blob:http://agent.test/1234-abcd',
    '/v1/automations/artifacts/art_1/download',
    'img/logo.png',
    'http://agent.test/v1/x.png',
  ])('loads %s', (src) => {
    expect(isLocalImageSource(src, ORIGIN)).toBe(true);
  });

  it.each([
    'https://evil.example/pixel.png?d=segreto',
    'http://agent.test.evil.example/x.png',
    '//evil.example/x.png',
    '\\\\evil.example\\x.png',
    'blob:https://evil.example/1234',
    'javascript:alert(1)',
    'data:text/html,<script>alert(1)</script>',
    'ftp://agent.test/x.png',
    '',
    undefined,
  ])('does not load %s', (src) => {
    expect(isLocalImageSource(src as string | undefined, ORIGIN)).toBe(false);
  });
});

describe('imageHost', () => {
  it('shows the host of an external image', () => {
    expect(imageHost('https://evil.example/pixel.png?d=segreto')).toBe('evil.example');
  });
});
