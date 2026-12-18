import { useState } from 'react';
import { useAdmin, useResource } from './data';
import type { Block } from './types';
import { dateLabel, interval, toLocal } from './time';
import {
  checked,
  Confirm,
  Empty,
  EntityForm,
  LoadState,
  Notice,
  PanelHeading,
  num,
  str,
  type FormField,
} from './ui';

/** Indisponibilités créées ensemble pour plusieurs gymnases : gérées d’un bloc. */
interface BlockGroup {
  id: string;
  title: string;
  starts_at: string;
  ends_at: string;
  courts: number;
  whole_gym: boolean;
  gymnasium_ids: string[];
}

function groupBlocks(blocks: Block[]): BlockGroup[] {
  const groups = new Map<string, BlockGroup>();
  for (const block of blocks) {
    const id = block.group_id || block.id;
    const group = groups.get(id);
    if (group) group.gymnasium_ids.push(block.gymnasium_id);
    else
      groups.set(id, {
        id,
        title: block.title,
        starts_at: block.starts_at,
        ends_at: block.ends_at,
        courts: block.courts,
        whole_gym: block.whole_gym ?? false,
        gymnasium_ids: [block.gymnasium_id],
      });
  }
  return [...groups.values()];
}

export function BlocksPanel() {
  const { api, catalog } = useAdmin();
  const result = useResource<Block>('/availability-blocks', true);
  const [editing, setEditing] = useState<BlockGroup | 'new' | null>(null);
  const [removing, setRemoving] = useState<BlockGroup | null>(null);
  const [notice, setNotice] = useState('');
  const groups = groupBlocks(result.data ?? []);
  const gymName = (id: string) =>
    catalog.gymnasiums.find((gym) => gym.id === id)?.name ?? 'Gymnase supprimé';
  // « Tous les gymnases » quand le groupe couvre chacun des gymnases du club.
  const gymsLabel = (ids: string[]) =>
    ids.length > 1 && catalog.gymnasiums.every((gym) => ids.includes(gym.id))
      ? 'Tous les gymnases'
      : ids
          .map(gymName)
          .sort((a, b) => a.localeCompare(b, 'fr'))
          .join(', ');
  const fields: FormField[] = [
    { name: 'title', label: 'Motif', required: true, maxLength: 200 },
    {
      name: 'gymnasium_ids',
      label: 'Gymnases',
      type: 'choices',
      all: true,
      options: catalog.gymnasiums.map((gym) => ({ value: gym.id, label: gym.name })),
      hint: 'Un ou plusieurs gymnases, ou tous pour un jour férié ; l’indisponibilité se modifie et se supprime ensuite d’un bloc.',
    },
    { name: 'starts_at', label: 'Début (Europe/Paris)', type: 'datetime-fr', required: true },
    {
      name: 'ends_at',
      label: 'Fin (Europe/Paris)',
      type: 'datetime-fr',
      required: true,
      after: { name: 'starts_at', minutes: 120 },
    },
    {
      name: 'whole_gym',
      label: 'Gymnase entier',
      type: 'checkbox',
      hint: 'Ferme tous les terrains de chaque gymnase, selon sa capacité.',
    },
    {
      name: 'courts',
      label: 'Terrains indisponibles',
      type: 'number',
      min: 1,
      max: 100,
      required: true,
      hiddenWhen: 'whole_gym',
    },
  ];
  const item = editing && editing !== 'new' ? editing : null;
  return (
    <>
      <PanelHeading
        title="Indisponibilités"
        description="Réservez une fermeture partielle ou totale d’un ou plusieurs gymnases."
      >
        <button className="admin-button primary" onClick={() => setEditing('new')}>
          Ajouter une indisponibilité
        </button>
      </PanelHeading>
      <LoadState result={result} />
      {notice && <Notice>{notice}</Notice>}
      {!catalog.gymnasiums.length && <p className="admin-hint">Créez d’abord un gymnase.</p>}
      {editing && (
        <EntityForm
          key={item?.id ?? 'new'}
          title={item ? 'Modifier l’indisponibilité' : 'Nouvelle indisponibilité'}
          fields={fields}
          initial={{
            title: item?.title ?? '',
            gymnasium_ids: item?.gymnasium_ids ?? [],
            starts_at: toLocal(item?.starts_at),
            ends_at: toLocal(item?.ends_at),
            whole_gym: item?.whole_gym ?? false,
            courts: item && !item.whole_gym ? String(item.courts) : '1',
          }}
          submit={item ? 'Enregistrer' : 'Créer'}
          onCancel={() => setEditing(null)}
          onSave={async (values, signal) => {
            const gyms = Array.isArray(values.gymnasium_ids) ? values.gymnasium_ids : [];
            if (!gyms.length) throw new Error('Choisissez au moins un gymnase.');
            const whole = checked(values, 'whole_gym');
            await api.request(
              item ? `/availability-block-groups/${item.id}` : '/availability-block-groups',
              item ? 'PUT' : 'POST',
              {
                title: str(values, 'title'),
                gymnasium_ids: gyms,
                whole_gym: whole,
                courts: whole ? null : num(values, 'courts'),
                ...interval(str(values, 'starts_at'), str(values, 'ends_at')),
              },
              signal,
            );
            setEditing(null);
            setNotice(
              'Indisponibilité enregistrée. Les éventuels dépassements ont été signalés aux administrateurs.',
            );
            result.reload();
          }}
        />
      )}
      {result.loaded && !groups.length && <Empty>Aucune indisponibilité enregistrée.</Empty>}
      <div className="admin-list">
        {groups.map((group) => (
          <article className="admin-row" key={group.id}>
            <div className="admin-row-copy">
              <h3>{group.title}</h3>
              <p>
                {gymsLabel(group.gymnasium_ids)} ·{' '}
                {group.whole_gym ? 'gymnase entier' : `${group.courts} terrain(s)`}
              </p>
              <p>
                {dateLabel(group.starts_at)} → {dateLabel(group.ends_at)}
              </p>
            </div>
            <div className="admin-actions">
              <button className="admin-button" onClick={() => setEditing(group)}>
                Modifier
              </button>
              <button className="admin-button danger" onClick={() => setRemoving(group)}>
                Supprimer
              </button>
            </div>
          </article>
        ))}
      </div>
      {removing && (
        <Confirm
          title="Supprimer cette indisponibilité ?"
          label="Confirmer la suppression"
          onClose={() => setRemoving(null)}
          onConfirm={async (signal) => {
            await api.request(
              `/availability-block-groups/${removing.id}`,
              'DELETE',
              undefined,
              signal,
            );
            result.reload();
            if (item?.id === removing.id) setEditing(null);
          }}
        >
          <p>
            Les terrains réservés par « {removing.title} » ({gymsLabel(removing.gymnasium_ids)})
            redeviendront disponibles.
          </p>
        </Confirm>
      )}
    </>
  );
}
