import { expect, test, type Page } from '@playwright/test';

const frenchMonths = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'];
/** Choisit une date dans le calendrier français (bouton « Choisir la date de … », ou « Choisir la date et l’heure de … »), quel que soit le mois affiché à l’ouverture ; le calendrier d’un champ date et heure reste ouvert sur le choix de l’heure. */
async function pickDate(page: Page, label: string, iso: string) {
  const [year, month, day] = iso.split('-').map(Number) as [number, number, number];
  await page.getByRole('button', { name: new RegExp(`^Choisir la date (et l’heure )?de ${label}$`) }).click();
  const panel = page.getByRole('dialog').filter({ has: page.getByRole('grid') });
  const target = year * 12 + month - 1;
  for (let step = 0; step < 240; step += 1) {
    const title = panel.locator('strong');
    // textContent : innerText suit le text-transform CSS (titre en majuscules).
    const current = ((await title.textContent()) ?? '').trim().toLowerCase();
    const [name, shownYear] = current.split(' ');
    const shown = Number(shownYear) * 12 + frenchMonths.indexOf(name!);
    if (shown === target) break;
    await panel.getByRole('button', { name: shown < target ? 'Mois suivant' : 'Mois précédent', exact: true }).click();
    // Attendre le nouveau mois avant de relire le titre, sinon la boucle repart sur l’ancien.
    await expect(title).not.toHaveText(current);
  }
  await panel.getByRole('button', { name: new RegExp(`^\\S+ ${day} ${frenchMonths[month - 1]} ${year}$`) }).click();
}

/** Date puis heure d’un champ date et heure, dans son calendrier, refermé par « Valider ». */
async function pickDateTime(page: Page, label: string, iso: string, hour: string, minute: string) {
  await pickDate(page, label, iso);
  const panel = page.getByRole('dialog').filter({ has: page.getByRole('grid') });
  await panel.getByLabel(`Heure de ${label}`, { exact: true }).selectOption(hour);
  await panel.getByLabel(`Minutes de ${label}`, { exact: true }).selectOption(minute);
  await panel.getByRole('button', { name: 'Valider', exact: true }).click();
}

type Row = Record<string, unknown>;
async function prepare(page: Page) {
  const calls: { path: string; method: string; body: Row; query: URLSearchParams }[] = [];
  const account = { id: 'admin', username: 'admin', first_name: 'Admin', roles: ['admin'], active: true, email: null };
  const base = { section_ids: ['s'], gymnasium_id: 'g', location: '', courts: 1, referent_ids: ['admin'], direct_edit: false, cancelled: false, version: 1, registration_section_ids: [], registration_team_ids: [], registration_limit: null, registration_count: 0, starts_at: '2026-10-14T16:00:00Z', ends_at: '2026-10-14T18:00:00Z' };
  const events = [
    { ...base, id: 'local', title: 'Entraînement local', kind: 'training', ffvb_match_id: null },
    { ...base, id: 'ffvb', title: 'Match fédéral', kind: 'match', ffvb_match_id: 'm', kickoff_at: '2026-10-14T17:00:00Z' },
    { ...base, id: 'friendly', title: 'Match amical local', kind: 'match', ffvb_match_id: null },
  ];
  const blocks: Row[] = [];
  await page.context().addCookies([{ name: 'lsoc_csrf', value: 'test-csrf', domain: 'localhost', path: '/' }]);
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace('/api/v1', '');
    const method = request.method();
    const body = (request.postDataJSON() ?? {}) as Row;
    calls.push({ path, method, body, query: url.searchParams });
    const reply = (value: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(value) });
    if (path === '/auth/me') return reply(account);
    if (path === '/sections') return reply([{ id: 's', name: 'Loisir' }]);
    if (path === '/gymnasiums') return reply([{ id: 'g', name: 'Paré', capacity: 3 }]);
    if (path === '/users') return reply([account]);
    if (path === '/events') return reply(events);
    if (path === '/events/local') return reply(events[0]);
    if (path.endsWith('/registrations')) return reply({ open: false, eligible: false, registrations: [], count: 0, limit: null });
    if (path.endsWith('/history')) return reply([]);
    if (path === '/availability-block-groups' && method === 'POST') {
      expect(request.headers()['x-csrf-token']).toBe('test-csrf');
      const created = (body.gymnasium_ids as string[]).map((gymnasium_id) => ({ id: `block-${gymnasium_id}`, group_id: 'group', gymnasium_id, ...body }));
      blocks.push(...created);
      return reply(created, 201);
    }
    if (path === '/availability-blocks') return reply(blocks);
    if (path === '/gymnasiums/g/availability') return reply({ capacity: 3, segments: [{ starts_at: url.searchParams.get('starts_at'), ends_at: url.searchParams.get('ends_at'), occupied: 1, available: 2, excess: 0 }] });
    if (path === '/ffvb/club') return reply({ club_code: '0926620' });
    if (path === '/ffvb/defaults') return reply({ before_minutes: 75, after_minutes: 150, courts: 3 });
    return reply([]);
  });
  return calls;
}

test('les calendriers Début et Fin d’une indisponibilité : date française et heures complètes', async ({ page }) => {
  const calls = await prepare(page);
  await page.goto('/app/administration?tab=blocks');
  // La consultation des disponibilités d’un gymnase a été retirée de l’onglet.
  await expect(page.getByLabel('Gymnase à consulter')).toHaveCount(0);
  await page.getByRole('button', { name: 'Ajouter une indisponibilité' }).click();
  await page.getByLabel('Motif', { exact: true }).fill('Travaux');
  await page.getByRole('group', { name: 'Gymnases' }).getByRole('checkbox').last().check();
  // Date et heure dans le même calendrier ; la saisie affiche les deux.
  await pickDateTime(page, 'Début', '2026-10-20', '19', '45');
  await expect(page.getByLabel('Début (Europe/Paris)', { exact: true })).toHaveValue('20/10/2026 19:45');
  // La fin reprend les minutes du début : on les remet à zéro.
  await pickDateTime(page, 'Fin', '2026-10-20', '21', '00');
  await expect(page.getByLabel('Fin (Europe/Paris)', { exact: true })).toHaveValue('20/10/2026 21:00');
  await page.getByRole('button', { name: 'Créer', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Travaux' })).toBeVisible();
  expect(calls.find((item) => item.path === '/availability-block-groups' && item.method === 'POST')?.body).toMatchObject({ gymnasium_ids: ['g'], starts_at: '2026-10-20T17:45:00.000Z', ends_at: '2026-10-20T19:00:00.000Z' });
});

test('calendrier semaine et mois : couleurs, filtres, sélection et détail conservé', async ({ page }) => {
  await prepare(page);
  await page.goto('/app/planning?semaine=2026-10-12');
  const calendar = page.getByRole('region', { name: 'Calendrier de la semaine' });
  // Un clic sur l’en-tête du mercredi dans la grille le sélectionne (ordinateur et téléphone).
  await calendar.getByRole('button', { name: 'Voir le Mercredi 14 octobre', exact: true }).click();
  await expect(page).toHaveURL(/jour=2026-10-14/);
  // Grille horaire et liste du jour choisi : seule une carte visible compte.
  const entry = (name: RegExp) => calendar.locator('.calendar-event, .club-event').filter({ hasText: name, visible: true });
  await expect(entry(/Entraînement local/).first()).toHaveClass(/origin-local/);
  await expect(entry(/Match fédéral/).first()).toHaveClass(/origin-ffvb/);
  await expect(entry(/Match amical local/).first()).toHaveClass(/origin-local/);
  // Le filtre « Origine des événements » a été retiré : la couleur suffit à distinguer l’origine.
  await expect(page.getByLabel('Origine des événements')).toHaveCount(0);
  await page.getByRole('button', { name: 'Mois', exact: true }).click();
  const month = page.getByRole('region', { name: 'Calendrier du mois' });
  await month.getByRole('button', { name: /^Mercredi 14 octobre, \d+ événements$/ }).click();
  await page.locator('.calendar-selected-day').getByRole('link', { name: /Entraînement local/ }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await expect(page).toHaveURL(/event=/);
  await expect(page).toHaveURL(/vue=mois/);
});

test('calendrier et formulaire des bornes restent utilisables de 320 à 2560 px', async ({ page }, info) => {
  test.skip(info.project.name !== 'desktop', 'Matrice exécutée une fois.');
  test.setTimeout(150_000);
  await prepare(page);
  for (const [width, height] of [[320,568],[360,800],[390,844],[430,932],[768,1024],[1024,768],[1440,900],[1920,1080],[2560,1440]] as const) {
    await page.setViewportSize({ width, height });
    for (const view of ['semaine', 'mois']) {
      await page.goto(`/app/planning?semaine=2026-10-12&vue=${view}`);
      await expect(page.getByRole('heading', { name: 'Planning du club' })).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${view} ${width}px`).toBe(true);
    }
    await page.goto('/app/administration?tab=blocks');
    await page.getByRole('button', { name: 'Ajouter une indisponibilité' }).click();
    await expect(page.getByRole('button', { name: 'Choisir la date et l’heure de Début', exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Bornes ${width}px`).toBe(true);
  }
  for (const [device, viewport] of [['desktop', {width:1440,height:900}], ['mobile', {width:390,height:844}]] as const) {
    await page.setViewportSize(viewport);
    await page.goto('/app/planning?semaine=2026-10-12&vue=mois');
    await page.getByRole('button', { name: 'Mercredi 14 octobre, 3 événements', exact: true }).click();
    await page.screenshot({path:`.cache/previews/calendar-month-${device}.png`,fullPage:true});
    await page.goto('/app/administration?tab=blocks');
    await page.getByRole('button', { name: 'Ajouter une indisponibilité' }).click();
    await pickDate(page, 'Début', '2026-10-20');
    await page.screenshot({path:`.cache/previews/french-dates-${device}.png`,fullPage:true});
  }
});
