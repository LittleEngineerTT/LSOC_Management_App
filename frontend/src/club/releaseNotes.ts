/** Changement d’une version visible pour l’utilisateur, dit en une phrase et sans jargon. */
export interface ReleaseNote {
  kind: 'feature' | 'fix';
  title: string;
  text?: string;
  /** Page où découvrir la nouveauté, accessible aussi aux invités. */
  link?: { to: string; label: string };
}

/** Note de version de l’accueil : les changements majeurs depuis la version précédente. */
export interface Release {
  version: string;
  previous: string;
  notes: ReleaseNote[];
}

// Tenir cette liste à jour à chaque changement visible pour l’utilisateur. Une version mineure
// se compare à la dernière version publiée de la mineure précédente (`previous`, la plus haute
// 0.8.x pour 0.9.0) : ce qu’un correctif 0.8.x a déjà apporté n’y figure plus. Une version
// corrective garde la même comparaison : en passant de 0.9.0 à 0.9.1, on conserve les nouveautés
// de 0.9.0 par rapport à la dernière 0.8.x. Ne reprenez que les nouveautés majeures et les
// correctifs visibles, reformulés simplement ; les détails restent dans le CHANGELOG.
export const release: Release = {
  version: '0.9.0',
  // Dernière 0.8.x publiée (tag v0.8.0).
  previous: '0.8.0',
  notes: [
    {
      kind: 'feature',
      title: 'Brouillons de planning',
      text: 'Pour les administrateurs : préparez un planning alternatif dans l’onglet Brouillons du planning, sans toucher au vrai planning ni prévenir personne, puis fusionnez-le en une fois.',
    },
    {
      kind: 'feature',
      title: 'Indisponibilités sur plusieurs gymnases et option « Gymnase entier »',
      text: 'Une indisponibilité peut viser plusieurs ou tous les gymnases. Partout où vous choisissez un nombre de terrains, l’option « Gymnase entier » les réserve tous.',
    },
    {
      kind: 'feature',
      title:
        'Un dépassement de capacité forcé place l’événement en conflit, à traiter dans Administration > Conflits.',
    },
    {
      kind: 'fix',
      title: 'Vous n’êtes plus notifié des modifications de planning que vous faites vous-même.',
    },
    {
      kind: 'fix',
      title: '« Tout marquer comme lu » affiche aussitôt les notifications suivantes.',
    },
  ],
};
