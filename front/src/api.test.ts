import { describe, expect, it, vi } from 'vitest'
import { cheminVideo, decouperId, ErreurApi, lireVideo, listerVideos, urlSousTitres } from './api'
import exempleListe from '../../common/exemples/api-videos.json'

function repondre(corps: unknown, statut = 200) {
  return vi.fn().mockResolvedValue(
    new Response(JSON.stringify(corps), { status: statut, headers: { 'Content-Type': 'application/json' } }),
  )
}

describe('client F5', () => {
  it('lit la liste sur /api/v1/videos', async () => {
    const f = repondre(exempleListe)
    vi.stubGlobal('fetch', f)
    expect(await listerVideos()).toEqual(exempleListe)
    expect(f.mock.calls[0][0]).toBe('/api/v1/videos')
  })

  it('encode le nœud et la vidéo', async () => {
    const f = repondre({})
    vi.stubGlobal('fetch', f)
    await lireVideo('edge-a', 'cam 1/x')
    expect(f.mock.calls[0][0]).toBe('/api/v1/videos/edge-a/cam%201%2Fx')
    expect(cheminVideo('a', 'b')).toBe('a/b')
  })

  it('rend le code d’erreur du contrat', async () => {
    vi.stubGlobal('fetch', repondre({ erreur: 'video_inconnue', detail: 'edge-a/x inconnue' }, 404))
    const erreur = await lireVideo('edge-a', 'x').catch((e: unknown) => e)
    expect(erreur).toBeInstanceOf(ErreurApi)
    expect(erreur).toMatchObject({ statut: 404, code: 'video_inconnue', message: 'edge-a/x inconnue' })
  })

  it('erreur sans corps JSON (relais injoignable)', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Bad Gateway', { status: 502, statusText: 'Bad Gateway' })))
    await expect(listerVideos()).rejects.toMatchObject({ statut: 502, code: null, message: 'Bad Gateway' })
  })

  it('identifiant et liens d’export', () => {
    expect(decouperId('edge-a/cam1-20261214-090000')).toEqual({ node: 'edge-a', video: 'cam1-20261214-090000' })
    expect(urlSousTitres('edge-a', 'cam1', 'vtt')).toBe('/api/v1/videos/edge-a/cam1/sous-titres.vtt')
  })
})
