import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import {
  ApiError,
  authApi,
  csrfCookie,
  type Account,
  type LoginResult,
  type SecondFactor,
} from '../api/auth';

interface Session {
  account: Account | null;
  /** Visite sans compte, par défaut : accueil, matchs FFVB et Notre club seulement. */
  guest: boolean;
  /** Mot de passe accepté, code SMS à saisir : l’application reste fermée. */
  secondFactor: SecondFactor | null;
  state: 'idle' | 'loading' | 'ready' | 'error';
  error: string;
  retry: () => void;
  connected: (result: LoginResult) => void;
  /** Nouvelle étape SMS (numéro ajouté, code renvoyé). */
  secondFactorChanged: (value: SecondFactor) => void;
  clear: () => void;
  csrfToken: () => string | undefined;
  logout: (signal: AbortSignal) => Promise<void>;
}
const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const location = useLocation();
  const needsSession =
    location.pathname === '/' ||
    location.pathname === '/login' ||
    location.pathname.startsWith('/app');
  const [account, setAccount] = useState<Account | null>(null);
  const [csrf, setCsrf] = useState<string>();
  const [secondFactor, setSecondFactor] = useState<SecondFactor | null>(null);
  const [state, setState] = useState<Session['state']>('idle');
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!needsSession || state !== 'idle') return;
    const controller = new AbortController();
    // Keep the idle state while pending so StrictMode can cancel and retry the first effect.
    authApi
      .me(controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        setAccount(result);
        setState('ready');
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted) return;
        if (failure instanceof ApiError && failure.status === 401) {
          setAccount(null);
          setState('ready');
        } else {
          setError(
            failure instanceof Error ? failure.message : 'Impossible de vérifier votre session.',
          );
          setState('error');
        }
      });
    return () => controller.abort();
  }, [needsSession, state, attempt]);

  const clear = useCallback(() => {
    setAccount(null);
    setCsrf(undefined);
    setSecondFactor(null);
    setState('ready');
  }, []);
  const connected = useCallback((result: LoginResult) => {
    // Sans le code SMS, le compte n’est pas encore connecté.
    setAccount(result.second_factor ? null : result.user);
    setSecondFactor(result.second_factor ?? null);
    setCsrf(result.csrf_token);
    setState('ready');
  }, []);
  const csrfToken = useCallback(() => csrfCookie() ?? csrf, [csrf]);
  const retry = useCallback(() => {
    setError('');
    setState('idle');
    setAttempt((value) => value + 1);
  }, []);
  async function logout(signal: AbortSignal) {
    const value = csrfCookie() ?? csrf;
    if (!value)
      throw new Error('Le jeton de session est manquant. Rechargez la page puis réessayez.');
    try {
      await authApi.logout(value, signal);
      clear();
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) clear();
      else throw failure;
    }
  }
  return (
    <SessionContext.Provider
      value={{
        account,
        // Sans compte, on visite le club en invité ; se connecter reste possible à tout moment.
        guest: !account,
        secondFactor,
        state,
        error,
        retry,
        connected,
        secondFactorChanged: setSecondFactor,
        clear,
        csrfToken,
        logout,
      }}
    >
      {children}
    </SessionContext.Provider>
  );
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error('SessionProvider requis');
  return session;
}
