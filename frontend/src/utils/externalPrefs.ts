// L'ultima CLI e l'ultimo repository usati: solo una comodità di questo browser.
const LAST_REPO_KEY = 'externalTask.lastRepo';
const LAST_CLI_KEY = 'externalTask.lastCli';

const read = (key: string) => {
  try {
    return localStorage.getItem(key) ?? '';
  } catch {
    return '';
  }
};

const write = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* senza storage si sceglie ogni volta */
  }
};

export const readLastRepo = () => read(LAST_REPO_KEY);
export const saveLastRepo = (path: string) => write(LAST_REPO_KEY, path);
export const readLastCli = () => read(LAST_CLI_KEY);
export const saveLastCli = (cli: string) => write(LAST_CLI_KEY, cli);
