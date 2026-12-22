import type { VideoResume } from './api'

export interface Site {
  nom: string
  directs: number
  videos: number
  /** Plus grand retard parmi les directs du site, ou null. */
  retard: number | null
}

/** Regroupe la liste par site Edge, dans l'ordre alphabétique. */
export function parSite(videos: readonly VideoResume[]): Site[] {
  const sites = new Map<string, Site>()
  for (const v of videos) {
    const s = sites.get(v.site) ?? { nom: v.site, directs: 0, videos: 0, retard: null }
    s.videos += 1
    if (v.etat === 'en_cours') {
      s.directs += 1
      if (v.retard_s !== null) s.retard = Math.max(s.retard ?? 0, v.retard_s)
    }
    sites.set(v.site, s)
  }
  return [...sites.values()].sort((a, b) => a.nom.localeCompare(b.nom))
}
