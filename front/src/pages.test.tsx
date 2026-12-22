import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import exempleDetail from '../../common/exemples/api-video.json'
import exempleListe from '../../common/exemples/api-videos.json'
import { routes } from './routes'

// hls.js ne tourne pas dans jsdom : on vérifie seulement la source donnée au lecteur.
const sources: string[] = []
vi.mock('hls.js/light', () => {
  class Hls {
    static isSupported = () => true
    static Events = { ERROR: 'error', FRAG_LOADED: 'fragLoaded' }
    static ErrorTypes = { NETWORK_ERROR: 'networkError', MEDIA_ERROR: 'mediaError' }
    liveSyncPosition = null
    on() {}
    loadSource(s: string) {
      sources.push(s)
    }
    attachMedia() {}
    destroy() {}
  }
  return { default: Hls }
})

function servir(reponses: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (!(url in reponses)) {
        return new Response(JSON.stringify({ erreur: 'video_inconnue', detail: url }), { status: 404 })
      }
      const corps = reponses[url]
      return new Response(typeof corps === 'string' ? corps : JSON.stringify(corps), { status: 200 })
    }),
  )
}

function ouvrir(chemin: string) {
  const router = createMemoryRouter(routes, { initialEntries: [chemin] })
  render(<RouterProvider router={router} />)
  return router
}

describe('liste des vidéos', () => {
  it('affiche les vidéos de l’API, direct et retard compris', async () => {
    servir({ '/api/v1/videos': exempleListe })
    ouvrir('/')
    const carte = (await screen.findByRole('heading', { name: 'Caméra 1' })).closest('a')!
    expect(carte).toHaveAttribute('href', '/videos/edge-a/cam1-20261214-090000')
    expect(within(carte).getByText('Direct')).toBeInTheDocument()
    expect(within(carte).getByText('7,4 s')).toBeInTheDocument()
    expect(within(carte).getByText('En direct depuis')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'En direct' })).toBeInTheDocument()
    expect(screen.getByText('Aucune vidéo terminée pour le moment.')).toBeInTheDocument()
    // Le pipeline : un lien par site Edge vers le Cloud.
    const pipeline = screen.getByRole('region', { name: 'Le pipeline en ce moment' })
    expect(within(pipeline).getByText('edge-a')).toBeInTheDocument()
    expect(within(pipeline).getByText(/1 direct/)).toBeInTheDocument()
  })

  it('filtre par site', async () => {
    const autre = { ...exempleListe[0], id: 'edge-b/cam2', titre: 'Caméra 2', site: 'edge-b', etat: 'traitee', duree_s: 60, retard_s: null }
    servir({ '/api/v1/videos': [...exempleListe, autre] })
    ouvrir('/')
    await screen.findByRole('heading', { name: 'Caméra 2' })
    await userEvent.click(screen.getByRole('button', { name: 'edge-b' }))
    expect(screen.queryByRole('heading', { name: 'Caméra 1' })).toBeNull()
    expect(screen.getByRole('heading', { name: 'Caméra 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'edge-b' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('liste vide', async () => {
    servir({ '/api/v1/videos': [] })
    ouvrir('/')
    expect(await screen.findByText('Aucune vidéo pour le moment')).toBeInTheDocument()
  })

  it('Cloud injoignable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    ouvrir('/')
    expect(await screen.findByRole('alert')).toHaveTextContent('Le Cloud est injoignable.')
  })
})

describe('page de lecture', () => {
  const chemin = '/api/v1/videos/edge-a/cam1-20261214-090000'

  it('lecteur sur la liste maîtresse, transcription et export', async () => {
    servir({ [chemin]: exempleDetail })
    ouvrir('/videos/edge-a/cam1-20261214-090000')
    expect(await screen.findByRole('heading', { level: 1, name: 'Caméra 1' })).toBeInTheDocument()
    expect(sources.at(-1)).toBe('/media/edge-a/cam1-20261214-090000/maitre.m3u8')
    const transcription = screen.getByRole('complementary', { name: 'Transcription' })
    expect(within(transcription).getByText("Bonjour, je m'appelle Ida.")).toBeInTheDocument()
    expect(within(transcription).getByText('01:30')).toBeInTheDocument()
    expect(within(transcription).getByText(/Brouillon de l'Edge/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'SRT' })).toHaveAttribute(
      'href',
      `${chemin}/sous-titres.srt`,
    )
    expect(screen.getByRole('link', { name: 'WebVTT' })).toHaveAttribute(
      'href',
      `${chemin}/sous-titres.vtt`,
    )
    expect(screen.getByRole('button', { name: /Aller au direct/ })).toBeInTheDocument()
  })

  it('frise des segments et parcours, d’après les listes HLS', async () => {
    const media = '/media/edge-a/cam1-20261214-090000'
    servir({
      [chemin]: exempleDetail,
      [`${media}/maitre.m3u8`]: '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n360p/index.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=2\n480p/index.m3u8\n',
      [`${media}/360p/index.m3u8`]: '#EXTM3U\n#EXTINF:6.0,\nseg_000000.ts\n#EXTINF:6.0,\nseg_000001.ts\n#EXTINF:6.0,\nseg_000002.ts\n',
      [`${media}/480p/index.m3u8`]: '#EXTM3U\n#EXTINF:6.0,\nseg_000000.ts\n#EXT-X-DISCONTINUITY\n#EXTINF:6.0,\n../360p/seg_000001.ts\n',
    })
    ouvrir('/videos/edge-a/cam1-20261214-090000')
    const frise = await screen.findByRole('img', { name: /3 segments 360p/ })
    expect(frise).toHaveAccessibleName(/480p : 1 publiés, 1 remplacés par le 360p, 1 attendus/)
    expect(screen.getByText('3 seg.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Parcours de la vidéo' })).toBeInTheDocument()
  })

  it('recherche dans la transcription', async () => {
    servir({ [chemin]: exempleDetail })
    ouvrir('/videos/edge-a/cam1-20261214-090000')
    const champ = await screen.findByRole('searchbox', { name: 'Chercher dans la transcription' })
    await userEvent.type(champ, 'IDA')
    expect(screen.getByText('Ida', { selector: 'mark' })).toBeInTheDocument()
    await userEvent.clear(champ)
    await userEvent.type(champ, 'absent')
    expect(screen.getByText(/Aucune réplique ne contient/)).toBeInTheDocument()
  })

  it('un clic sur une réplique place la lecture à son instant', async () => {
    servir({ [chemin]: exempleDetail })
    ouvrir('/videos/edge-a/cam1-20261214-090000')
    const replique = await screen.findByRole('button', { name: /Bonjour, je m'appelle Ida/ })
    const video = screen.getByLabelText('Lecteur vidéo') as HTMLVideoElement
    vi.spyOn(video, 'play').mockResolvedValue()
    await userEvent.click(replique)
    expect(video.currentTime).toBeCloseTo(90.42)
  })

  it('le texte de l’API est affiché comme du texte, jamais comme du HTML', async () => {
    const piege = '<img src=x onerror="alert(1)">'
    servir({
      [chemin]: { ...exempleDetail, transcription: [{ ...exempleDetail.transcription[0], texte: piege }] },
    })
    ouvrir('/videos/edge-a/cam1-20261214-090000')
    expect(await screen.findByText(piege)).toBeInTheDocument()
    expect(document.querySelector('aside img')).toBeNull()
  })

  it('vidéo inconnue', async () => {
    servir({})
    ouvrir('/videos/edge-a/absente')
    expect(await screen.findByRole('heading', { name: 'Vidéo introuvable' })).toBeInTheDocument()
  })
})

describe('routes', () => {
  it('page introuvable', async () => {
    servir({})
    ouvrir('/nulle-part')
    expect(await screen.findByRole('heading', { name: 'Page introuvable' })).toBeInTheDocument()
  })
})
