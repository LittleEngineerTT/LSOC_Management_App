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
  version: '0.6.0',
  previous: '0.5.8',
  notes: [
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
      title: 'Connecté pendant un mois',
      text: 'Vous ne devez vous reconnecter qu’après un mois sans utiliser l’application, au lieu d’une semaine.',
    },
    {
      kind: 'feature',
      title: 'Lien de mot de passe plus durable',
      text: 'Le lien de réinitialisation du mot de passe transmis par l’administrateur reste valable 7 jours, au lieu d’une heure.',
    },
    {
      kind: 'feature',
      title: 'Gestion des comptes',
      text: 'Dans Administration, « Gérer » ouvre le compte juste sous la carte de l’utilisateur.',
    },
    {
      kind: 'fix',
      title: '« Voir sur la FFVB » ouvre la poule complète, avec les matchs de toutes les équipes.',
    },
  ],
};
