/** Mise en forme des valeurs de l'API pour l'affichage, en français. */

import type { Langue, Replique, VideoResume } from './api'

const nombre1 = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1, minimumFractionDigits: 1 })

function deuxChiffres(n: number): string {
  return String(n).padStart(2, '0')
}

/** Position dans la vidéo : `01:32`, ou `1:02:05` au-delà d'une heure. */
export function formaterPosition(secondes: number): string {
  const total = Math.max(0, Math.floor(secondes))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  return h > 0 ? `${h}:${deuxChiffres(m)}:${deuxChiffres(s)}` : `${deuxChiffres(m)}:${deuxChiffres(s)}`
}

/** Durée d'une vidéo ; `null` = en direct (F5). */
export function formaterDuree(secondes: number | null): string {
  return secondes === null ? 'direct' : formaterPosition(secondes)
}

/** Retard du Cloud sur le direct : `7,4 s`, `4 min 12 s`, `1 h 05 min`. */
export function formaterRetard(secondes: number | null): string {
  if (secondes === null) return '—'
  const s = Math.max(0, secondes)
  if (s < 60) return `${nombre1.format(s)} s`
  const total = Math.round(s)
  if (total < 3600) return `${Math.floor(total / 60)} min ${deuxChiffres(total % 60)} s`
  return `${Math.floor(total / 3600)} h ${deuxChiffres(Math.floor((total % 3600) / 60))} min`
}

/** Niveau du retard, pour la couleur : à jour, en retard (plus d'une minute), très en retard. */
export function niveauRetard(secondes: number | null): 'aucun' | 'normal' | 'eleve' | 'fort' {
  if (secondes === null) return 'aucun'
  if (secondes < 60) return 'normal'
  return secondes < 600 ? 'eleve' : 'fort'
}

/** Date de début, à l'heure du navigateur (ou du fuseau donné). */
export function formaterDebut(iso: string, fuseau?: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat('fr-FR', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: fuseau,
  }).format(date)
}

export function nomLangue(langue: Langue | null): string {
  if (langue === 'fr') return 'Français'
  if (langue === 'en') return 'Anglais'
  return '—'
}

/**
 * Indice de la réplique en cours à l'instant `temps` (secondes), ou -1. Les répliques sont dans
 * l'ordre du temps (F5) ; une réplique reste « en cours » jusqu'au début de la suivante, pour que
 * la mise en évidence ne clignote pas entre deux phrases.
 */
export function repliqueCourante(repliques: readonly Replique[], temps: number): number {
  let bas = 0
  let haut = repliques.length - 1
  let trouve = -1
  while (bas <= haut) {
    const milieu = (bas + haut) >> 1
    if (repliques[milieu].t <= temps) {
      trouve = milieu
      bas = milieu + 1
    } else {
      haut = milieu - 1
    }
  }
  return trouve
}

/** Directs d'abord, puis les plus récentes. */
export function trier(videos: readonly VideoResume[]): VideoResume[] {
  return [...videos].sort((a, b) => {
    if (a.etat !== b.etat) return a.etat === 'en_cours' ? -1 : 1
    return b.debut.localeCompare(a.debut)
  })
}
