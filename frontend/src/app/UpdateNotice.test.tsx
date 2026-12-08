import { act, fireEvent, render, screen } from '@testing-library/react';
import { Link, MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { UpdateNotice } from './UpdateNotice';
import { ABANDONED_MS, CHECK_MS, RELOAD_GAP_MS } from './updates';

const page = (version: string) =>
  `<script type="module" crossorigin src="/assets/index-${version}.js"></script><link rel="stylesheet" crossorigin href="/assets/index.css">`;
let storage: Map<string, string>;
let server: () => Response;
const reload = vi.fn();
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const deploy = (version: string) => {
  server = () => new Response(page(version));
};

beforeEach(() => {
  vi.useFakeTimers();
  reload.mockReset();
  storage = new Map();
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => server()),
  );
  deploy('v1');
  // Page ouverte : script et style de la version 1 (type neutre, jsdom ne charge rien).
  document.head.innerHTML =
    '<script type="text/plain" src="/assets/index-v1.js"></script><link rel="stylesheet" href="/assets/index.css">';
});
afterEach(() => {
  document.head.innerHTML = '';
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
const open = (children?: React.ReactNode) =>
  render(
    <MemoryRouter>
      <UpdateNotice reload={reload} />
      <Link to="/autre">Autre page</Link>
      {children}
    </MemoryRouter>,
  );

it('recharge seule une page ouverte après un déploiement, jamais sans nouvelle version', async () => {
  open();
  await wait(CHECK_MS * 3);
  expect(reload).not.toHaveBeenCalled();
  deploy('v2');
  await wait(CHECK_MS + 1000);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('vérifie dès le retour sur l’onglet', async () => {
  open();
  await wait(10_000);
  deploy('v2');
  fireEvent(document, new Event('visibilitychange'));
  await wait(0);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('attend la fin d’une saisie, propose la mise à jour, puis recharge au changement de page', async () => {
  const view = open(
    <form>
      <input aria-label="Titre" />
    </form>,
  );
  fireEvent.input(screen.getByLabelText('Titre'), { target: { value: 'Stage' } });
  deploy('v2');
  await wait(CHECK_MS * 2);
  expect(reload).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Mettre à jour' })).toBeInTheDocument();
  // Le formulaire disparaît avec sa page.
  view.rerender(
    <MemoryRouter>
      <UpdateNotice reload={reload} />
      <Link to="/autre">Autre page</Link>
    </MemoryRouter>,
  );
  fireEvent.pointerDown(screen.getByRole('link'));
  fireEvent.click(screen.getByRole('link'));
  await wait(0);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('une saisie abandonnée ne retient plus la mise à jour après 5 minutes', async () => {
  open(
      <textarea aria-label="Message" />
  );
  fireEvent.input(screen.getByLabelText('Message'), { target: { value: 'Brouillon' } });
  deploy('v2');
  await wait(ABANDONED_MS - 5000);
  expect(reload).not.toHaveBeenCalled();
  await wait(10_000);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('un filtre hors formulaire ne retient pas la mise à jour', async () => {
  open(<input aria-label="Filtre" />);
  fireEvent.input(screen.getByLabelText('Filtre'), { target: { value: 'Paré' } });
  deploy('v2');
  await wait(CHECK_MS + 1000);
  expect(reload).toHaveBeenCalledTimes(1);
});

it('garde la page ouverte si le serveur est indisponible et ne boucle pas', async () => {
  open();
  server = () => new Response('Maintenance', { status: 503 });
  await wait(CHECK_MS * 2);
  server = () => {
    throw new TypeError('réseau');
  };
  await wait(CHECK_MS * 2);
  expect(reload).not.toHaveBeenCalled();
  deploy('v2');
  await wait(CHECK_MS + 1000);
  expect(reload).toHaveBeenCalledTimes(1);
  // Toujours dépassée (déploiement en cours) : pas de nouvel essai avant deux minutes.
  await wait(RELOAD_GAP_MS - CHECK_MS);
  expect(reload).toHaveBeenCalledTimes(1);
  await wait(CHECK_MS + 10_000);
  expect(reload).toHaveBeenCalledTimes(2);
});
