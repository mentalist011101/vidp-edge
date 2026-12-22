import { useEffect } from 'react'
import { Link } from 'react-router'
import { decouperId, listerVideos, type VideoResume } from '../api'
import { BandeauErreur, Squelette } from '../composants/Etats'
import { PastilleEtat, Retard } from '../composants/Pastilles'
import { formaterDebut, formaterDuree, nomLangue, trier } from '../format'
import { useInterrogation } from '../interrogation'

function Carte({ video, rang }: { video: VideoResume; rang: number }) {
  const { node, video: nom } = decouperId(video.id)
  const direct = video.etat === 'en_cours'
  return (
    <li className="animate-reveal" style={{ animationDelay: `${Math.min(rang, 8) * 50}ms` }}>
      <Link
        to={`/videos/${encodeURIComponent(node)}/${encodeURIComponent(nom)}`}
        className="group flex h-full flex-col justify-between gap-6 rounded-card border border-rule bg-card p-6 shadow-hard-sm transition-all duration-300 ease-out-soft hover:-translate-y-1 hover:border-rule-strong hover:shadow-lift"
      >
        <div>
          <div className="flex items-center justify-between gap-3">
            <span className="label-mono text-ink-faint">{video.site}</span>
            <PastilleEtat etat={video.etat} />
          </div>
          <h2 className="mt-4 text-[1.45rem] leading-tight tracking-tight group-hover:text-rust">
            {video.titre}
          </h2>
          <p className="mt-1 font-mono text-[0.75rem] break-all text-ink-faint">{nom}</p>
        </div>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-3 border-t border-rule pt-4 text-[0.875rem]">
          <div>
            <dt className="label-mono text-[0.625rem] text-ink-faint">Début</dt>
            <dd className="mt-0.5">{formaterDebut(video.debut)}</dd>
          </div>
          <div>
            <dt className="label-mono text-[0.625rem] text-ink-faint">Durée</dt>
            <dd className={`mt-0.5 tabular-nums ${direct ? 'text-rust' : ''}`}>
              {formaterDuree(video.duree_s)}
            </dd>
          </div>
          <div>
            <dt className="label-mono text-[0.625rem] text-ink-faint">Retard</dt>
            <dd className="mt-0.5 tabular-nums">
              <Retard secondes={video.retard_s} />
            </dd>
          </div>
          <div>
            <dt className="label-mono text-[0.625rem] text-ink-faint">Langue</dt>
            <dd className="mt-0.5">{nomLangue(video.langue)}</dd>
          </div>
        </dl>
      </Link>
    </li>
  )
}

export function Liste() {
  const { donnees, erreur, chargement } = useInterrogation(listerVideos, 'liste')

  useEffect(() => {
    document.title = 'Vidéos · VidP-Edge'
  }, [])

  const videos = donnees ? trier(donnees) : []
  const directs = videos.filter((v) => v.etat === 'en_cours').length

  return (
    <div className="shell py-12 sm:py-16">
      <div className="animate-reveal">
        <p className="eyebrow">Flux des caméras, analysés à la périphérie</p>
        <h1 className="mt-2 text-[clamp(2.4rem,6vw,4rem)] leading-[0.95] tracking-[-0.035em]">
          Vidéos
        </h1>
        {donnees && (
          <p className="label-mono mt-5 text-ink-soft">
            {videos.length} vidéo{videos.length > 1 ? 's' : ''}
            {directs > 0 && (
              <>
                {' · '}
                <span className="text-rust">
                  {directs} en direct
                </span>
              </>
            )}
          </p>
        )}
      </div>

      {erreur && (
        <div className="mt-8">
          <BandeauErreur erreur={erreur} donneesAffichees={donnees !== undefined} />
        </div>
      )}

      {chargement && !donnees && (
        <ul aria-label="Chargement" className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <li key={i}>
              <Squelette className="h-64" />
            </li>
          ))}
        </ul>
      )}

      {donnees && videos.length === 0 && (
        <div className="mt-10 rounded-card border border-dashed border-rule-strong px-6 py-12 text-center">
          <p className="font-display text-xl font-extrabold">Aucune vidéo pour le moment</p>
          <p className="mt-2 text-sm text-ink-soft">
            Les vidéos apparaissent ici dès qu'un Edge envoie ses premières métadonnées.
          </p>
        </div>
      )}

      {videos.length > 0 && (
        <ul className="mt-10 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {videos.map((v, i) => (
            <Carte key={v.id} video={v} rang={i} />
          ))}
        </ul>
      )}
    </div>
  )
}
