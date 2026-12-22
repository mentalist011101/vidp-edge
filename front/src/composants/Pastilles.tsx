import type { Etat } from '../api'
import { formaterRetard, niveauRetard } from '../format'

/** État d'une vidéo : « Direct » (point qui pulse) ou « Traitée ». */
export function PastilleEtat({ etat }: { etat: Etat }) {
  if (etat === 'en_cours') {
    return (
      <span className="label-mono inline-flex items-center gap-1.5 rounded-full border border-ember/45 bg-ember/10 px-2.5 py-1 text-rust">
        <span aria-hidden className="size-1.5 animate-pouls rounded-full bg-ember" />
        Direct
      </span>
    )
  }
  return (
    <span className="label-mono inline-flex items-center gap-1.5 rounded-full border border-rule-strong px-2.5 py-1 text-ink-soft">
      <span aria-hidden className="size-1.5 rounded-full bg-ink-faint" />
      Traitée
    </span>
  )
}

const COULEURS_RETARD = {
  aucun: 'text-ink-faint',
  normal: 'text-ink',
  eleve: 'text-ember',
  fort: 'text-rust',
} as const

/** Retard du Cloud sur le direct, coloré selon son niveau. */
export function Retard({ secondes, className = '' }: { secondes: number | null; className?: string }) {
  return (
    <span className={`${COULEURS_RETARD[niveauRetard(secondes)]} ${className}`}>
      {formaterRetard(secondes)}
    </span>
  )
}
