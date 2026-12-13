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

// Tenir cette liste à jour à chaque changement visible pour l’utilisateur. Elle se compare
// toujours à la dernière version mineure précédente (`previous`) : en passant de 0.5.0 à 0.5.1,
// on conserve donc les nouveautés de 0.5.0 par rapport à 0.4.0. Ne reprenez que les
// nouveautés majeures et les correctifs visibles, reformulés simplement ; les détails restent
// dans le CHANGELOG.
export const release: Release = {
  version: '0.8.0',
  previous: '0.7.0',
  notes: [
    { kind: 'feature', title: 'Ajout de l’authentification multifacteur obligatoire.' },
    {
      kind: 'feature',
      title:
        'Événements à risque des deux prochaines semaines sur l’accueil, pour les coachs et les administrateurs.',
    },
    {
      kind: 'feature',
      title: 'Gymnases dans le planning',
      text: 'Choisissez un gymnase dans le filtre Gymnase du planning pour voir l’occupation de ses terrains, les sept jours de la semaine d’un coup d’œil.',
      link: { to: '/app/planning', label: 'Voir le planning' },
    },
    {
      kind: 'feature',
      title: 'Résultats par section',
      text: 'Choisissez une section pour voir le classement de toutes ses équipes, avec leurs matchs à venir et joués en onglets.',
      link: { to: '/app/notre-club?onglet=resultats', label: 'Voir les résultats' },
    },
    {
      kind: 'feature',
      title: 'Planning sur mobile',
      text: 'Amélioration de la visibilité du tableau sur mobile : quatre jours à l’écran, le reste de la semaine en faisant glisser le calendrier.',
      link: { to: '/app/planning', label: 'Voir le planning sur mobile' },
    },
  ],
};
