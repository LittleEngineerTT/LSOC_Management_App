import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthApp } from './AuthApp';

const user = {
  id: 'account-1', username: 'camille', first_name: 'Camille', category: 'adult', roles: ['member'],
  active: true, email: null, messaging_allowed: true,
  followed_email: true, referent_email: true, admin_email: true,
};
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;
type Route = (body: unknown, init: RequestInit) => Response;

function reply(body: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json' },
  });
}

function serve(routes: Record<string, Route>) {
  fetchMock.mockImplementation(async (input, init = {}) => {
    const url = String(input);
    const path = url.replace('/api/v1/auth/', '');
    const route = routes[path];
    if (route) return route(init.body ? JSON.parse(String(init.body)) : undefined, init);
    if (url === '/api/v1/auth/me') return reply({ detail: 'Connexion requise' }, 401);
    if (url.startsWith('/api/v1/')) return reply([]);
    throw new Error(`Unexpected request ${url}`);
  });
}

async function signIn() {
  render(<MemoryRouter initialEntries={['/login']}><AuthApp /></MemoryRouter>);
  await screen.findByRole('button', { name: 'Se connecter' });
  const keyboard = userEvent.setup();
  await keyboard.type(screen.getByLabelText('Identifiant'), 'camille');
  await keyboard.type(screen.getByLabelText('Mot de passe'), 'mon-password-123');
  await keyboard.click(screen.getByRole('button', { name: 'Se connecter' }));
  return keyboard;
}

beforeEach(() => {
  fetchMock = vi.fn<typeof fetch>();
  vi.stubGlobal('fetch', fetchMock);
  document.cookie = 'lsoc_csrf=; Max-Age=0; path=/';
});

afterEach(() => vi.unstubAllGlobals());

describe('vérification par SMS', () => {
  it('demande le code envoyé au numéro du compte avant d’ouvrir l’application', async () => {
    const verify = vi.fn<Route>((body) =>
      (body as { code: string }).code === '123456'
        ? reply({ user, csrf_token: 'csrf-final', second_factor: null })
        : reply({ detail: 'Code incorrect : encore 4 essais' }, 400),
    );
    serve({
      login: () => reply({
        user, csrf_token: 'csrf-pending',
        second_factor: { mode: 'verify', phone_hint: '•• •• •• •• 78' },
      }),
      'second-factor/verify': verify,
    });
    const keyboard = await signIn();
    await screen.findByRole('heading', { name: 'Saisissez le code reçu par SMS.' });
    expect(screen.getByText(/envoyé au •• •• •• •• 78/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Accueil' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Changer de numéro' })).not.toBeInTheDocument();

    await keyboard.type(screen.getByLabelText('Code de vérification'), '12');
    await keyboard.click(screen.getByRole('button', { name: 'Valider' }));
    expect(screen.getByText('Saisissez les 6 chiffres reçus par SMS.')).toBeInTheDocument();
    expect(verify).not.toHaveBeenCalled();

    await keyboard.clear(screen.getByLabelText('Code de vérification'));
    await keyboard.type(screen.getByLabelText('Code de vérification'), '000000');
    await keyboard.click(screen.getByRole('button', { name: 'Valider' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Code incorrect : encore 4 essais');

    await keyboard.clear(screen.getByLabelText('Code de vérification'));
    await keyboard.type(screen.getByLabelText('Code de vérification'), '123 456');
    await keyboard.click(screen.getByRole('button', { name: 'Valider' }));
    await screen.findByRole('heading', { name: 'Accueil' });
    const headers = new Headers(verify.mock.calls.at(-1)?.[1].headers);
    expect(headers.get('X-CSRF-Token')).toBe('csrf-pending');
  });

  it('fait ajouter un numéro à un compte qui n’en a pas encore', async () => {
    const enroll = vi.fn<Route>(() => reply({ mode: 'enroll', phone_hint: '•• •• •• •• 44' }));
    serve({
      login: () => reply({
        user, csrf_token: 'csrf-pending', second_factor: { mode: 'enroll', phone_hint: null },
      }),
      'second-factor/phone': enroll,
      'second-factor/verify': () => reply({ user, csrf_token: 'csrf-final', second_factor: null }),
    });
    const keyboard = await signIn();
    await screen.findByRole('heading', { name: 'Ajoutez votre numéro de mobile.' });
    await keyboard.type(screen.getByLabelText('Numéro de mobile'), 'abc');
    await keyboard.click(screen.getByRole('button', { name: 'Recevoir le code' }));
    expect(screen.getByText(/Saisissez un numéro de mobile/)).toBeInTheDocument();
    expect(enroll).not.toHaveBeenCalled();

    await keyboard.clear(screen.getByLabelText('Numéro de mobile'));
    await keyboard.type(screen.getByLabelText('Numéro de mobile'), '06 11 22 33 44');
    await keyboard.click(screen.getByRole('button', { name: 'Recevoir le code' }));
    await screen.findByRole('heading', { name: 'Saisissez le code reçu par SMS.' });
    expect(enroll.mock.calls.at(0)?.[0]).toEqual({ phone: '06 11 22 33 44' });
    expect(screen.getByText(/envoyé au •• •• •• •• 44/)).toBeInTheDocument();

    // Erreur de saisie du numéro : retour au formulaire.
    await keyboard.click(screen.getByRole('button', { name: 'Changer de numéro' }));
    await screen.findByRole('heading', { name: 'Ajoutez votre numéro de mobile.' });
    await keyboard.click(screen.getByRole('button', { name: 'Revenir au code' }));

    await keyboard.type(screen.getByLabelText('Code de vérification'), '654321');
    await keyboard.click(screen.getByRole('button', { name: 'Valider' }));
    await screen.findByRole('heading', { name: 'Accueil' });
  });

  it('renvoie un code et permet d’abandonner la connexion', async () => {
    const resend = vi.fn<Route>(() => reply({ mode: 'verify', phone_hint: '•• •• •• •• 78' }));
    const logout = vi.fn<Route>(() => reply(null, 204));
    serve({
      login: () => reply({
        user, csrf_token: 'csrf-pending',
        second_factor: { mode: 'verify', phone_hint: '•• •• •• •• 78' },
      }),
      'second-factor/resend': resend,
      logout,
    });
    const keyboard = await signIn();
    await keyboard.click(await screen.findByRole('button', { name: 'Renvoyer le code' }));
    expect(await screen.findByText('Un nouveau code vient d’être envoyé.')).toBeInTheDocument();
    expect(resend).toHaveBeenCalledOnce();
    await keyboard.click(screen.getByRole('button', { name: 'Annuler la connexion' }));
    await screen.findByRole('button', { name: 'Se connecter' });
    expect(logout).toHaveBeenCalledOnce();
  });

  it('revient au mot de passe quand l’étape a expiré', async () => {
    serve({
      login: () => reply({
        user, csrf_token: 'csrf-pending',
        second_factor: { mode: 'verify', phone_hint: '•• •• •• •• 78' },
      }),
      'second-factor/verify': () => reply({ detail: 'Connexion requise' }, 401),
    });
    const keyboard = await signIn();
    await keyboard.type(await screen.findByLabelText('Code de vérification'), '123456');
    await keyboard.click(screen.getByRole('button', { name: 'Valider' }));
    await screen.findByRole('button', { name: 'Se connecter' });
  });
});
