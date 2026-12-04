import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterAll, afterEach, beforeAll, expect, it, vi } from 'vitest';
import { AuthApp } from '../auth/AuthApp';
import { today, dayLabel, addDays, daysBetween, nextAugust31, range } from './calendar';
import { CARD_METRICS, DEFAULT_RANGE, titleLines, weekRange } from './calendarLayout';

const account = { id: 'm', username: 'camille', first_name: 'Camille', active: true, roles: ['member'], email: null };
const base = { section_ids: [], team_ids: [] as string[], gymnasium_id: null, location: 'Paré', courts: 1, referent_ids: ['m'], registration_section_ids: [], registration_limit: null, registration_count: 0, starts_at: '2026-10-14T16:00:00Z', ends_at: '2026-10-14T18:00:00Z', cancelled: false, conflict: false, conflict_note: '' };
const events = [
  { ...base, id: 'local', title: 'Entraînement local', kind: 'training', ffvb_match_id: null },
  { ...base, id: 'ffvb', title: 'Match fédéral', kind: 'match', ffvb_match_id: 'match-1' },
  { ...base, id: 'friendly', title: 'Match amical local', kind: 'match', ffvb_match_id: null },
];
// jsdom n’ouvre pas les <dialog> : la fiche d’un événement s’ouvre par ces substituts.
beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', ''); } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value() { this.removeAttribute('open'); } });
});
afterAll(() => { Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal'); Reflect.deleteProperty(HTMLDialogElement.prototype, 'close'); });
afterEach(() => vi.unstubAllGlobals());
function open(path = '/app/planning?semaine=2026-10-12', suppliedEvents = events) {
  const fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input) => {
    const url = new URL(String(input), 'http://localhost');
    let body: unknown = [];
    if (url.pathname.endsWith('/auth/me')) body = account;
    if (url.pathname.endsWith('/events')) body = suppliedEvents;
    if (url.pathname.endsWith('/teams')) body = [{ id: 't1', name: 'Seniors M1', section_id: 's', referent_ids: [] }, { id: 't2', name: 'Seniors F1', section_id: 's', referent_ids: [] }];
    // Fiche d’un événement ouverte depuis le calendrier.
    const detail = suppliedEvents.find((event) => url.pathname.endsWith(`/events/${event.id}`));
    if (detail) body = detail;
    return new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  render(<MemoryRouter initialEntries={[path]}><AuthApp /></MemoryRouter>);
  return fetchMock;
}

it('présente la semaine en calendrier et distingue la provenance du type de séance', async () => {
  open();
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  const local = await within(calendar).findByRole('link', { name: /Entraînement local/ });
  const ffvb = within(calendar).getByRole('link', { name: /Match fédéral/ });
  expect(local).toHaveClass('origin-local');
  expect(ffvb).toHaveClass('origin-ffvb');
  expect(within(calendar).getByRole('link', { name: /Match amical local/ })).toHaveClass('origin-local');
  // Plus de badge FFVB ou Local sur les cartes : la couleur suffit, le nom accessible le garde.
  expect(within(calendar).queryByText('FFVB', { exact: true })).not.toBeInTheDocument();
  expect(within(calendar).queryByText('Local', { exact: true })).not.toBeInTheDocument();
  expect(ffvb).toHaveAccessibleName(/, FFVB,/);
  expect(within(calendar).getByRole('region', { name: 'Mercredi 14 octobre' })).toBeInTheDocument();
});

it('affiche une activité sur plusieurs jours dans le détail du jour sélectionné du mois', async () => {
  open('/app/planning?semaine=2026-10-12&vue=mois', [{ ...events[0]!, title: 'Stage sur deux jours', starts_at: '2026-10-13T16:00:00Z', ends_at: '2026-10-14T18:00:00Z' }]);
  await userEvent.click(await screen.findByRole('button', { name: 'Mercredi 14 octobre, 1 événement' }));
  const detail = screen.getByRole('region', { name: 'Événements du Mercredi 14 octobre' });
  expect(within(detail).getByRole('link', { name: /Stage sur deux jours/ })).toBeInTheDocument();
  expect(within(detail).getAllByRole('heading')).toHaveLength(1);
  expect(within(detail).queryByText('Aucun événement.')).not.toBeInTheDocument();
});

it('sélectionne la date ancrée et revient à aujourd’hui même dans le mois affiché', async () => {
  const current = today();
  const other = addDays(current, current.endsWith('-01') ? 1 : -1);
  open(`/app/planning?semaine=${current}&vue=mois`);
  await userEvent.click(await screen.findByRole('button', { name: new RegExp(`^${dayLabel(other)},`) }));
  expect(screen.getByRole('region', { name: `Événements du ${dayLabel(other)}` })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Aujourd’hui' }));
  expect(screen.getByRole('region', { name: `Événements du ${dayLabel(current)}` })).toBeInTheDocument();
});

it('passe au mois avec les bornes complètes du calendrier et navigue entre les mois', async () => {
  const fetchMock = open();
  await userEvent.click(await screen.findByRole('button', { name: 'Mois' }));
  await screen.findByRole('region', { name: 'Calendrier du mois' });
  await vi.waitFor(() => expect(fetchMock.mock.calls.some(([input]) => {
    const url = new URL(String(input), 'http://localhost');
    return url.pathname.endsWith('/events') && url.searchParams.get('starts_at') === '2026-09-27T22:00:00.000Z' && url.searchParams.get('ends_at') === '2026-11-08T23:00:00.000Z';
  })).toBe(true));
  await userEvent.click(screen.getByRole('button', { name: /Mois suivant/ }));
  expect(screen.getByText('Novembre 2026')).toBeInTheDocument();
});

it('affiche par défaut un événement annulé, en rouge avec la mention Annulé', async () => {
  const fetchMock = open('/app/planning?semaine=2026-10-12', [{ ...events[0]!, cancelled: true }]);
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  const event = await within(calendar).findByRole('link', { name: /Entraînement local.*annulé/ });
  expect(event).toHaveClass('cancelled');
  expect(within(event).getByText('Annulé')).toHaveClass('calendar-cancelled');
  expect(screen.getByLabelText('Afficher les annulations')).toBeChecked();
  expect(fetchMock.mock.calls.some(([input]) => String(input).includes('include_cancelled=true'))).toBe(true);
});

it('affiche un événement en conflit avec la mention Conflit, sans le traiter comme annulé', async () => {
  open('/app/planning?semaine=2026-10-12', [{ ...events[0]!, conflict: true, conflict_note: 'Travaux' }]);
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  const event = await within(calendar).findByRole('link', { name: /Entraînement local.*conflit/ });
  expect(event).toHaveClass('conflict');
  expect(event).not.toHaveClass('cancelled');
  expect(within(event).getByText('Conflit')).toHaveClass('calendar-conflict');
});

it('filtre le planning sur les événements à l’extérieur', async () => {
  const fetchMock = open();
  await userEvent.selectOptions(await screen.findByLabelText('Gymnase'), 'À l’extérieur');
  await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/events?') && String(input).includes('away=true'))).toBe(true));
  expect(fetchMock.mock.calls.some(([input]) => String(input).includes('gymnasium_id=exterieur'))).toBe(false);
});

it('exporte jusqu’au prochain 31 août avec les filtres en cours, après avoir prévenu que la copie ne sera pas tenue à jour', async () => {
  const created = vi.fn<(blob: Blob) => string>(() => 'blob:agenda');
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: created, revokeObjectURL: vi.fn() }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  const fetchMock = open('/app/planning?semaine=2026-10-12&section=s');
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  await within(calendar).findByRole('link', { name: /Entraînement local/ });
  // Écran large : dans l’en-tête du planning, pas dans la navigation du calendrier.
  const views = screen.getByRole('group', { name: 'Vue du calendrier' });
  expect(views.nextElementSibling).toBeNull();
  expect(screen.getByRole('button', { name: 'Exporter' }).closest('.admin-panel-heading')).not.toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'Exporter' }));
  const dialog = screen.getByRole('dialog', { name: 'Exporter vers votre agenda' });
  expect(dialog).toHaveTextContent('Les événements exportés ne seront pas tenus à jour.');
  expect(dialog).toHaveTextContent(`d’aujourd’hui au 31 août ${nextAugust31().slice(0, 4)}`);
  expect(created).not.toHaveBeenCalled();
  await userEvent.click(within(dialog).getByRole('button', { name: 'Télécharger le fichier' }));
  await waitFor(() => expect(click).toHaveBeenCalled());
  // Le Blob de jsdom n’a pas text() : lecture par FileReader.
  const content = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(created.mock.calls[0]![0]);
  });
  expect(content).toContain('BEGIN:VCALENDAR');
  expect(content).toContain('SUMMARY:Entraînement local');
  // La requête de l’export couvre d’aujourd’hui au 31 août compris, avec le filtre de section.
  const { starts_at, ends_at } = range(today(), daysBetween(today(), nextAugust31()) + 1);
  const exported = fetchMock.mock.calls.map(([input]) => new URL(String(input), 'http://localhost')).find((url) => url.searchParams.get('starts_at') === starts_at);
  expect(exported?.searchParams.get('ends_at')).toBe(ends_at);
  expect(exported?.searchParams.get('section_id')).toBe('s');
  click.mockRestore();
});

it('sur téléphone, place Exporter tout à droite, après les vues Semaine et Mois', async () => {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: false, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
  open();
  const views = await screen.findByRole('group', { name: 'Vue du calendrier' });
  expect(views.nextElementSibling).toBe(screen.getByRole('button', { name: 'Exporter' }));
  expect(screen.getAllByRole('button', { name: 'Exporter' })).toHaveLength(1);
});

it('change le jour sélectionné de la semaine en cliquant sur un jour', async () => {
  open();
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  await within(calendar).findByRole('link', { name: /Entraînement local/ });
  // Le jour ancré (lundi) est sélectionné par défaut.
  expect(within(calendar).getByRole('region', { name: 'Événements du Lundi 12 octobre' })).toBeInTheDocument();
  await userEvent.click(within(calendar).getByRole('button', { name: 'Voir le Mercredi 14 octobre' }));
  const detail = within(calendar).getByRole('region', { name: 'Événements du Mercredi 14 octobre' });
  expect(within(detail).getByRole('link', { name: /Match fédéral/ })).toBeInTheDocument();
  expect(within(calendar).getByRole('button', { name: 'Voir le Mercredi 14 octobre' })).toHaveAttribute('aria-pressed', 'true');
  // Plus de bandeau des jours sur téléphone : la grille horaire s’y affiche aussi.
  expect(within(calendar).queryByRole('group', { name: 'Choisir un jour' })).not.toBeInTheDocument();
});

it('sélectionne un jour en cliquant n’importe où dans sa case du mois', async () => {
  open('/app/planning?semaine=2026-10-12&vue=mois');
  const month = await screen.findByRole('region', { name: 'Calendrier du mois' });
  await within(month).findByRole('button', { name: 'Mercredi 14 octobre, 3 événements' });
  // Un clic sur la case elle-même, hors du bouton de date et des événements.
  await userEvent.click(within(month).getByRole('region', { name: 'Jeudi 15 octobre' }));
  expect(screen.getByRole('region', { name: 'Événements du Jeudi 15 octobre' })).toBeInTheDocument();
  expect(within(month).getByRole('button', { name: 'Jeudi 15 octobre, 0 événement' })).toHaveAttribute('aria-pressed', 'true');
});

it('ouvre un événement du calendrier en sélectionnant son jour au passage', async () => {
  open('/app/planning?semaine=2026-10-12&vue=mois');
  const month = await screen.findByRole('region', { name: 'Calendrier du mois' });
  const cell = within(month).getByRole('region', { name: 'Mercredi 14 octobre' });
  const link = await within(cell).findByRole('link', { name: /Entraînement local/ });
  expect(link.getAttribute('href')).toMatch(/event=local/);
  expect(link.getAttribute('href')).toMatch(/jour=2026-10-14/);
  await userEvent.click(link);
  expect(await screen.findByRole('dialog', { name: 'Entraînement local' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Événements du Mercredi 14 octobre' })).toBeInTheDocument();
});

it('en vue semaine, un clic dans la colonne d’un jour le sélectionne', async () => {
  open();
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  await within(calendar).findByRole('link', { name: /Entraînement local/ });
  await userEvent.click(within(calendar).getByRole('region', { name: 'Vendredi 16 octobre' }));
  expect(within(calendar).getByRole('region', { name: 'Événements du Vendredi 16 octobre' })).toBeInTheDocument();
  // Ouvrir un événement sélectionne son jour plutôt que celui de la colonne cliquée avant.
  const event = within(calendar).getByRole('region', { name: 'Mercredi 14 octobre' });
  await userEvent.click(within(event).getByRole('link', { name: /Match fédéral/ }));
  expect(within(calendar).getByRole('region', { name: 'Événements du Mercredi 14 octobre' })).toBeInTheDocument();
});

it('filtre le planning par équipe organisatrice', async () => {
  open('/app/planning?semaine=2026-10-12', [{ ...events[0]!, team_ids: ['t1'] }, { ...events[1]!, team_ids: ['t2'] }]);
  const calendar = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  await within(calendar).findByRole('link', { name: /Entraînement local/ });
  expect(within(calendar).getByRole('link', { name: /Match fédéral/ })).toBeInTheDocument();
  await userEvent.selectOptions(await screen.findByLabelText('Équipe'), 't1');
  expect(within(calendar).getByRole('link', { name: /Entraînement local/ })).toBeInTheDocument();
  expect(within(calendar).queryByRole('link', { name: /Match fédéral/ })).not.toBeInTheDocument();
});

it('la grille suit les événements de la semaine et masque la partie après minuit', async () => {
  // Mercredi 20:00 → jeudi 01:00 (Paris) : grille de 20:00 à minuit ; la nuit du jeudi est masquée.
  open('/app/planning?semaine=2026-10-12', [{ ...events[0]!, starts_at: '2026-10-14T18:00:00Z', ends_at: '2026-10-14T23:00:00Z' }]);
  const week = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  expect(week.querySelector('.calendar-hours')).toHaveTextContent(/^20:0021:0022:0023:0000:00$/);
  const column = (name: string) => within(week).getByRole('region', { name });
  expect(within(column('Mercredi 14 octobre')).getByText('Entraînement local')).toBeInTheDocument();
  expect(column('Jeudi 15 octobre')).toHaveTextContent('Aucun événement');
});

it('dans la grille, le titre prend la hauteur de la carte et laisse la dernière ligne à l’horaire', async () => {
  // Fenêtre basse : heures à leur hauteur minimale (30 px), sans agrandissement à l’écran.
  vi.stubGlobal('innerHeight', 100);
  open();
  const week = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  // 2 h, soit 60 px : 3 lignes de titre de 12 px, l’horaire en dessous.
  const card = within(within(week).getByRole('region', { name: 'Mercredi 14 octobre' })).getByRole('link', { name: /Entraînement local/ });
  expect(card.style.getPropertyValue('--title-lines')).toBe('3');
  expect(titleLines(20, CARD_METRICS)).toBe(1);
});

it('calcule la plage de la semaine du début le plus tôt à la fin la plus tardive, en heures pleines', () => {
  const segment = (startMinute: number, endMinute: number, continuesBefore = false) => ({ event: events[0]! as never, day: '2026-10-14', startMinute, endMinute, continuesBefore, continuesAfter: false });
  expect(weekRange([segment(9 * 60 + 30, 11 * 60), segment(18 * 60, 21 * 60 + 15)])).toEqual({ start: 9 * 60, end: 22 * 60 });
  // La suite d’un événement de la veille ne fait pas commencer la grille à minuit.
  expect(weekRange([segment(0, 60, true), segment(19 * 60, 1440)])).toEqual({ start: 19 * 60, end: 1440 });
  expect(weekRange([])).toEqual(DEFAULT_RANGE);
});

it('la liste du jour sélectionné indique les équipes organisatrices, pas les sections', async () => {
  open('/app/planning?semaine=2026-10-12&jour=2026-10-14', [{ ...events[0]!, section_ids: ['s'] as never[], team_ids: ['t1', 't2'] }]);
  const detail = await screen.findByRole('region', { name: 'Événements du Mercredi 14 octobre' });
  const row = (await within(detail).findByRole('link', { name: /Entraînement local/ })).closest('li')!;
  await waitFor(() => expect(row).toHaveTextContent('Seniors M1, Seniors F1'));
  expect(row).not.toHaveTextContent('Section supprimée');
});

it('une carte de match garde sous son titre l’horaire et son début, « Début: 19h30 »', async () => {
  // Fenêtre basse : heures à leur hauteur minimale (30 px), sans agrandissement à l’écran.
  vi.stubGlobal('innerHeight', 100);
  open('/app/planning?semaine=2026-10-12', [{ ...events[1]!, kickoff_at: '2026-10-14T17:30:00Z' } as never]);
  const week = await screen.findByRole('region', { name: 'Calendrier de la semaine' });
  const card = await within(week).findByRole('link', { name: /Match fédéral/ });
  expect(within(card).getByText('Début: 19h30')).toHaveClass('calendar-kickoff');
  expect(card).not.toHaveTextContent('Coup d’envoi');
  // 2 h (60 px) : deux lignes réservées (horaire et début), 2 lignes de titre.
  expect(card.style.getPropertyValue('--title-lines')).toBe('2');
});
