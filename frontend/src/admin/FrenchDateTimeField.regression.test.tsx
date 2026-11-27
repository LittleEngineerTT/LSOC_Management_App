import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, it } from 'vitest';
import { FrenchDateTimeField } from './FrenchDateTimeField';

function Field({ initial = '' }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return <><FrenchDateTimeField id="start" label="Du" value={value} onChange={setValue} required /><output aria-label="ISO">{value}</output></>;
}

const picker = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Choisir la date et l’heure de Du' }));
  return screen.getByRole('dialog');
};

it('accepte une saisie ISO complète puis affiche le jour en français', async () => {
  render(<Field />);
  await userEvent.type(screen.getByLabelText('Du'), '2026-10-20T18:30');
  await userEvent.tab();
  expect(screen.getByLabelText('Du')).toHaveValue('20/10/2026 18:30');
  expect(screen.getByLabelText('ISO')).toHaveTextContent('2026-10-20T18:30');
});

it('conserve l’heure choisie avant la date et propose tous les horaires', async () => {
  render(<Field />);
  const dialog = await picker();
  expect(within(dialog).getByLabelText('Heure de Du').querySelectorAll('option')).toHaveLength(24);
  expect([...within(dialog).getByLabelText('Minutes de Du').querySelectorAll('option')].map((option) => option.textContent)).toEqual(['00', '15', '30', '45']);
  await userEvent.selectOptions(within(dialog).getByLabelText('Heure de Du'), '23');
  await userEvent.selectOptions(within(dialog).getByLabelText('Minutes de Du'), '45');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Valider' }));
  await userEvent.type(screen.getByLabelText('Du'), '31/12/2026');
  expect(screen.getByLabelText('ISO')).toHaveTextContent('2026-12-31T23:45');
});

it('refuse un jour inexistant et conserve les changements d’heure pour la validation Paris', async () => {
  render(<Field initial="2026-03-29T02:30" />);
  expect(screen.getByLabelText('ISO')).toHaveTextContent('2026-03-29T02:30');
  await userEvent.clear(screen.getByLabelText('Du'));
  await userEvent.type(screen.getByLabelText('Du'), '31/02/2026');
  expect(screen.getByLabelText('Du')).toBeInvalid();
  expect(screen.getByLabelText('ISO')).toBeEmptyDOMElement();
});

it('n’altère pas un horaire existant hors quart d’heure', async () => {
  render(<Field initial="2026-10-20T20:10" />);
  expect(screen.getByLabelText('Du')).toHaveValue('20/10/2026 20:10');
  const dialog = await picker();
  expect(within(dialog).getByLabelText('Minutes de Du')).toHaveValue('10');
  expect([...within(dialog).getByLabelText('Minutes de Du').querySelectorAll('option')].map((option) => option.textContent)).toEqual(['00', '10', '15', '30', '45']);
  expect(screen.getByLabelText('ISO')).toHaveTextContent('2026-10-20T20:10');
});
