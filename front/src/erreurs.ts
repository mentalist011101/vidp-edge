import { ErreurApi } from './api'

/** Texte d'une erreur de chargement pour l'utilisateur. */
export function messageErreur(erreur: Error): string {
  if (erreur instanceof ErreurApi) {
    if (erreur.statut === 404) return 'Introuvable.'
    if (erreur.statut >= 500) return `Le Cloud répond avec une erreur (${erreur.statut}).`
    return erreur.message
  }
  return 'Le Cloud est injoignable.'
}
