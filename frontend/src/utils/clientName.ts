// Un nome leggibile per una sessione, dallo user agent del browser. È un formato, non un testo da capire.

// L'ordine conta: Edge e Opera si dichiarano anche Chrome, Chrome si dichiara anche Safari
const BROWSERS: Array<[RegExp, string]> = [
  [/Edg(e|A|iOS)?\//, 'Edge'],
  [/OPR\/|Opera/, 'Opera'],
  [/SamsungBrowser\//, 'Samsung Internet'],
  [/Firefox\/|FxiOS\//, 'Firefox'],
  [/Chrome\/|CriOS\/|Chromium\//, 'Chrome'],
  [/Safari\//, 'Safari'],
];

// iPhone e iPad si dichiarano anche «like Mac OS X», Android anche Linux
const SYSTEMS: Array<[RegExp, string]> = [
  [/iPhone/, 'iPhone'],
  [/iPad/, 'iPad'],
  [/Android/, 'Android'],
  [/Windows/, 'Windows'],
  [/Macintosh|Mac OS X/, 'Mac'],
  [/CrOS/, 'ChromeOS'],
  [/Linux/, 'Linux'],
];

const find = (list: Array<[RegExp, string]>, text: string) => list.find(([re]) => re.test(text))?.[1];

/** «Safari su iPhone»; uno user agent che non si riconosce resta com'è. */
export function clientName(userAgent: string): string {
  const browser = find(BROWSERS, userAgent);
  const system = find(SYSTEMS, userAgent);
  if (browser && system) return `${browser} su ${system}`;
  return browser ?? (system ? `Browser su ${system}` : userAgent.trim() || 'Browser sconosciuto');
}
