import { describe, expect, it } from 'vitest'
import type { Replique, VideoResume } from './api'
import {
  formaterDebut,
  formaterDuree,
  formaterPosition,
  formaterRetard,
  niveauRetard,
  nomLangue,
  repliqueCourante,
  trier,
} from './format'

describe('mise en forme', () => {
  it('position et durée', () => {
    expect(formaterPosition(0)).toBe('00:00')
    expect(formaterPosition(92.7)).toBe('01:32')
    expect(formaterPosition(3725)).toBe('1:02:05')
    expect(formaterDuree(null)).toBe('direct')
    expect(formaterDuree(60)).toBe('01:00')
  })

  it('retard', () => {
    expect(formaterRetard(null)).toBe('—')
    expect(formaterRetard(7.44)).toBe('7,4 s')
    expect(formaterRetard(252)).toBe('4 min 12 s')
    expect(formaterRetard(3930)).toBe('1 h 05 min')
    expect(formaterRetard(-2)).toBe('0,0 s')
  })

  it('niveau du retard', () => {
    expect(niveauRetard(null)).toBe('aucun')
    expect(niveauRetard(30)).toBe('normal')
    expect(niveauRetard(120)).toBe('eleve')
    expect(niveauRetard(1200)).toBe('fort')
  })

  it('début dans un fuseau donné, et texte brut si la date est illisible', () => {
    expect(formaterDebut('2026-12-14T09:00:00.000Z', 'UTC')).toBe('14 déc. 2026, 09:00')
    expect(formaterDebut('pas une date')).toBe('pas une date')
  })

  it('langue', () => {
    expect(nomLangue('fr')).toBe('Français')
    expect(nomLangue('en')).toBe('Anglais')
    expect(nomLangue(null)).toBe('—')
  })
})

describe('réplique courante', () => {
  const r = (t: number): Replique => ({ t, fin: t + 2, texte: '', langue: 'fr', version: 'finale' })
  const repliques = [r(1), r(5), r(9)]

  it.each([
    [0, -1],
    [1, 0],
    [4.9, 0],
    [5, 1],
    [8, 1],
    [100, 2],
  ])('à %s s : %s', (temps, attendu) => {
    expect(repliqueCourante(repliques, temps)).toBe(attendu)
  })

  it('liste vide', () => {
    expect(repliqueCourante([], 3)).toBe(-1)
  })
})

describe('tri de la liste', () => {
  const v = (id: string, etat: VideoResume['etat'], debut: string): VideoResume => ({
    id, titre: id, site: 'edge-a', etat, debut, duree_s: null, retard_s: null, langue: null,
  })

  it('directs d’abord, puis du plus récent au plus ancien', () => {
    const tries = trier([
      v('ancienne', 'traitee', '2026-12-01T00:00:00.000Z'),
      v('direct-ancien', 'en_cours', '2026-12-10T00:00:00.000Z'),
      v('recente', 'traitee', '2026-12-20T00:00:00.000Z'),
      v('direct-recent', 'en_cours', '2026-12-21T00:00:00.000Z'),
    ])
    expect(tries.map((x) => x.id)).toEqual(['direct-recent', 'direct-ancien', 'recente', 'ancienne'])
  })
})
