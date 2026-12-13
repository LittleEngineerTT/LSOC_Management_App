/** Rôles d’un compte ; président(e) et vice-président(e) sont des titres, sans droit. */
export const ROLES = ['member', 'coach', 'admin', 'president', 'vice_president'] as const;
export type Role = (typeof ROLES)[number];

export interface Account {
  id: string;
  username: string | null;
  first_name: string;
  category: string;
  roles: Role[];
  active: boolean;
  email: string | null;
  messaging_allowed: boolean;
  followed_email: boolean;
  referent_email: boolean;
  admin_email: boolean;
  /** Sujets d’administration voulus par e-mail ; nul ou absent : tous. */
  admin_email_topics?: string[] | null;
  /** Photo d’entraîneur sur le stockage public ; nulle sans photo. */
  photo_url?: string | null;
  /** Numéro des codes de connexion, masqué sauf ses deux derniers chiffres. */
  phone_hint?: string | null;
}

/** Étape SMS d’une connexion : `verify`, un code part au numéro du compte ; `enroll`, le
 * compte doit d’abord ajouter un numéro. `phone_hint` : numéro masqué du dernier code envoyé. */
export interface SecondFactor {
  mode: 'verify' | 'enroll';
  phone_hint: string | null;
}

export interface LoginResult {
  user: Account;
  csrf_token: string;
  /** Présent tant que le code SMS n’a pas été saisi : la session ne donne pas encore accès. */
  second_factor?: SecondFactor | null;
}
interface Status {
  message: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
  }
}

export function csrfCookie(): string | undefined {
  const value = document.cookie.split('; ').find((cookie) => cookie.startsWith('lsoc_csrf='));
  return value ? decodeURIComponent(value.slice('lsoc_csrf='.length)) : undefined;
}

async function request<T>(
  path: string,
  body?: object,
  signal?: AbortSignal,
  csrf?: string,
): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener('abort', abort, { once: true });
  if (signal?.aborted) controller.abort();
  let timedOut = false;
  const timer = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, 15_000);
  try {
    const headers = new Headers({ Accept: 'application/json' });
    if (body) headers.set('Content-Type', 'application/json');
    if (csrf) headers.set('X-CSRF-Token', csrf);
    const response = await fetch(`/api/v1/auth/${path}`, {
      method: body ? 'POST' : 'GET',
      credentials: 'include',
      headers,
      ...(body ? { body: JSON.stringify(body) } : {}),
      signal: controller.signal,
    });
    signal?.throwIfAborted();
    const payload: unknown =
      response.status === 204 ? undefined : await response.json().catch(() => undefined);
    signal?.throwIfAborted();
    controller.signal.throwIfAborted();
    if (!response.ok) {
      const detail =
        typeof payload === 'object' && payload !== null && 'detail' in payload
          ? payload.detail
          : undefined;
      const message =
        response.status === 429
          ? 'Trop de tentatives. Patientez quelques minutes avant de réessayer.'
          : typeof detail === 'string'
            ? detail
            : // Détail structuré (licence requise…) : son message est destiné à l’utilisateur.
              typeof detail === 'object' && detail !== null && 'message' in detail
              ? String(detail.message)
              : response.status === 422
                ? 'Vérifiez les informations saisies, puis réessayez.'
                : 'Le serveur ne peut pas traiter cette demande pour le moment. Réessayez.';
      throw new ApiError(message, response.status);
    }
    return payload as T;
  } catch (error) {
    if (signal?.aborted) throw error;
    if (error instanceof ApiError) throw error;
    throw new ApiError(
      timedOut
        ? 'Le serveur met trop de temps à répondre. Réessayez.'
        : 'Impossible de joindre le serveur. Vérifiez votre connexion et réessayez.',
      0,
    );
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

function parseAccount(value: unknown): Account {
  if (
    typeof value !== 'object' ||
    value === null ||
    !('id' in value) ||
    typeof value.id !== 'string' ||
    !('first_name' in value) ||
    typeof value.first_name !== 'string' ||
    !('active' in value) ||
    typeof value.active !== 'boolean' ||
    !('roles' in value) ||
    !Array.isArray(value.roles) ||
    !value.roles.every((role: unknown) => (ROLES as readonly unknown[]).includes(role))
  ) {
    throw new ApiError('La réponse du serveur est invalide. Réessayez.', 0);
  }
  return value as Account;
}

function parseLogin(value: LoginResult | undefined): LoginResult {
  const user = parseAccount(value?.user);
  if (!value || typeof value.csrf_token !== 'string' || !value.csrf_token)
    throw new ApiError('La réponse du serveur est invalide. Réessayez.', 0);
  const second = value.second_factor;
  if (second && second.mode !== 'verify' && second.mode !== 'enroll')
    throw new ApiError('La réponse du serveur est invalide. Réessayez.', 0);
  return {
    user,
    csrf_token: value.csrf_token,
    second_factor: second ? { mode: second.mode, phone_hint: second.phone_hint ?? null } : null,
  };
}

export const authApi = {
  me: async (signal?: AbortSignal) => parseAccount(await request<unknown>('me', undefined, signal)),
  login: async (username: string, password: string, signal?: AbortSignal): Promise<LoginResult> => {
    return parseLogin(await request<LoginResult>('login', { username, password }, signal));
  },
  enrollPhone: (phone: string, csrf: string, signal?: AbortSignal) =>
    request<SecondFactor>('second-factor/phone', { phone }, signal, csrf),
  resendCode: (csrf: string, signal?: AbortSignal) =>
    request<SecondFactor>('second-factor/resend', {}, signal, csrf),
  verifyCode: async (code: string, csrf: string, signal?: AbortSignal) =>
    parseLogin(await request<LoginResult>('second-factor/verify', { code }, signal, csrf)),
  logout: (csrf: string, signal?: AbortSignal) => request<void>('logout', {}, signal, csrf),
  resetPassword: (token: string, password: string, signal?: AbortSignal) =>
    request<Status>('reset-password', { token, password }, signal),
  activate: (token: string, username: string, password: string, signal?: AbortSignal) =>
    request<Status>('activate', { token, username, password }, signal),
};
