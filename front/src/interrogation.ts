import { useEffect, useRef, useState } from 'react'

/** Intervalle d'interrogation de l'API par le navigateur (F5, D3). */
export const INTERVALLE_MS = 5000

export interface Interrogation<T> {
  donnees: T | undefined
  erreur: Error | undefined
  /** Instant (ms) de la dernière réponse réussie. */
  misAJour: number | undefined
  chargement: boolean
}

/**
 * Charge une ressource puis la recharge toutes les `intervalleMs`, sans requêtes qui se
 * chevauchent, en pause quand l'onglet est caché. En cas d'erreur, les dernières données sont
 * gardées (l'affichage ne se vide pas pendant une coupure) et l'erreur est exposée.
 * `cle` : changer de clé repart de zéro (autre vidéo).
 */
export function useInterrogation<T>(
  charger: (signal: AbortSignal) => Promise<T>,
  cle: string,
  intervalleMs: number = INTERVALLE_MS,
): Interrogation<T> {
  const [etat, setEtat] = useState<Interrogation<T> & { cle: string }>({
    cle,
    donnees: undefined,
    erreur: undefined,
    misAJour: undefined,
    chargement: true,
  })
  const chargerRef = useRef(charger)
  useEffect(() => {
    chargerRef.current = charger
  })

  useEffect(() => {
    let actif = true
    let minuterie: ReturnType<typeof setTimeout> | undefined
    let controleur: AbortController | undefined
    let enCours = false

    setEtat({ cle, donnees: undefined, erreur: undefined, misAJour: undefined, chargement: true })

    const tour = async () => {
      minuterie = undefined
      enCours = true
      controleur = new AbortController()
      try {
        const donnees = await chargerRef.current(controleur.signal)
        if (actif) {
          setEtat({ cle, donnees, erreur: undefined, misAJour: Date.now(), chargement: false })
        }
      } catch (e) {
        if (!actif || (e instanceof DOMException && e.name === 'AbortError')) return
        const erreur = e instanceof Error ? e : new Error(String(e))
        setEtat((avant) => ({ ...avant, erreur, chargement: false }))
      } finally {
        enCours = false
      }
      if (actif && !document.hidden) minuterie = setTimeout(tour, intervalleMs)
    }

    const visibilite = () => {
      if (!document.hidden && minuterie === undefined && !enCours && actif) void tour()
      if (document.hidden && minuterie !== undefined) {
        clearTimeout(minuterie)
        minuterie = undefined
      }
    }

    void tour()
    document.addEventListener('visibilitychange', visibilite)
    return () => {
      actif = false
      clearTimeout(minuterie)
      controleur?.abort()
      document.removeEventListener('visibilitychange', visibilite)
    }
  }, [cle, intervalleMs])

  // Pendant le rendu qui suit un changement de clé, ne pas montrer les données de l'ancienne.
  if (etat.cle !== cle) {
    return { donnees: undefined, erreur: undefined, misAJour: undefined, chargement: true }
  }
  return etat
}
