import { useState } from 'react';
import { AdminError } from '../admin/api';
import { fromLocal, toLocal } from '../admin/time';
import type { Event } from '../admin/types';
import {
  Confirm,
  EntityForm,
  checked,
  choices,
  num,
  referentOptions,
  str,
  type FormField,
  type FormValues,
} from '../admin/ui';
import { timeRange } from './calendar';
import {
  openToRegistrations,
  schedule,
  scheduleFields,
  scheduleInitial,
  presetValues,
  recurrenceField,
  type SlotPreset,
} from './schedule';
import { sectionGroups, useClub } from './context';
import { kindLabels } from './events';
import { QuotaEditor, parseQuotas, quotaDrafts, sameQuotas, type QuotaDraft } from './QuotaEditor';

type Scope = 'event' | 'following';
interface CapacityProblem {
  segments: { starts_at: string; ends_at: string; occupied: number; excess: number }[];
}
function capacityProblem(error: unknown): CapacityProblem | null {
  if (!(error instanceof AdminError) || error.status !== 409) return null;
  const detail = error.detail as {
    code?: string;
    segments?: CapacityProblem['segments'];
    events?: { segments: CapacityProblem['segments'] }[];
  } | null;
  if (detail?.code !== 'capacity_exceeded') return null;
  return { segments: detail.segments ?? detail.events?.flatMap((item) => item.segments) ?? [] };
}
function registrationLimit(values: FormValues): number | null {
  return str(values, 'registration_limit') ? num(values, 'registration_limit') : null;
}
function sameList(left: string[], right: string[]) {
  return [...left].sort().join() === [...right].sort().join();
}

/** Création (admin) ou modification d’un événement selon les droits effectifs. */
export function EventEditor({
  event,
  defaultDay,
  preset,
  onDone,
  onCancel,
}: {
  event?: Event;
  defaultDay?: string;
  /** Créneau choisi dans la recherche de créneau. */
  preset?: SlotPreset;
  onDone: (message: string, event?: Event) => void;
  onCancel: () => void;
}) {
  const { api, admin, account, sections, teams, gymnasiums, users, positions } = useClub();
  const [quotas, setQuotas] = useState<QuotaDraft[]>(() => quotaDrafts(event?.registration_quotas));
  const [capacity, setCapacity] = useState<CapacityProblem | null>(null);
  const [force, setForce] = useState(false);
  const [acknowledge, setAcknowledge] = useState(false);
  const [scope, setScope] = useState<Scope>('event');
  const [includeExceptions, setIncludeExceptions] = useState(false);
  // Événement sans section ni équipe organisatrice : enregistré après confirmation.
  const [unorganized, setUnorganized] = useState<FormValues | null>(null);
  const ffvb = !!event?.ffvb_match_id;
  // « Gymnase entier » : tous les terrains du gymnase choisi, selon sa capacité.
  const gymCapacity = (id: string) => gymnasiums.find((gym) => gym.id === id)?.capacity ?? 0;
  const direct = admin || (!!event && event.referent_ids.includes(account.id) && event.direct_edit);
  const gymOptions = gymnasiums.map((gym) => ({
    value: gym.id,
    label: `${gym.name} (${gym.capacity} terrain${gym.capacity > 1 ? 's' : ''})`,
  }));
  // Création : les champs moins courants sont repliés en sections.
  const group = (name: string) => (event ? undefined : name);
  const fields: FormField[] = [
    ...(!event ? [recurrenceField()] : []),
    { name: 'title', label: 'Titre', required: true, maxLength: 200 },
    {
      name: 'description',
      label: 'Description',
      type: 'textarea' as const,
      maxLength: 2000,
      hint: 'Contenu de la séance, matériel, consignes… Visible par tous les membres.',
    },
    ...(!event
      ? [
          {
            name: 'kind',
            label: 'Type',
            type: 'select' as const,
            required: true,
            options: Object.entries(kindLabels).map(([value, label]) => ({ value, label })),
          },
        ]
      : []),
    ...(admin
      ? [
          {
            name: 'section_ids',
            memberName: 'team_ids',
            label: 'Sections et équipes organisatrices',
            type: 'groups' as const,
            all: true,
            groups: sectionGroups(sections, teams),
            hint: 'Cochez une section concernée, ou dépliez-la pour choisir ses équipes organisatrices ; la section d’une équipe cochée est ajoutée automatiquement. Facultatif si l’événement est ouvert aux inscriptions.',
          },
        ]
      : []),
    ...(!ffvb || admin
      ? [
          {
            name: 'gymnasium_id',
            label: 'Gymnase du club',
            type: 'select' as const,
            options: gymOptions,
            hint: 'Laissez « Choisir… » pour un lieu extérieur, sans réservation de terrain.',
          },
          { name: 'location', label: 'Lieu extérieur', maxLength: 200 },
        ]
      : []),
    ...(ffvb
      ? admin
        ? [
            {
              name: 'kickoff_at',
              label: 'Début',
              type: 'datetime-fr' as const,
              required: true,
            },
            {
              name: 'before_minutes',
              label: 'Réservation avant (minutes)',
              type: 'number' as const,
              min: 0,
              max: 1440,
            },
            {
              name: 'after_minutes',
              label: 'Réservation après (minutes)',
              type: 'number' as const,
              min: 1,
              max: 1440,
            },
          ]
        : []
      : event
        ? [
            {
              name: 'starts_at',
              label: 'Début',
              type: 'datetime-fr' as const,
              required: true,
            },
            {
              name: 'ends_at',
              label: 'Fin',
              type: 'datetime-fr' as const,
              required: true,
              after: { name: 'starts_at', minutes: 120 },
            },
          ]
        : scheduleFields()),
    ffvb
      ? {
          name: 'whole_gym',
          label: 'Le match prend tout le gymnase',
          type: 'checkbox' as const,
          hint: 'Réserve tous les terrains du gymnase, selon sa capacité, sans alerte de dépassement.',
        }
      : {
          name: 'whole_gym',
          label: 'Gymnase entier',
          type: 'checkbox' as const,
          hint: 'Occupe tous les terrains du gymnase choisi, selon sa capacité.',
        },
    {
      name: ffvb ? 'match_courts' : 'courts',
      label: ffvb ? 'Terrains réservés pour le match' : 'Terrains occupés',
      type: 'number',
      min: ffvb ? 1 : 0,
      max: 100,
      required: true,
      hint: ffvb ? undefined : 'Au moins un terrain dans un gymnase du club, zéro à l’extérieur.',
      hiddenWhen: 'whole_gym',
    },
    ...(admin
      ? [
          {
            name: 'referent_ids',
            group: group('Référents'),
            label: 'Référents',
            type: 'choices' as const,
            hint: 'Au moins un, parmi les coachs et administrateurs ; chacun a les mêmes droits sur l’événement.',
            options: referentOptions(users, event?.referent_ids ?? []),
          },
          {
            name: 'direct_edit',
            group: group('Référents'),
            label: 'Les référents peuvent modifier sans validation',
            type: 'checkbox' as const,
            hint: 'Ce droit est retiré automatiquement lors d’un changement de référents, sauf s’il est coché à nouveau.',
          },
          {
            name: 'registration_section_ids',
            group: group('Inscriptions'),
            memberName: 'registration_team_ids',
            label: 'Ouvert aux inscriptions',
            type: 'groups' as const,
            all: true,
            groups: sectionGroups(sections, teams),
            hint: 'Cochez une section pour l’ouvrir à tous ses membres, ou dépliez-la pour n’ouvrir que certaines équipes.',
          },
          {
            name: 'registration_limit',
            group: group('Inscriptions'),
            requiredWhen: openToRegistrations,
            label: 'Nombre maximal d’inscrits',
            type: 'number' as const,
            min: 1,
            max: 1000,
            hint: 'Obligatoire pour une séance ouverte ; les inscriptions s’arrêtent une fois la limite atteinte.',
          },
          {
            name: 'registration_quotas',
            group: group('Inscriptions'),
            label: 'Places réservées',
            type: 'custom' as const,
            render: () => (
              <QuotaEditor
                value={quotas}
                onChange={setQuotas}
                sections={sections}
                positions={positions}
              />
            ),
          },
        ]
      : []),
    ...(event ? [{ name: 'cancelled', label: 'Événement annulé', type: 'checkbox' as const }] : []),
    // Sans droit direct, la modification part en demande : son auteur l’explique.
    ...(event && !direct
      ? [
          {
            name: 'request_description',
            label: 'Description de la demande',
            type: 'textarea' as const,
            maxLength: 2000,
            hint: 'Lue par les administrateurs avec les champs modifiés.',
          },
        ]
      : []),
  ];
  const initial: FormValues = event
    ? {
        title: event.title,
        description: event.description ?? '',
        section_ids: event.section_ids,
        team_ids: event.team_ids ?? [],
        gymnasium_id: event.gymnasium_id ?? '',
        location: event.location,
        starts_at: toLocal(event.starts_at),
        ends_at: toLocal(event.ends_at),
        kickoff_at: toLocal(event.kickoff_at),
        before_minutes: String(event.before_minutes),
        after_minutes: String(event.after_minutes),
        courts: String(event.courts),
        whole_gym: ffvb
          ? event.match_courts === 0
          : !!event.gymnasium_id &&
            event.courts > 0 &&
            event.courts === gymCapacity(event.gymnasium_id),
        match_courts:
          event.match_courts === 0 ? String(event.courts || 3) : String(event.match_courts),
        referent_ids: event.referent_ids,
        direct_edit: event.direct_edit,
        cancelled: event.cancelled,
        registration_section_ids: event.registration_section_ids,
        registration_team_ids: event.registration_team_ids ?? [],
        registration_limit:
          event.registration_limit === null ? '' : String(event.registration_limit),
      }
    : {
        title: '',
        description: '',
        kind: 'training',
        section_ids: [],
        team_ids: [],
        gymnasium_id: '',
        location: '',
        ...scheduleInitial(defaultDay),
        courts: '1',
        referent_ids: [account.id],
        direct_edit: false,
        registration_section_ids: [],
        registration_team_ids: [],
        registration_limit: '',
        ...presetValues(preset),
      };

  function changes(values: FormValues, original: Event) {
    const result: Record<string, unknown> = {};
    const text = (name: 'title' | 'description' | 'location') => {
      if (
        fields.some((field) => field.name === name) &&
        str(values, name) !== (original[name] ?? '')
      )
        result[name] = str(values, name);
    };
    text('title');
    text('description');
    text('location');
    if (admin && !sameList(choices(values, 'section_ids'), original.section_ids))
      result.section_ids = choices(values, 'section_ids');
    if (admin && !sameList(choices(values, 'team_ids'), original.team_ids ?? []))
      result.team_ids = choices(values, 'team_ids');
    if (fields.some((field) => field.name === 'gymnasium_id')) {
      const gym = str(values, 'gymnasium_id') || null;
      if (gym !== original.gymnasium_id) result.gymnasium_id = gym;
    }
    for (const name of ['starts_at', 'ends_at', 'kickoff_at'] as const)
      if (
        fields.some((field) => field.name === name) &&
        str(values, name) !== toLocal(original[name])
      )
        result[name] = fromLocal(str(values, name));
    for (const name of ['courts', 'match_courts', 'before_minutes', 'after_minutes'] as const) {
      if (!fields.some((field) => field.name === name)) continue;
      const whole = checked(values, 'whole_gym');
      const value =
        name === 'match_courts' && whole
          ? 0
          : name === 'courts' && whole && !ffvb
            ? gymCapacity(str(values, 'gymnasium_id'))
            : num(values, name);
      if (value !== original[name]) result[name] = value;
    }
    if (admin) {
      if (!sameList(choices(values, 'referent_ids'), original.referent_ids))
        result.referent_ids = choices(values, 'referent_ids');
      if (checked(values, 'direct_edit') !== original.direct_edit)
        result.direct_edit = checked(values, 'direct_edit');
      if (!sameList(choices(values, 'registration_section_ids'), original.registration_section_ids))
        result.registration_section_ids = choices(values, 'registration_section_ids');
      if (!sameList(choices(values, 'registration_team_ids'), original.registration_team_ids ?? []))
        result.registration_team_ids = choices(values, 'registration_team_ids');
      const limit = registrationLimit(values);
      if (limit !== original.registration_limit) result.registration_limit = limit;
      const reserved = parseQuotas(quotas);
      if (!sameQuotas(reserved, original.registration_quotas ?? []))
        result.registration_quotas = reserved;
    }
    if (checked(values, 'cancelled') !== original.cancelled)
      result.cancelled = checked(values, 'cancelled');
    if (result.gymnasium_id === null && !ffvb) result.courts = 0;
    return result;
  }

  async function save(values: FormValues, signal: AbortSignal) {
    const classic = openToRegistrations(values);
    if (admin && classic && registrationLimit(values) === null)
      throw new Error('Indiquez le nombre maximal d’inscrits pour une séance ouverte.');
    if (admin) parseQuotas(quotas);
    const open = classic || (admin && quotas.length > 0);
    if (admin && !choices(values, 'referent_ids').length)
      throw new Error('Choisissez au moins un référent.');
    // Seul l’administrateur choisit les organisateurs ; les autres ne les modifient pas.
    // Un événement déjà enregistré sans organisateur ne redemande pas la confirmation.
    const already = !!event && !event.section_ids.length && !event.team_ids?.length;
    if (admin && !choices(values, 'section_ids').length && !choices(values, 'team_ids').length) {
      if (!open)
        throw new Error(
          'Sans section ni équipe organisatrice, ouvrez l’événement aux inscriptions d’au moins une section ou équipe.',
        );
      if (!already) {
        setUnorganized(values);
        return;
      }
    }
    await submit(values, signal);
  }

  async function submit(values: FormValues, signal: AbortSignal) {
    try {
      if (!event) {
        const gym = str(values, 'gymnasium_id') || null;
        const when = schedule(values);
        const body = {
          title: str(values, 'title'),
          description: str(values, 'description'),
          kind: str(values, 'kind'),
          section_ids: choices(values, 'section_ids'),
          team_ids: choices(values, 'team_ids'),
          gymnasium_id: gym,
          location: str(values, 'location'),
          starts_at: when.starts_at,
          ends_at: when.ends_at,
          courts: gym
            ? checked(values, 'whole_gym')
              ? gymCapacity(gym)
              : num(values, 'courts')
            : 0,
          referent_ids: choices(values, 'referent_ids'),
          direct_edit: checked(values, 'direct_edit'),
          registration_section_ids: choices(values, 'registration_section_ids'),
          registration_team_ids: choices(values, 'registration_team_ids'),
          registration_limit: registrationLimit(values),
          registration_quotas: parseQuotas(quotas),
        };
        if (when.recurrence) {
          const created = await api.request<Event[]>(
            '/series',
            'POST',
            { event: body, ...when.recurrence, force },
            signal,
          );
          onDone(
            `Série créée : ${created.length} occurrence${created.length > 1 ? 's' : ''}.`,
            created[0],
          );
        } else {
          const created = await api.request<Event>(
            `/events${force ? '?force=true' : ''}`,
            'POST',
            body,
            signal,
          );
          onDone('Événement créé.', created);
        }
        return;
      }
      const patch = changes(values, event);
      if (!Object.keys(patch).length) throw new Error('Aucune modification à enregistrer.');
      if (
        ffvb &&
        admin &&
        !acknowledge &&
        Object.keys(patch).some((key) => ['gymnasium_id', 'location', 'kickoff_at'].includes(key))
      )
        throw new Error(
          'Ces informations sont normalement mises à jour par la FFVB : cochez la confirmation pour les modifier localement.',
        );
      const body = {
        base_version: event.version,
        changes: patch,
        force,
        acknowledge_ffvb: acknowledge,
      };
      if (!direct) {
        await api.request(
          `/events/${event.id}/change-requests`,
          'POST',
          { ...body, force: false, description: str(values, 'request_description') },
          signal,
        );
        onDone('Demande envoyée aux administrateurs pour validation.');
      } else if (scope === 'following' && event.series_id) {
        const updated = await api.request<Event[]>(
          `/series/${event.series_id}`,
          'PATCH',
          { ...body, from_event_id: event.id, include_exceptions: includeExceptions },
          signal,
        );
        onDone(
          `${updated.length} occurrence${updated.length > 1 ? 's' : ''} mise${updated.length > 1 ? 's' : ''} à jour.`,
          updated.find((item) => item.id === event.id),
        );
      } else {
        const updated = await api.request<Event>(`/events/${event.id}`, 'PATCH', body, signal);
        onDone('Événement mis à jour.', updated);
      }
    } catch (error) {
      const problem = capacityProblem(error);
      if (problem) setCapacity(problem);
      throw error;
    }
  }

  return (
    <EntityForm
      title={
        event ? (direct ? 'Modifier l’événement' : 'Proposer une modification') : 'Nouvel événement'
      }
      fields={fields}
      initial={initial}
      submit={event ? (direct ? 'Enregistrer' : 'Envoyer la demande') : 'Créer'}
      onCancel={onCancel}
      markRequired
      onSave={save}
    >
      {unorganized && (
        <Confirm
          title="Événement sans catégorie organisatrice"
          label="Enregistrer sans organisateur"
          onClose={() => setUnorganized(null)}
          onConfirm={(signal) => submit(unorganized, signal)}
        >
          <p>
            Cet événement n’a pas de catégorie : aucune section ni équipe organisatrice n’est
            sélectionnée. Il sera seulement ouvert aux inscriptions des sections et équipes
            choisies.
          </p>
        </Confirm>
      )}
      {!direct && event && (
        <p className="admin-hint club-wide">
          Vos changements seront appliqués après validation par un administrateur.
        </p>
      )}
      {direct && event?.series_id && (
        <fieldset className="admin-choice-group club-wide">
          <legend>Portée de la modification</legend>
          <label>
            <input
              type="radio"
              name="scope"
              checked={scope === 'event'}
              onChange={() => setScope('event')}
            />
            Cette occurrence uniquement
          </label>
          <label>
            <input
              type="radio"
              name="scope"
              checked={scope === 'following'}
              onChange={() => setScope('following')}
            />
            Cette occurrence et les suivantes de la série
          </label>
          {scope === 'following' && (
            <label>
              <input
                type="checkbox"
                checked={includeExceptions}
                onChange={(change) => setIncludeExceptions(change.target.checked)}
              />
              Inclure les occurrences déjà modifiées individuellement
            </label>
          )}
        </fieldset>
      )}
      {ffvb && admin && (
        <label className="club-wide club-confirm">
          <input
            type="checkbox"
            checked={acknowledge}
            onChange={(change) => setAcknowledge(change.target.checked)}
          />
          Je comprends que date, heure et lieu sont normalement synchronisés depuis la FFVB ; une
          modification locale sera protégée et pourra ouvrir un conflit.
        </label>
      )}
      {capacity && (
        <div className="admin-notice club-wide" role="alert">
          <strong>Capacité dépassée</strong>
          <ul>
            {capacity.segments.map((segment) => (
              <li key={`${segment.starts_at}-${segment.ends_at}`}>
                {timeRange(segment.starts_at, segment.ends_at)} : {segment.occupied} terrains
                occupés, {segment.excess} en excès
              </li>
            ))}
          </ul>
          {admin && (
            <label className="club-confirm">
              <input
                type="checkbox"
                checked={force}
                onChange={(change) => setForce(change.target.checked)}
              />
              Forcer le dépassement : l’événement sera enregistré en conflit, à ignorer depuis
              Administration &gt; Conflits (action historisée)
            </label>
          )}
        </div>
      )}
    </EntityForm>
  );
}
