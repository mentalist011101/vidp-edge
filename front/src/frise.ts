/**
 * Frise des segments d'une vidéo, lue dans les listes HLS publiques du Cloud (F6) : la liste
 * maîtresse donne les variantes, et chaque `index.m3u8` dit quels segments sont publiés.
 * - le 360p ne se substitue jamais : sa liste donne la suite reçue et les coupures de la caméra
 *   (`#EXT-X-DISCONTINUITY` quand la reprise change) ;
 * - la liste 480p porte `../360p/seg_….ts` à la place d'un 480p en retard (bascule, S3-3) ;
 * - un segment de la liste 360p absent de la liste 480p y est encore attendu.
 * On ne lit que des fichiers déjà publiés pour le lecteur : aucun appel d'API en plus.
 */

export type EtatSegment = 'principal' | 'substitue' | 'attente'

export interface CaseFrise {
  numero: number
  /** Position dans la vidéo (s), cumul des durées reçues. */
  debut: number
  duree: number
  etat: EtatSegment
  /** Coupure de la caméra juste avant ce segment (nouvelle reprise). */
  coupure: boolean
}

export interface Frise {
  /** Variante de repli (la plus légère) et variante principale, par exemple 360p et 480p. */
  repli: string
  principale: string
  cases: CaseFrise[]
  /** Liste fermée (`#EXT-X-ENDLIST`) : la vidéo est complète. */
  terminee: boolean
  /** La liste maîtresse pointe vers `complet.m3u8` : tout le 480p est arrivé après une bascule. */
  principaleComplete: boolean
}

export interface EntreeListe {
  uri: string
  duree: number
  discontinuite: boolean
}

export interface ListeMedia {
  entrees: EntreeListe[]
  terminee: boolean
}

/** Liste de variante (media playlist) : entrées et fin éventuelle. */
export function analyserListe(texte: string): ListeMedia {
  const entrees: EntreeListe[] = []
  let duree: number | undefined
  let discontinuite = false
  let terminee = false
  for (const brute of texte.split(/\r?\n/)) {
    const ligne = brute.trim()
    if (ligne === '') continue
    if (ligne.startsWith('#EXTINF:')) {
      duree = Number.parseFloat(ligne.slice('#EXTINF:'.length))
    } else if (ligne === '#EXT-X-DISCONTINUITY') {
      discontinuite = true
    } else if (ligne === '#EXT-X-ENDLIST') {
      terminee = true
    } else if (!ligne.startsWith('#')) {
      entrees.push({ uri: ligne, duree: Number.isFinite(duree) ? duree! : 0, discontinuite })
      duree = undefined
      discontinuite = false
    }
  }
  return { entrees, terminee }
}

export interface VarianteMaitre {
  uri: string
  debit: number
}

/** Liste maîtresse : URI et débit annoncé de chaque variante. */
export function analyserMaitre(texte: string): VarianteMaitre[] {
  const variantes: VarianteMaitre[] = []
  let debit: number | undefined
  for (const brute of texte.split(/\r?\n/)) {
    const ligne = brute.trim()
    if (ligne.startsWith('#EXT-X-STREAM-INF:')) {
      const m = /BANDWIDTH=(\d+)/.exec(ligne)
      debit = m ? Number(m[1]) : 0
    } else if (ligne !== '' && !ligne.startsWith('#') && debit !== undefined) {
      variantes.push({ uri: ligne, debit })
      debit = undefined
    }
  }
  return variantes
}

/** Numéro du segment d'après son nom (`seg_000017.ts`), ou -1. */
export function numeroSegment(uri: string): number {
  const m = /seg_(\d+)\.ts$/.exec(uri)
  return m ? Number(m[1]) : -1
}

/** Dossier de la variante (`360p`) d'après l'URI de sa liste (`360p/index.m3u8`). */
export function dossierVariante(uri: string): string {
  const parties = uri.split('?')[0].split('/')
  return parties.length > 1 ? parties[parties.length - 2] : uri
}

/** Croise la liste de repli et la liste principale en une frise, segment par segment. */
export function construireFrise(
  repli: { nom: string; liste: ListeMedia },
  principale: { nom: string; liste: ListeMedia; complete: boolean },
): Frise {
  const etats = new Map<number, EtatSegment>()
  for (const e of principale.liste.entrees) {
    const n = numeroSegment(e.uri)
    if (n >= 0) etats.set(n, e.uri.includes(`/${repli.nom}/`) ? 'substitue' : 'principal')
  }
  const cases: CaseFrise[] = []
  let debut = 0
  repli.liste.entrees.forEach((e, i) => {
    const numero = numeroSegment(e.uri)
    cases.push({
      numero,
      debut,
      duree: e.duree,
      etat: etats.get(numero) ?? 'attente',
      coupure: i > 0 && e.discontinuite,
    })
    debut += e.duree
  })
  return {
    repli: repli.nom,
    principale: principale.nom,
    cases,
    terminee: repli.liste.terminee,
    principaleComplete: principale.complete,
  }
}

async function texte(url: string, signal?: AbortSignal): Promise<string> {
  const reponse = await fetch(url, { signal, cache: 'no-store' })
  if (!reponse.ok) throw new Error(`${url} : ${reponse.status}`)
  return reponse.text()
}

/**
 * Lit la liste maîtresse puis les deux `index.m3u8` (repli et principale). Pour la principale,
 * on lit toujours `index.m3u8`, même quand la maîtresse pointe vers `complet.m3u8` : c'est elle
 * qui garde la trace des substitutions.
 */
export async function lireFrise(maitre: string, signal?: AbortSignal): Promise<Frise | null> {
  const base = new URL(maitre, window.location.href)
  const variantes = analyserMaitre(await texte(base.pathname, signal)).sort((a, b) => a.debit - b.debit)
  if (variantes.length === 0) return null
  const legere = variantes[0]
  const lourde = variantes[variantes.length - 1]
  const chemin = (uri: string, nom = 'index.m3u8') => {
    const url = new URL(uri, base)
    url.pathname = url.pathname.replace(/[^/]+$/, nom)
    return url.pathname
  }
  const [listeRepli, listePrincipale] = await Promise.all([
    texte(chemin(legere.uri), signal).then(analyserListe),
    lourde === legere
      ? Promise.resolve({ entrees: [], terminee: false })
      : texte(chemin(lourde.uri), signal).then(analyserListe),
  ])
  return construireFrise(
    { nom: dossierVariante(legere.uri), liste: listeRepli },
    {
      nom: dossierVariante(lourde.uri),
      liste: lourde === legere ? listeRepli : listePrincipale,
      complete: /complet\.m3u8$/.test(lourde.uri),
    },
  )
}

/** Comptes par état, pour les légendes et le parcours. */
export function compterFrise(frise: Frise | null | undefined) {
  const comptes = { total: 0, principal: 0, substitue: 0, attente: 0, coupures: 0, duree: 0 }
  for (const c of frise?.cases ?? []) {
    comptes.total += 1
    comptes[c.etat] += 1
    if (c.coupure) comptes.coupures += 1
    comptes.duree += c.duree
  }
  return comptes
}
