import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { expect, it } from 'vitest';
import { FrenchDateTimeField } from './FrenchDateTimeField';

function Field({ initial = '' }: { initial?: string }) {
  const [value, setValue] = useState(initial);
  return <><FrenchDateTimeField id="from" label="Du" value={value} onChange={setValue} required /><output aria-label="Valeur interne">{value}</output></>;
}

it('affiche la date et l’heure dans la saisie, le calendrier sur la même ligne', () => {
  render(<Field initial="2026-10-20T18:30" />);
  const input = screen.getByLabelText('Du');
  expect(input).toHaveValue('20/10/2026 18:30');
  // Saisie et bouton du calendrier côte à côte, sans contrôle d’heure séparé.
  const row = input.closest('.admin-date-controls')!;
  expect(within(row as HTMLElement).getByRole('button', { name: 'Choisir la date et l’heure de Du' })).toBeInTheDocument();
  expect(screen.queryByLabelText('Heure de Du')).not.toBeInTheDocument();
});

it('choisit le jour puis l’heure dans le même calendrier, fermé par Valider', async () => {
  render(<Field initial="2026-10-20T18:30" />);
  await userEvent.click(screen.getByRole('button', { name: 'Choisir la date et l’heure de Du' }));
  const dialog = screen.getByRole('dialog', { name: 'octobre 2026' });
  expect(within(dialog).getByLabelText('Heure de Du')).toHaveValue('18');
  expect(within(dialog).getByLabelText('Minutes de Du')).toHaveValue('30');
  // Le jour choisi s’applique sans fermer le calendrier : l’heure reste à choisir.
  await userEvent.click(within(dialog).getByRole('button', { name: 'jeudi 22 octobre 2026' }));
  expect(screen.getByRole('dialog')).toBeInTheDocument();
  await userEvent.selectOptions(within(dialog).getByLabelText('Heure de Du'), '21');
  await userEvent.selectOptions(within(dialog).getByLabelText('Minutes de Du'), '45');
  expect(screen.getByLabelText('Valeur interne')).toHaveTextContent('2026-10-22T21:45');
  await userEvent.click(within(dialog).getByRole('button', { name: 'Valider' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Du')).toHaveValue('22/10/2026 21:45');
});

it('convertit la saisie jj/mm/aaaa hh:mm au format technique', async () => {
  render(<Field />);
  await userEvent.type(screen.getByLabelText('Du'), '25/12/2026 19:15');
  expect(screen.getByLabelText('Valeur interne')).toHaveTextContent('2026-12-25T19:15');
  await userEvent.clear(screen.getByLabelText('Du'));
  await userEvent.type(screen.getByLabelText('Du'), '26/12/2026 à 8h30');
  expect(screen.getByLabelText('Valeur interne')).toHaveTextContent('2026-12-26T08:30');
});

it('garde l’heure du champ pour une date tapée seule, puis l’affiche en quittant la saisie', async () => {
  render(<Field initial="2026-10-20T18:30" />);
  await userEvent.clear(screen.getByLabelText('Du'));
  await userEvent.type(screen.getByLabelText('Du'), '25/12/2026');
  expect(screen.getByLabelText('Du')).toHaveValue('25/12/2026');
  expect(screen.getByLabelText('Valeur interne')).toHaveTextContent('2026-12-25T18:30');
  await userEvent.tab();
  expect(screen.getByLabelText('Du')).toHaveValue('25/12/2026 18:30');
});
