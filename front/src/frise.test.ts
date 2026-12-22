import { describe, expect, it, vi } from 'vitest'
import {
  analyserListe,
  analyserMaitre,
  compterFrise,
  construireFrise,
  dossierVariante,
  lireFrise,
  numeroSegment,
} from './frise'

// Listes au format écrit par le Cloud (cloud/hls.py) : 360p avec une coupure de la caméra
// avant le segment 2, 480p avec le segment 1 remplacé par le 360p (bascule).
const MAITRE = `#EXTM3U
#EXT-X-VERSION:3
#EXT-X-STREAM-INF:BANDWIDTH=1229520
480p/index.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=907163
360p/index.m3u8
`
const L360 = `#EXTM3U
#EXT-X-TARGETDURATION:6
#EXT-X-PLAYLIST-TYPE:EVENT
#EXTINF:6.000,
seg_000000.ts
#EXTINF:6.000,
seg_000001.ts
#EXT-X-DISCONTINUITY
#EXTINF:5.500,
seg_000002.ts
#EXTINF:6.000,
seg_000003.ts
`
const L480 = `#EXTM3U
#EXT-X-PLAYLIST-TYPE:EVENT
#EXTINF:6.000,
seg_000000.ts
#EXT-X-DISCONTINUITY
#EXTINF:6.000,
../360p/seg_000001.ts
#EXT-X-DISCONTINUITY
#EXTINF:5.500,
seg_000002.ts
`

describe('lecture des listes HLS', () => {
  it('liste de variante', () => {
    const l = analyserListe(L360)
    expect(l.terminee).toBe(false)
    expect(l.entrees.map((e) => [e.uri, e.duree, e.discontinuite])).toEqual([
      ['seg_000000.ts', 6, false],
      ['seg_000001.ts', 6, false],
      ['seg_000002.ts', 5.5, true],
      ['seg_000003.ts', 6, false],
    ])
    expect(analyserListe(`${L360}#EXT-X-ENDLIST\n`).terminee).toBe(true)
  })

  it('liste maîtresse', () => {
    expect(analyserMaitre(MAITRE)).toEqual([
      { uri: '480p/index.m3u8', debit: 1229520 },
      { uri: '360p/index.m3u8', debit: 907163 },
    ])
  })

  it('noms', () => {
    expect(numeroSegment('../360p/seg_000017.ts')).toBe(17)
    expect(numeroSegment('autre.ts')).toBe(-1)
    expect(dossierVariante('480p/complet.m3u8')).toBe('480p')
  })
})

describe('frise', () => {
  const frise = construireFrise(
    { nom: '360p', liste: analyserListe(L360) },
    { nom: '480p', liste: analyserListe(L480), complete: false },
  )

  it('un segment par entrée 360p, état du 480p et coupures', () => {
    expect(frise.cases).toEqual([
      { numero: 0, debut: 0, duree: 6, etat: 'principal', coupure: false },
      { numero: 1, debut: 6, duree: 6, etat: 'substitue', coupure: false },
      { numero: 2, debut: 12, duree: 5.5, etat: 'principal', coupure: true },
      { numero: 3, debut: 17.5, duree: 6, etat: 'attente', coupure: false },
    ])
  })

  it('comptes', () => {
    expect(compterFrise(frise)).toEqual({
      total: 4,
      principal: 2,
      substitue: 1,
      attente: 1,
      coupures: 1,
      duree: 23.5,
    })
    expect(compterFrise(null).total).toBe(0)
  })

  it('lit les index.m3u8 même quand la maîtresse pointe vers complet.m3u8', async () => {
    const fichiers: Record<string, string> = {
      '/media/edge-a/v/maitre.m3u8': MAITRE.replace('480p/index.m3u8', '480p/complet.m3u8'),
      '/media/edge-a/v/360p/index.m3u8': `${L360}#EXT-X-ENDLIST\n`,
      '/media/edge-a/v/480p/index.m3u8': L480,
    }
    const f = vi.fn(async (url: string) =>
      url in fichiers ? new Response(fichiers[url]) : new Response('', { status: 404 }),
    )
    vi.stubGlobal('fetch', f)
    const lue = await lireFrise('/media/edge-a/v/maitre.m3u8')
    expect(lue).toMatchObject({ repli: '360p', principale: '480p', terminee: true, principaleComplete: true })
    expect(lue?.cases.map((c) => c.etat)).toEqual(['principal', 'substitue', 'principal', 'attente'])
    expect(f.mock.calls.map((c) => c[0]).sort()).toEqual(Object.keys(fichiers).sort())
  })

  it('maîtresse absente : erreur', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 404 })))
    await expect(lireFrise('/media/edge-a/v/maitre.m3u8')).rejects.toThrow('404')
  })
})
