import { useState } from 'react'

export interface Point {
  /** Instant de la mesure (ms). */
  t: number
  v: number
}

/** Nombre de points gardés par série : 15 min à raison d'une réponse toutes les 5 s. */
export const POINTS_MAX = 180

type Series = ReadonlyMap<string, readonly Point[]>

/** Ajoute un point par clé (les valeurs nulles sont ignorées), en gardant `POINTS_MAX` points. */
export function ajouterPoints(
  series: Series,
  valeurs: ReadonlyArray<readonly [string, number | null]>,
  t: number,
): Series {
  const suite = new Map(series)
  for (const [cle, v] of valeurs) {
    if (v === null) continue
    const points = [...(suite.get(cle) ?? []), { t, v }]
    suite.set(cle, points.length > POINTS_MAX ? points.slice(-POINTS_MAX) : points)
  }
  return suite
}

/**
 * Séries de valeurs mesurées à chaque réponse de l'API (par exemple le retard de chaque vidéo),
 * gardées dans le navigateur depuis l'ouverture de la page : l'API ne donne que la valeur
 * courante. Un point est ajouté seulement quand `misAJour` change (nouvelle réponse).
 */
export function useSeries(
  valeurs: ReadonlyArray<readonly [string, number | null]> | undefined,
  misAJour: number | undefined,
): Series {
  const [etat, setEtat] = useState<{ misAJour?: number; series: Series }>({ series: new Map() })
  if (valeurs && misAJour !== undefined && misAJour !== etat.misAJour) {
    // Mise à jour pendant le rendu, d'après la réponse précédente (motif recommandé par React).
    setEtat({ misAJour, series: ajouterPoints(etat.series, valeurs, misAJour) })
  }
  return etat.series
}
