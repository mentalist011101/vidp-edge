import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { ErreurApi, lireVideo, urlSousTitres } from '../api'
import { BandeauErreur, Squelette } from '../composants/Etats'
import { Lecteur, type CommandesLecteur } from '../composants/Lecteur'
import { PastilleEtat, Retard } from '../composants/Pastilles'
import { Transcription } from '../composants/Transcription'
import { formaterDebut, formaterDuree, nomLangue, repliqueCourante } from '../format'
import { useInterrogation } from '../interrogation'

function Donnee({ libelle, children }: { libelle: string; children: ReactNode }) {
  return (
    <div>
      <dt className="label-mono text-[0.625rem] text-ink-faint">{libelle}</dt>
      <dd className="mt-1 text-[0.9375rem] tabular-nums">{children}</dd>
    </div>
  )
}

function Retour() {
  return (
    <Link to="/" className="label-mono inline-flex items-center gap-2 text-ink-soft hover:text-rust">
      <span aria-hidden>←</span> Toutes les vidéos
    </Link>
  )
}

export function Lecture() {
  const { node = '', video = '' } = useParams()
  const charger = useCallback((signal: AbortSignal) => lireVideo(node, video, signal), [node, video])
  const { donnees, erreur, chargement } = useInterrogation(charger, `${node}/${video}`)
  const lecteur = useRef<CommandesLecteur>(null)
  const [temps, setTemps] = useState(0)

  useEffect(() => {
    document.title = `${donnees?.titre ?? 'Lecture'} · VidP-Edge`
  }, [donnees?.titre])

  if (erreur instanceof ErreurApi && erreur.statut === 404 && !donnees) {
    return (
      <div className="shell py-16">
        <Retour />
        <h1 className="mt-6 text-4xl">Vidéo introuvable</h1>
        <p className="mt-3 text-ink-soft">
          Le Cloud ne connaît pas <span className="font-mono text-[0.9em]">{node}/{video}</span>.
        </p>
      </div>
    )
  }

  const repliques = donnees?.transcription ?? []
  const courante = repliqueCourante(repliques, temps)
  const direct = donnees?.etat === 'en_cours'

  return (
    <div className="shell py-10 sm:py-12">
      <Retour />

      <header className="mt-6 animate-reveal">
        {donnees ? (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <span className="label-mono text-ink-faint">{donnees.site}</span>
              <PastilleEtat etat={donnees.etat} />
            </div>
            <h1 className="mt-3 text-[clamp(2rem,4.6vw,3.1rem)] leading-[1.02] tracking-[-0.03em]">
              {donnees.titre}
            </h1>
            <dl className="mt-6 flex flex-wrap gap-x-10 gap-y-4 border-y border-rule py-4">
              <Donnee libelle="Début">{formaterDebut(donnees.debut)}</Donnee>
              <Donnee libelle="Durée">
                <span className={direct ? 'text-rust' : ''}>{formaterDuree(donnees.duree_s)}</span>
              </Donnee>
              <Donnee libelle="Retard du Cloud">
                <Retard secondes={donnees.retard_s} className="font-medium" />
              </Donnee>
              <Donnee libelle="Langue">{nomLangue(donnees.langue)}</Donnee>
            </dl>
          </>
        ) : (
          chargement && <Squelette className="h-36" />
        )}
      </header>

      {erreur && (
        <div className="mt-6">
          <BandeauErreur erreur={erreur} donneesAffichees={donnees !== undefined} />
        </div>
      )}

      {donnees && (
        <div className="mt-8 grid gap-8 lg:grid-cols-[minmax(0,1fr)_24rem]">
          <section aria-label="Vidéo" className="min-w-0">
            <Lecteur ref={lecteur} source={donnees.hls} surTemps={setTemps} />
            {direct && (
              <div className="mt-3 flex justify-end">
                <button
                  type="button"
                  onClick={() => lecteur.current?.allerAuDirect()}
                  className="label-mono inline-flex items-center gap-2 rounded-btn border border-rule-strong bg-card px-3 py-2 text-ink shadow-hard-sm transition-all hover:-translate-y-px hover:shadow-hard"
                >
                  <span aria-hidden className="size-1.5 animate-pouls rounded-full bg-ember" />
                  Aller au direct
                </button>
              </div>
            )}
          </section>

          <aside
            aria-label="Transcription"
            className="flex min-h-0 flex-col self-start rounded-card border border-rule bg-card shadow-hard-sm"
          >
            <div className="flex items-center justify-between gap-3 border-b border-rule px-5 py-4">
              <h2 className="label-mono text-ink">
                Transcription{' '}
                <span className="text-ink-faint">· {repliques.length}</span>
              </h2>
              <div className="flex gap-2">
                {(['srt', 'vtt'] as const).map((format) => (
                  <a
                    key={format}
                    href={urlSousTitres(node, video, format)}
                    download
                    className="label-mono rounded-btn border border-rule-strong px-2.5 py-1.5 text-[0.625rem] text-ink-soft transition-colors hover:border-ink hover:text-ink"
                    title={`Télécharger les sous-titres (${format === 'srt' ? 'SRT' : 'WebVTT'})`}
                  >
                    {format === 'srt' ? 'SRT' : 'WebVTT'}
                  </a>
                ))}
              </div>
            </div>
            <Transcription
              repliques={repliques}
              courante={courante}
              enDirect={direct}
              surChoix={(t) => lecteur.current?.allerA(t)}
            />
          </aside>
        </div>
      )}
    </div>
  )
}
