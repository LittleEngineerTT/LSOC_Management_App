import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { AuthApp } from '../auth/AuthApp';

const admin = { id: 'admin', first_name: 'Admin', category: 'adult', roles: ['admin'], active: true };
const gyms = [
  { id: 'g1', name: 'Paré', capacity: 3 },
  { id: 'g2', name: 'Stade', capacity: 1 },
  { id: 'g3', name: 'Colombes', capacity: 2 },
];
const holiday = { title: 'Jour férié', starts_at: '2026-11-11T00:00:00Z', ends_at: '2026-11-11T22:00:00Z', group_id: 'holiday', whole_gym: true };
let blocks: Record<string, unknown>[];
let calls: { path: string; method: string; body: unknown }[];

function reply(body: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}
function open() {
  document.cookie = 'lsoc_csrf=csrf; path=/';
  render(<MemoryRouter initialEntries={['/app/administration?tab=blocks']}><AuthApp /></MemoryRouter>);
}

beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', ''); } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value() { this.removeAttribute('open'); } });
});
afterAll(() => { Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal'); Reflect.deleteProperty(HTMLDialogElement.prototype, 'close'); });
beforeEach(() => {
  calls = [];
  blocks = [
    // Jour férié : les trois gymnases, entièrement.
    ...gyms.map((gym) => ({ ...holiday, id: `h-${gym.id}`, gymnasium_id: gym.id, courts: gym.capacity })),
    { id: 'w', gymnasium_id: 'g1', title: 'Travaux', starts_at: '2026-11-20T08:00:00Z', ends_at: '2026-11-20T18:00:00Z', courts: 2, group_id: 'w', whole_gym: false },
  ];
  vi.stubGlobal('fetch', vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname.replace('/api/v1', '');
    const method = init?.method ?? 'GET';
    if (method !== 'GET') {
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return method === 'DELETE' ? reply(null, 204) : reply([], method === 'POST' ? 201 : 200);
    }
    if (path === '/auth/me') return reply(admin);
    if (path === '/users') return reply([admin]);
    if (path === '/gymnasiums') return reply(gyms);
    if (path === '/availability-blocks') return reply(blocks);
    return reply([]);
  }));
});
afterEach(() => vi.unstubAllGlobals());

it('regroupe une indisponibilité de plusieurs gymnases en une carte, modifiée et supprimée d’un bloc', async () => {
  open();
  const card = (await screen.findByRole('heading', { name: 'Jour férié' })).closest('article')!;
  expect(card).toHaveTextContent('Tous les gymnases · gymnase entier');
  expect(screen.getByRole('heading', { name: 'Travaux' }).closest('article')).toHaveTextContent('Paré · 2 terrain(s)');
  await userEvent.click(within(card).getByRole('button', { name: 'Modifier' }));
  const gymnases = screen.getByRole('group', { name: 'Gymnases' });
  expect(within(gymnases).getByLabelText('Tous')).toBeChecked();
  expect(screen.getByLabelText('Gymnase entier')).toBeChecked();
  expect(screen.queryByLabelText('Terrains indisponibles')).not.toBeInTheDocument();
  // Un gymnase retiré, et un nombre de terrains à la place du gymnase entier.
  await userEvent.click(within(gymnases).getByLabelText('Stade'));
  await userEvent.click(screen.getByLabelText('Gymnase entier'));
  await userEvent.clear(screen.getByLabelText('Terrains indisponibles'));
  await userEvent.type(screen.getByLabelText('Terrains indisponibles'), '1');
  await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toMatchObject({ path: '/availability-block-groups/holiday', method: 'PUT', body: { title: 'Jour férié', gymnasium_ids: ['g1', 'g3'], whole_gym: false, courts: 1 } });
  await userEvent.click(within(card).getByRole('button', { name: 'Supprimer' }));
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirmer la suppression' }));
  await waitFor(() => expect(calls.at(-1)).toMatchObject({ path: '/availability-block-groups/holiday', method: 'DELETE' }));
});

it('crée une indisponibilité pour tous les gymnases, entièrement fermés', async () => {
  blocks = [];
  open();
  await userEvent.click(await screen.findByRole('button', { name: 'Ajouter une indisponibilité' }));
  await userEvent.type(screen.getByLabelText('Motif'), 'Noël');
  await userEvent.click(within(screen.getByRole('group', { name: 'Gymnases' })).getByLabelText('Tous'));
  await userEvent.type(screen.getByLabelText('Début (Europe/Paris)'), '25/12/2026 00:00');
  // La fin se préremplit deux heures après le début : on la remplace.
  await userEvent.clear(screen.getByLabelText('Fin (Europe/Paris)'));
  await userEvent.type(screen.getByLabelText('Fin (Europe/Paris)'), '25/12/2026 23:00');
  await userEvent.click(screen.getByLabelText('Gymnase entier'));
  await userEvent.click(screen.getByRole('button', { name: 'Créer' }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0]).toMatchObject({ path: '/availability-block-groups', method: 'POST', body: { title: 'Noël', gymnasium_ids: ['g1', 'g2', 'g3'], whole_gym: true, courts: null } });
});
