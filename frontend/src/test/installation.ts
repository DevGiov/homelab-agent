// Un'installazione finta con il suo accesso: /config.json, 401 e login come li dà il backend (docs/users/U1_CONTRACT.md).
import { jsonResponse, mockBackend, type RecordedRequest } from './backend';

export const INSTALLATION_KEY = 'chiave-di-prova';
export const PASSWORD = 'password-inventata';

type Handler = (req: RecordedRequest) => Response | Promise<Response>;

export const loginRequired = () => jsonResponse({ detail: { code: 'login_required', message: 'Serve un accesso: entra dalla pagina di login.' } }, 401);

/**
 * `user`: esiste un utente; `signedIn`: il browser ha il cookie di una sessione aperta. Il test cambia `state` per creare
 * l'utente altrove o far finire la sessione. Le `routes` valgono solo per chi ha l'accesso.
 */
export function fakeInstallation(routes: Record<string, Handler> = {}, { user = true, signedIn = false } = {}) {
  const state = { user, signedIn };
  const allowed = (req: RecordedRequest) =>
    state.user ? state.signedIn : req.headers.get('X-API-Key') === INSTALLATION_KEY;
  const protectedRoute: Handler = (req) => {
    if (!allowed(req)) return state.user ? loginRequired() : jsonResponse({ detail: { code: 'unauthorized', message: 'no' } }, 401);
    const handler = routes[`${req.method} ${req.path}`];
    if (handler) return handler(req);
    if (req.path === '/v1/auth/me') return jsonResponse({ login: state.user, session_id: 's1', user: null, role: 'admin' });
    return jsonResponse({ detail: 'Not Found' }, 404);
  };
  const backend = mockBackend(
    {
      'GET /config.json': () => jsonResponse(state.user ? { login: true } : { apiKey: INSTALLATION_KEY }),
      'GET /v1/health': () => jsonResponse({ status: 'ok' }),
      'POST /v1/auth/login': (req) => {
        if (req.body.password !== PASSWORD) return jsonResponse({ detail: { code: 'wrong_credentials', message: 'Nome o password sbagliati.' } }, 401);
        state.signedIn = true;
        return jsonResponse({ user: { id: 'u1', name: req.body.name } });
      },
    },
    [[/^\/v1\//, protectedRoute]],
  );
  const sent = (method: string, path: string) => backend.requests.filter((r) => r.method === method && r.path === path);
  return { ...backend, state, sent };
}
