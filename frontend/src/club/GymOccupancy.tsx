import { useCallback } from 'react';
import { useLoad } from '../admin/data';
import type { Block, Capacity, Event, Gymnasium } from '../admin/types';
import { LoadState } from '../admin/ui';
import { range, rangeQuery } from './calendar';
import type { CalendarMode } from './CalendarNavigation';
import { GymAvailabilityCalendar } from './GymAvailabilityCalendar';
import { useClub } from './context';

/**
 * Occupation d’un gymnase sur la période : terrains libres par créneau et indisponibilités,
 * avec les événements du planning (déjà filtrés). `revision` recharge les disponibilités
 * quand les événements changent.
 */
export function GymOccupancy({
  gym,
  events,
  revision,
  days,
  mode,
  anchor,
}: {
  gym: Gymnasium;
  events: Event[];
  revision: unknown;
  days: string[];
  mode: CalendarMode;
  anchor: string;
}) {
  const { api } = useClub();
  const id = gym.id;
  const first = days[0]!;
  const length = days.length;
  const loader = useCallback(
    async (signal: AbortSignal) => {
      void revision;
      const period = range(first, length);
      const query = rangeQuery(first, length);
      const [availability, blocks] = await Promise.all([
        api.request<Capacity>(`/gymnasiums/${id}/availability?${query}`, 'GET', undefined, signal),
        api.list<Block>(`/availability-blocks?gymnasium_id=${id}`, true, signal),
      ]);
      return {
        availability,
        blocks: blocks.filter(
          (block) =>
            block.gymnasium_id === id &&
            Date.parse(block.ends_at) > Date.parse(period.starts_at) &&
            Date.parse(block.starts_at) < Date.parse(period.ends_at),
        ),
      };
    },
    [api, id, first, length, revision],
  );
  const result = useLoad(loader);
  return (
    <>
      <LoadState result={result} />
      {result.data && (
        <GymAvailabilityCalendar
          key={`${id}-${mode}-${first}`}
          {...result.data}
          events={events}
          capacity={gym.capacity}
          days={days}
          mode={mode}
          anchor={anchor}
        />
      )}
    </>
  );
}
