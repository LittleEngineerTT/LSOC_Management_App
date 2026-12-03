import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest';
import { AuthApp } from '../auth/AuthApp';
import { splitGymIntervals } from './gymCalendar';

const account = { id: 'm', username: 'camille', first_name: 'Camille', active: true, roles: ['member'], email: null };
const base = { gymnasium_id: 'g1', kind: 'training', section_ids: [], location: '', courts: 2, referent_ids: ['m'], cancelled: false, registration_section_ids: [], registration_count: 0, registration_limit: null, starts_at: '2026-10-14T16:00:00Z', ends_at: '2026-10-14T18:00:00Z' };
const events = [{ ...base, id: 'e1', title: 'Séance locale', ffvb_match_id: null }, { ...base, id: 'e2', title: 'Match fédéral', ffvb_match_id: 'ffvb' }];
const blocks = [{ id: 'b1', gymnasium_id: 'g1', title: 'Travaux', courts: 1, starts_at: '2026-10-13T22:00:00Z', ends_at: '2026-10-15T22:00:00Z' }];
afterEach(() => vi.unstubAllGlobals());
beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', ''); } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value() { this.removeAttribute('open'); } });
});
afterAll(() => { Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal'); Reflect.deleteProperty(HTMLDialogElement.prototype, 'close'); });
function open(path = '/app/planning?gymnase=g1&semaine=2026-10-12', cancelled = false) {
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
    const url = new URL(String(input), 'http://localhost');
    const name = url.pathname.replace('/api/v1', '');
    let data: unknown = [];
    if (name === '/auth/me') data = account;
    if (name === '/gymnasiums') data = [{ id: 'g1', name: 'Paré', capacity: 3 }, { id: 'g2', name: 'Ladoumègue', capacity: 2 }];
    if (name === '/events') data = events.map((event) => ({ ...event, cancelled }));
    if (name === '/events/e1') data = events[0];
    if (name === '/events/e1/registrations') data = { event_id: 'e1', open: false, count: 0, limit: null, eligible: false, registered: false, participants: null };
    if (name === '/availability-blocks') data = blocks;
    if (name.endsWith('/availability')) data = { capacity: 3, segments: [
      { starts_at: url.searchParams.get('starts_at'), ends_at: '2026-10-13T21:00:00Z', occupied: 0, available: 3, excess: 0 },
      { starts_at: '2026-10-13T21:00:00Z', ends_at: '2026-10-15T22:00:00Z', occupied: 2, available: 1, excess: 0 },
      { starts_at: '2026-10-15T22:00:00Z', ends_at: url.searchParams.get('ends_at'), occupied: 4, available: 0, excess: 1 },
    ] };
    return new Response(JSON.stringify(data), { headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<MemoryRouter initialEntries={[path]}><AuthApp /></MemoryRouter>);
  return fetchMock;
}

it('présente les terrains libres dans des colonnes horaires et conserve les origines et liens', async () => {
  open();
  const week = await screen.findByRole('region', { name: 'Calendrier de disponibilité de la semaine' });
  expect(within(week).getByRole('region', { name: 'Lundi 12 octobre' })).not.toHaveTextContent('libre');
  // La grille commence à 08:00, sans défilement : la nuit n’est pas affichée.
  expect(week.querySelector('.calendar-hours')).toHaveTextContent(/^08:00.*23:0000:00$/);
  expect(week.querySelector('.calendar-hours')).not.toHaveTextContent(/07:00|24:00/);
  const wednesday = within(week).getByRole('region', { name: 'Mercredi 14 octobre' });
  expect(wednesday).not.toHaveTextContent('libre');
  expect(within(wednesday).getByRole('link', { name: /Séance locale/ })).toHaveClass('origin-local');
  expect(within(wednesday).getByRole('link', { name: /Match fédéral/ })).toHaveClass('origin-ffvb');
  expect(within(wednesday).getByRole('link', { name: /Séance locale/ }).style.left).not.toBe(within(wednesday).getByRole('link', { name: /Match fédéral/ }).style.left);
  expect(within(wednesday).getByText('Travaux')).toBeInTheDocument();
  expect(within(wednesday).queryByRole('link', { name: /Travaux/ })).not.toBeInTheDocument();
  // Bandeaux de couleur seule : le texte n’est plus qu’au survol.
  const friday = within(week).getByRole('region', { name: 'Vendredi 16 octobre' });
  expect(friday).not.toHaveTextContent('Complet');
  expect(within(friday).getByTitle(/Complet · 1 terrain en excès/)).toHaveClass('gym-excess');
});

it('découpe les changements d’heure de Paris et exclut le lendemain d’une fin à minuit', () => {
  const intervals = [{ starts_at: '2026-10-24T21:00:00Z', ends_at: '2026-10-25T23:00:00Z' }];
  expect(splitGymIntervals(intervals, ['2026-10-24', '2026-10-25', '2026-10-26']).map(({ day, startMinute, endMinute }) => ({ day, startMinute, endMinute }))).toEqual([
    { day: '2026-10-24', startMinute: 1380, endMinute: 1440 },
    { day: '2026-10-25', startMinute: 0, endMinute: 1440 },
  ]);
  expect(splitGymIntervals([{ starts_at: '2026-03-28T23:00:00Z', ends_at: '2026-03-29T22:00:00Z' }], ['2026-03-29', '2026-03-30']).map(({ day, startMinute, endMinute }) => ({ day, startMinute, endMinute }))).toEqual([{ day: '2026-03-29', startMinute: 0, endMinute: 1440 }]);
});

it('répartit la capacité et les indisponibilités sur chaque jour avec une fin exclusive', async () => {
  open();
  const week = await screen.findByRole('region', { name: 'Calendrier de disponibilité de la semaine' });
  expect(within(within(week).getByRole('region', { name: 'Jeudi 15 octobre' })).getByTitle(/1 libre sur 3/)).toBeInTheDocument();
  expect(within(week).getByRole('region', { name: 'Jeudi 15 octobre' })).toHaveTextContent('Travaux');
  expect(within(week).getByRole('region', { name: 'Vendredi 16 octobre' })).not.toHaveTextContent('Travaux');
});

it('charge 42 jours au mois et détaille les créneaux du jour choisi', async () => {
  const fetchMock = open('/app/planning?gymnase=g1&semaine=2026-10-12&vue=mois');
  const month = await screen.findByRole('region', { name: 'Calendrier de disponibilité du mois' });
  expect(within(month).getAllByRole('button', { name: /Voir les disponibilités/ })).toHaveLength(42);
  await userEvent.click(within(month).getByRole('button', { name: /Voir les disponibilités du Jeudi 15 octobre/ }));
  const details = screen.getByRole('region', { name: 'Disponibilités du Jeudi 15 octobre' });
  expect(details).toHaveTextContent('00:00 – 00:00');
  expect(details).toHaveTextContent('1 libre sur 3');
  expect(details).toHaveTextContent('Travaux');
  expect(fetchMock.mock.calls.some(([input]) => {
    const url = new URL(String(input), 'http://localhost');
    return url.pathname.endsWith('/availability') && url.searchParams.get('starts_at') === '2026-09-27T22:00:00.000Z' && url.searchParams.get('ends_at') === '2026-11-08T23:00:00.000Z';
  })).toBe(true);
});

it('le filtre Gymnase du planning passe à l’occupation des terrains, en gardant la vue et la date', async () => {
  const fetchMock = open('/app/planning?semaine=2026-10-12&vue=mois&jour=2026-10-15');
  expect(await screen.findByRole('region', { name: 'Calendrier du mois' })).toBeInTheDocument();
  // Plus d’onglet « Planning des gymnases » : le gymnase se choisit dans les filtres.
  expect(screen.queryByRole('link', { name: 'Planning des gymnases' })).not.toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('Gymnase'), 'g2');
  expect(await screen.findByRole('region', { name: 'Calendrier de disponibilité du mois' })).toBeInTheDocument();
  expect(screen.getByText(/Occupation des terrains et disponibilités du gymnase Ladoumègue/)).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Disponibilités du Jeudi 15 octobre' })).toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/gymnasiums/g2/availability'))).toBe(true);
  // « Tous les lieux » : retour au calendrier des événements.
  await userEvent.selectOptions(screen.getByLabelText('Gymnase'), '');
  expect(await screen.findByRole('region', { name: 'Calendrier du mois' })).toBeInTheDocument();
  expect(screen.queryByLabelText('Légende des disponibilités')).not.toBeInTheDocument();
});

it('signale une séance annulée sans recalculer l’occupation renvoyée par le serveur', async () => {
  open('/app/planning?gymnase=g1&semaine=2026-10-12&jour=2026-10-14', true);
  const week = await screen.findByRole('region', { name: 'Calendrier de disponibilité de la semaine' });
  const day = within(week).getByRole('region', { name: 'Mercredi 14 octobre' });
  expect(within(day).getByRole('link', { name: /Séance locale.*annulé, sans occupation/ })).toHaveClass('cancelled');
  expect(within(day).getByTitle(/1 libre sur 3/)).toBeInTheDocument();
  expect(day).not.toHaveTextContent('libre');
  expect(day).not.toHaveTextContent('Complet');
});

it('la vue mois n’emploie jamais la notion « complet »', async () => {
  open('/app/planning?gymnase=g1&semaine=2026-10-12&vue=mois&jour=2026-10-16');
  const month = await screen.findByRole('region', { name: 'Calendrier de disponibilité du mois' });
  expect(month).not.toHaveTextContent(/complet/i);
  const legend = screen.getByLabelText('Légende des disponibilités');
  expect(legend).not.toHaveTextContent(/complet/i);
  const detail = screen.getByRole('region', { name: /Disponibilités du Vendredi 16 octobre/ });
  expect(detail).not.toHaveTextContent(/complet/i);
  expect(detail).toHaveTextContent('1 terrain en excès');
  expect(month.querySelector('.gym-full')).toBeNull();
});
