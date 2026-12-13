import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterAll, afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { AuthApp } from '../auth/AuthApp';
const url = 'https://www.ffvbbeach.org/ffvbapp/resu/vbspo_calendrier.php?saison=2026/2027&codent=PTIDF92&poule=BRC';
const admin = { id: 'a', first_name: 'Admin', category: 'adult', active: true, roles: ['admin'] };
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;
let clubCode: string | null;
let linked: boolean;
let source: Record<string, unknown> | null;
let rejectCreation: boolean;
function reply(value: unknown) { return new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } }); }
function open() { render(<MemoryRouter initialEntries={['/app/administration?tab=ffvb']}><AuthApp /></MemoryRouter>); }
beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value() { this.setAttribute('open', ''); } });
  Object.defineProperty(HTMLDialogElement.prototype, 'close', { configurable: true, value() { this.removeAttribute('open'); } });
});
afterAll(() => { Reflect.deleteProperty(HTMLDialogElement.prototype, 'showModal'); Reflect.deleteProperty(HTMLDialogElement.prototype, 'close'); });
beforeEach(() => {
  clubCode = '0926620'; linked = true; source = null; rejectCreation = false; document.cookie = 'lsoc_csrf=csrf; path=/';
  fetchMock = vi.fn<typeof fetch>().mockImplementation(async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname;
    if (path.endsWith('/auth/me')) return reply(admin);
    if (path.endsWith('/users')) return reply([admin]);
    if (path.endsWith('/teams')) return reply([{ id: 't', name: 'Seniors M1', section_id: 's', referent_ids: ['a'] }]);
    if (path.endsWith('/sections')) return reply([{ id: 's', name: 'Seniors' }]);
    if (path.endsWith('/club')) { if (init?.method === 'PUT') clubCode = '0926620'; return reply({ club_code: clubCode }); }
    if (path.endsWith('/preview')) return reply({ season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', club_code: clubCode, candidates: [{ team_name: 'LSO COLOMBES', team_number: '6', team_id: linked ? 't' : null }], warning: null });
    if (path.endsWith('/sources') && init?.method === 'POST') { if (rejectCreation) return new Response(JSON.stringify({ detail: 'Référent devenu inactif' }), { status: 409 }); const body = JSON.parse(String(init.body)); source = { id: 'source', ...body, interval_minutes: body.interval_days * 1440, last_success_at: null }; return reply(source); }
    if (path.endsWith('/sources') || path.endsWith('/source')) return reply(path.endsWith('/source') ? {} : source ? [source] : []);
    return reply([]);
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => { vi.unstubAllGlobals(); document.cookie = 'lsoc_csrf=; Max-Age=0; path=/'; });
/** Déplie la carte d’une équipe pour afficher ses sources. */
async function expand(team = 'Seniors M1 (Seniors)') {
  await userEvent.click(await screen.findByRole('button', { name: new RegExp(team.replace(/[()]/g, '\\$&')) }));
}
it('crée directement depuis l’URL lorsque toutes les informations sont identifiées', async () => {
  open();
  await userEvent.type(await screen.findByLabelText('URL du calendrier FFVB'), url);
  await userEvent.clear(screen.getByLabelText('Fréquence de la nouvelle source (jours)'));
  await userEvent.type(screen.getByLabelText('Fréquence de la nouvelle source (jours)'), '7');
  await userEvent.click(screen.getByRole('button', { name: 'Créer depuis l’URL' }));
  await screen.findByText('Source enregistrée.');
  expect(fetchMock).toHaveBeenCalledWith('/api/v1/ffvb/sources', expect.objectContaining({ method: 'POST', body: JSON.stringify({ team_id: 't', season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', team_number: '6', team_name: 'LSO COLOMBES', club_code: '0926620', enabled: true, courts: null, before_minutes: null, after_minutes: null, interval_days: 7 }) }));
  expect(screen.queryByLabelText('Équipe locale')).not.toBeInTheDocument();
});
it('préremplit le formulaire si le rattachement local manque, avec le code du club grisé', async () => {
  linked = false; open();
  await userEvent.type(await screen.findByLabelText('URL du calendrier FFVB'), url);
  await userEvent.click(screen.getByRole('button', { name: 'Créer depuis l’URL' }));
  expect(await screen.findByLabelText('Saison')).toHaveValue('2026/2027');
  expect(screen.getByLabelText('Numéro d’équipe FFVB')).toHaveValue('6');
  expect(screen.getByLabelText('Nom d’équipe FFVB')).toHaveValue('LSO COLOMBES');
  expect(screen.getByLabelText('Code du club FFVB')).toBeDisabled();
  expect(screen.getByLabelText('Code du club FFVB')).toHaveValue('0926620');
  expect(fetchMock.mock.calls.filter(([input, init]) => String(input) === '/api/v1/ffvb/sources' && init?.method === 'POST')).toHaveLength(0);
  await userEvent.selectOptions(screen.getByLabelText('Équipe locale'), 't');
  await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));
  await screen.findByText('Source enregistrée.');
});
it('ouvre un formulaire vide avec « Ajouter une source », même après un préremplissage par URL', async () => {
  linked = false; open();
  const empty = () => {
    for (const label of ['Équipe locale', 'Saison', 'Entité FFVB', 'Poule', 'Numéro d’équipe FFVB', 'Nom d’équipe FFVB'])
      expect(screen.getByLabelText(label)).toHaveValue('');
    // Seul le code du club, défini une fois pour toutes, reste affiché.
    expect(screen.getByLabelText('Code du club FFVB')).toHaveValue('0926620');
  };
  // Actif une fois le code du club chargé (le panneau est alors remonté).
  await waitFor(() => expect(screen.getByRole('button', { name: 'Ajouter une source' })).toBeEnabled());
  await userEvent.click(screen.getByRole('button', { name: 'Ajouter une source' }));
  empty();
  await userEvent.type(screen.getByLabelText('URL du calendrier FFVB'), url);
  await userEvent.click(screen.getByRole('button', { name: 'Créer depuis l’URL' }));
  expect(await screen.findByLabelText('Saison')).toHaveValue('2026/2027');
  await userEvent.click(screen.getByRole('button', { name: 'Ajouter une source' }));
  empty();
});
it('paramètre le club une seule fois, puis affiche le champ désactivé', async () => {
  clubCode = null; open();
  await userEvent.click(await screen.findByRole('button', { name: 'Configurer le club' }));
  expect(screen.getByLabelText('Code du club FFVB')).not.toBeDisabled();
  await userEvent.click(screen.getByRole('button', { name: 'Enregistrer le code du club' }));
  await waitFor(() => expect(screen.getByLabelText('Code du club FFVB')).toBeDisabled());
  expect(screen.queryByRole('button', { name: 'Enregistrer le code du club' })).not.toBeInTheDocument();
});
it('conserve le formulaire prérempli si la création automatique est refusée', async () => {
  rejectCreation = true; open();
  await userEvent.type(await screen.findByLabelText('URL du calendrier FFVB'), url);
  await userEvent.click(screen.getByRole('button', { name: 'Créer depuis l’URL' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Référent devenu inactif');
  expect(screen.getByLabelText('Équipe locale')).toHaveValue('t');
  expect(screen.getByLabelText('Nom d’équipe FFVB')).toHaveValue('LSO COLOMBES');
});

it('règle les terrains et marges d’une source, vides pour suivre la configuration par défaut', async () => {
  source = { id: 'source', team_id: 't', season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', team_number: '6', team_name: 'LSO COLOMBES', club_code: '0926620', enabled: true, courts: null, before_minutes: 60, after_minutes: null, interval_minutes: 1440, interval_days: 1, last_success_at: null, last_error: null };
  open();
  // Sources groupées par équipe : la carte de l’équipe nomme ses compétitions, repliée.
  expect(await screen.findByText('Compétition : PTIDF92 · BRC')).toBeInTheDocument();
  expect(screen.queryByText('Réglages propres : 60 min avant')).not.toBeInTheDocument();
  await expand();
  expect(screen.getByText('Réglages propres : 60 min avant')).toBeInTheDocument();
  // Titre de chaque source dépliée : sa compétition (entité et poule avant le premier relevé).
  expect(screen.getByRole('heading', { name: 'PTIDF92 · BRC' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Modifier' }));
  expect(screen.getByLabelText('Marge avant le début (minutes)')).toHaveValue(60);
  await userEvent.type(screen.getByLabelText('Terrains réservés par match'), '2');
  await userEvent.clear(screen.getByLabelText('Marge avant le début (minutes)'));
  await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));
  await screen.findByText('Source enregistrée.');
  const call = fetchMock.mock.calls.find(([input, init]) => String(input).endsWith('/ffvb/sources/source') && init?.method === 'PUT');
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ courts: 2, before_minutes: null, after_minutes: null });
});

it('fait prendre tout le gymnase aux matchs d’une source, sans nombre de terrains', async () => {
  source = { id: 'source', team_id: 't', season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', team_number: '6', team_name: 'LSO COLOMBES', club_code: '0926620', enabled: true, courts: 3, before_minutes: null, after_minutes: null, interval_minutes: 1440, interval_days: 1, last_success_at: null, last_error: null };
  open();
  await expand();
  expect(await screen.findByText('Réglages propres : 3 terrains')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Modifier' }));
  await userEvent.click(screen.getByLabelText('Chaque match prend tout le gymnase'));
  expect(screen.queryByLabelText('Terrains réservés par match')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }));
  await screen.findByText('Source enregistrée.');
  const call = fetchMock.mock.calls.find(([input, init]) => String(input).endsWith('/ffvb/sources/source') && init?.method === 'PUT');
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({ courts: 0 });
});

it('supprime une source et ses matchs après confirmation', async () => {
  source = { id: 'source', team_id: 't', season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', team_number: '6', team_name: 'LSO COLOMBES', club_code: '0926620', enabled: true, courts: null, before_minutes: null, after_minutes: null, interval_minutes: 1440, interval_days: 1, last_success_at: null, last_error: null };
  open();
  await expand();
  await userEvent.click(await screen.findByRole('button', { name: 'Supprimer' }));
  const dialog = await screen.findByRole('dialog', { name: /Supprimer la source Seniors M1 \(Seniors\) · PTIDF92 · BRC \(équipe FFVB LSO COLOMBES n°6\)/ });
  await userEvent.click(within(dialog).getByRole('button', { name: 'Supprimer la source' }));
  expect(await screen.findByText('Source supprimée avec tous ses matchs.')).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith('/api/v1/ffvb/sources/source', expect.objectContaining({ method: 'DELETE' }));
});

it('nomme chaque compétition, passe de l’une à l’autre en onglets et synchronise une équipe ou tout', async () => {
  const base = { team_number: '1', team_name: 'LSO COLOMBES 1', club_code: '0926620', enabled: true, courts: null, before_minutes: null, after_minutes: null, interval_minutes: 1440, interval_days: 1, last_success_at: null, last_error: null };
  const list = [
    { ...base, id: 'league', team_id: 't', season: '2026/2027', entity: 'LIIDF', pool: '2MC', standings_title: '2MC - CHAMPIONNAT REGIONAL 2 SENIOR MASCULIN' },
    { ...base, id: 'cup', team_id: 't', season: '2026/2027', entity: 'COUPE', pool: 'CDF', standings_title: null, before_minutes: 45 },
    { ...base, id: 'other', team_id: 'u', season: '2026/2027', entity: 'PTIDF92', pool: 'BRC', team_name: 'LSO COLOMBES', team_number: '6' },
  ];
  const synced: string[] = [];
  const previous = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => {
    const path = new URL(String(input), 'http://localhost').pathname;
    if (path.endsWith('/teams')) return reply([{ id: 't', name: 'Seniors M1', section_id: 's', referent_ids: ['a'] }, { id: 'u', name: 'Loisir 1', section_id: 's', referent_ids: ['a'] }]);
    if (path.endsWith('/ffvb/sources') && (init?.method ?? 'GET') === 'GET') return reply(list);
    const sync = path.match(/\/ffvb\/sources\/([^/]+)\/sync$/);
    if (sync) { synced.push(sync[1]!); return reply(list.find((item) => item.id === sync[1])); }
    return previous(input, init);
  });
  open();
  // Une carte par équipe, par ordre alphabétique, repliée.
  const team = await screen.findByRole('region', { name: 'Seniors M1 (Seniors)' });
  expect([...document.querySelectorAll('.admin-source-toggle')].map((button) => [button.textContent, button.getAttribute('aria-expanded')])).toEqual([['▸ Loisir 1 (Seniors)', 'false'], ['▸ Seniors M1 (Seniors)', 'false']]);
  expect(team).toHaveTextContent('2 compétitions : 2MC - CHAMPIONNAT REGIONAL 2 SENIOR MASCULIN, COUPE · CDF');
  // Dépliée : toutes ses sources, chacune titrée par sa compétition (intitulé FFVB, à défaut entité et poule).
  await expand();
  expect(within(team).getAllByRole('heading', { level: 4 }).map((heading) => heading.textContent)).toEqual(['2MC - CHAMPIONNAT REGIONAL 2 SENIOR MASCULIN', 'COUPE · CDF']);
  // Un clic n’importe où sur l’encart de l’équipe la replie, puis la déplie.
  const header = team.querySelector('.admin-source-header') as HTMLElement;
  await userEvent.click(within(header).getByText(/2 compétitions/));
  expect(within(team).queryByRole('heading', { name: 'COUPE · CDF' })).not.toBeInTheDocument();
  await userEvent.click(header);
  const cup = within(team).getByRole('heading', { name: 'COUPE · CDF' }).closest('article')!;
  // Modifier : un onglet par compétition de l’équipe, celle de la carte sélectionnée.
  await userEvent.click(within(cup).getByRole('button', { name: 'Modifier' }));
  const tabs = screen.getByRole('group', { name: 'Compétitions de Seniors M1 (Seniors)' });
  expect(within(tabs).getAllByRole('button').map((tab) => tab.textContent)).toEqual(['2MC - CHAMPIONNAT REGIONAL 2 SENIOR MASCULIN', 'COUPE · CDF']);
  expect(within(tabs).getByRole('button', { name: 'COUPE · CDF' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByLabelText('Poule')).toHaveValue('CDF');
  expect(screen.getByLabelText('Marge avant le début (minutes)')).toHaveValue(45);
  await userEvent.click(within(tabs).getByRole('button', { name: '2MC - CHAMPIONNAT REGIONAL 2 SENIOR MASCULIN' }));
  expect(screen.getByLabelText('Poule')).toHaveValue('2MC');
  expect(screen.getByLabelText('Marge avant le début (minutes)')).toHaveValue(null);
  // Synchroniser, sur la carte de l’équipe : toutes ses compétitions, pas celles des autres.
  await userEvent.click(within(team).getByRole('button', { name: 'Synchroniser' }));
  expect(await screen.findByText('Synchronisation réussie des 2 compétitions de l’équipe.')).toBeInTheDocument();
  // Synchroniser ne replie pas l’équipe.
  expect(within(team).getByRole('heading', { name: 'COUPE · CDF' })).toBeInTheDocument();
  expect(synced).toEqual(['league', 'cup']);
  // Tout synchroniser : toutes les sources du club.
  synced.length = 0;
  await userEvent.click(screen.getByRole('button', { name: 'Tout synchroniser' }));
  expect(await screen.findByText('Synchronisation réussie des 3 sources.')).toBeInTheDocument();
  expect(synced).toEqual(['league', 'cup', 'other']);
});
