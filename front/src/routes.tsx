import { lazy, Suspense } from 'react'
import type { RouteObject } from 'react-router'
import { MiseEnPage } from './composants/MiseEnPage'
import { Introuvable } from './pages/Introuvable'
import { Liste } from './pages/Liste'

// Page de lecture chargée à part : hls.js n'est téléchargé qu'à l'ouverture d'une vidéo.
const Lecture = lazy(() => import('./pages/Lecture').then((m) => ({ default: m.Lecture })))

/**
 * Routes : `/` (liste) et `/videos/{node}/{video}` (lecture). En déploiement, Nginx renvoie
 * index.html pour tout chemin hors /api et /media (application d'une seule page).
 */
export const routes: RouteObject[] = [
  {
    element: <MiseEnPage />,
    children: [
      { index: true, element: <Liste /> },
      {
        path: 'videos/:node/:video',
        element: (
          <Suspense fallback={<div className="shell py-12" aria-busy="true" />}>
            <Lecture />
          </Suspense>
        ),
      },
      { path: '*', element: <Introuvable /> },
    ],
  },
]
