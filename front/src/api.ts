/**
 * Client de l'API de lecture F5 (docs/INTERFACES.md, section 8). Une seule origine : les
 * chemins sont relatifs (Nginx en déploiement, relais de Vite en développement).
 */

export type Etat = 'en_cours' | 'traitee'
export type Langue = 'fr' | 'en'

/** Une ligne de `GET /api/v1/videos`. */
export interface VideoResume {
  id: string
  titre: string
  site: string
  etat: Etat
  debut: string
  duree_s: number | null
  retard_s: number | null
  langue: Langue | null
}

/** Une réplique de la transcription : brouillon de l'Edge ou version finale du Cloud. */
export interface Replique {
  t: number
  fin: number
  texte: string
  langue: Langue | null
  version: 'brouillon' | 'finale'
}

/** `GET /api/v1/videos/{node}/{video}`. */
export interface VideoDetail extends VideoResume {
  hls: string
  transcription: Replique[]
}

/** Erreur de l'API, avec le code du contrat (`{"erreur": …, "detail": …}`) s'il est fourni. */
export class ErreurApi extends Error {
  readonly statut: number
  readonly code: string | null

  constructor(statut: number, code: string | null, message: string) {
    super(message)
    this.name = 'ErreurApi'
    this.statut = statut
    this.code = code
  }
}

const BASE = '/api/v1'

async function lire<T>(chemin: string, signal?: AbortSignal): Promise<T> {
  const reponse = await fetch(`${BASE}${chemin}`, {
    signal,
    headers: { Accept: 'application/json' },
  })
  if (!reponse.ok) {
    let code: string | null = null
    let detail = reponse.statusText || `HTTP ${reponse.status}`
    try {
      const corps = (await reponse.json()) as { erreur?: string; detail?: string }
      code = corps.erreur ?? null
      detail = corps.detail ?? detail
    } catch {
      // Corps absent ou non JSON (relais injoignable, page d'erreur de Nginx).
    }
    throw new ErreurApi(reponse.status, code, detail)
  }
  return (await reponse.json()) as T
}

/** Chemin d'une vidéo dans l'API : `{node}/{video}`, chaque partie encodée. */
export function cheminVideo(node: string, video: string): string {
  return `${encodeURIComponent(node)}/${encodeURIComponent(video)}`
}

/** `edge-a/cam1-20261214-090000` → `{ node, video }`. */
export function decouperId(id: string): { node: string; video: string } {
  const i = id.indexOf('/')
  return i < 0 ? { node: id, video: '' } : { node: id.slice(0, i), video: id.slice(i + 1) }
}

export function listerVideos(signal?: AbortSignal): Promise<VideoResume[]> {
  return lire<VideoResume[]>('/videos', signal)
}

export function lireVideo(node: string, video: string, signal?: AbortSignal): Promise<VideoDetail> {
  return lire<VideoDetail>(`/videos/${cheminVideo(node, video)}`, signal)
}

/** Lien de téléchargement des sous-titres (S2-5). */
export function urlSousTitres(node: string, video: string, format: 'srt' | 'vtt'): string {
  return `${BASE}/videos/${cheminVideo(node, video)}/sous-titres.${format}`
}
