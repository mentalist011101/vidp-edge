import { messageErreur } from '../erreurs'

/**
 * Bandeau d'erreur. Avec des données déjà affichées, il dit qu'elles ne sont plus à jour :
 * pendant une coupure, la page garde la dernière réponse.
 */
export function BandeauErreur({ erreur, donneesAffichees }: { erreur: Error; donneesAffichees: boolean }) {
  return (
    <p
      role="alert"
      className="flex items-start gap-3 rounded-card border border-ember/45 bg-ember/10 px-4 py-3 text-sm text-ink"
    >
      <span aria-hidden className="mt-1.5 size-2 shrink-0 rounded-full bg-ember" />
      <span>
        {messageErreur(erreur)}{' '}
        {donneesAffichees
          ? 'Affichage de la dernière réponse reçue ; nouvel essai toutes les 5 s.'
          : 'Nouvel essai toutes les 5 s.'}
      </span>
    </p>
  )
}

/** Emplacement réservé pendant le premier chargement. */
export function Squelette({ className = '' }: { className?: string }) {
  return <div aria-hidden className={`animate-pulse rounded-card bg-ink/[0.06] ${className}`} />
}
