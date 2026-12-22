import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router'
import { ErreurApi, lireVideo, urlSousTitres } from '../api'
import { Courbe } from '../composants/Courbe'
import { BandeauErreur, Squelette } from '../composants/Etats'
import { Frise } from '../composants/Frise'
import { Lecteur, type CommandesLecteur } from '../composants/Lecteur'
import { Parcours } from '../composants/Parcours'
import { PastilleEtat, Retard } from '../composants/Pastilles'
import { Fraicheur, TitreSection } from '../composants/Section'
import { Transcription } from '../composants/Transcription'
import { formaterDebut, formaterDuree, formaterRetard, nomLangue, repliqueCourante } from '../format'
import { lireFrise } from '../frise'
import { INTERVALLE_MS, useInterrogation } from '../interrogation'
import { useSeries } from '../series'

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

/** Une vidéo traitée ne change plus : ses listes HLS sont relues rarement. */
const INTERVALLE_FIGE_MS = 60_000

export function Lecture() {
  const { node = '', video = '' } = useParams()
  const charger = useCallback((signal: AbortSignal) => lireVideo(node, video, signal), [node, video])
  const { donnees, erreur, chargement, misAJour } = useInterrogation(charger, `${node}/${video}`)
  const hls = donnees?.hls
  const direct = donnees?.etat === 'en_cours'
  const chargerFrise = useCallback(
    async (signal: AbortSignal) => (hls ? lireFrise(hls, signal) : null),
    [hls],
  )
  const frise = useInterrogation(chargerFrise, hls ?? '', direct ? INTERVALLE_MS : INTERVALLE_FIGE_MS)
  const series = useSeries(donnees && direct ? [['retard', donnees.retard_s] as const] : undefined, misAJour)
  const retards = series.get('retard') ?? []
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
  const valeurs = retards.map((p) => p.v)

  return (
    <div>
      <section className="border-b border-rule bg-paper-alt grid-paper">
        <div className="shell py-10 sm:py-12">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Retour />
            <Fraicheur misAJour={misAJour} erreur={erreur} />
          </div>
          <header className="mt-6 animate-reveal">
            {donnees ? (
              <>
                <div className="flex flex-wrap items-center gap-3">
                  <span className="label-mono text-ink-faint">{donnees.site}</span>
                  <PastilleEtat etat={donnees.etat} />
                  <span className="font-mono text-[0.6875rem] text-ink-faint">{video}</span>
                </div>
                <h1 className="mt-3 text-[clamp(2.2rem,5vw,3.6rem)] leading-[0.98] tracking-[-0.035em]">
                  {donnees.titre}
                </h1>
                <dl className="mt-7 flex flex-wrap gap-x-10 gap-y-4 border-t border-rule-strong pt-5">
                  <Donnee libelle="Début">{formaterDebut(donnees.debut)}</Donnee>
                  <Donnee libelle="Durée">
                    <span className={direct ? 'text-rust' : ''}>{formaterDuree(donnees.duree_s)}</span>
                  </Donnee>
                  <Donnee libelle="Retard du Cloud">
                    <Retard secondes={donnees.retard_s} className="font-medium" />
                  </Donnee>
                  <Donnee libelle="Langue">{nomLangue(donnees.langue)}</Donnee>
                  <Donnee libelle="Répliques">{repliques.length}</Donnee>
                </dl>
              </>
            ) : (
              chargement && <Squelette className="h-36" />
            )}
          </header>
        </div>
      </section>

      <div className="shell pb-16">
        {erreur && (
          <div className="mt-6">
            <BandeauErreur erreur={erreur} donneesAffichees={donnees !== undefined} />
          </div>
        )}

        {donnees && (
          <>
            <div className="mt-10 grid gap-8 lg:grid-cols-[minmax(0,1fr)_24rem]">
              <section aria-label="Vidéo" className="min-w-0 space-y-5">
                <Lecteur ref={lecteur} source={donnees.hls} surTemps={setTemps} />
                {direct && (
                  <div className="flex justify-end">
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
                <Frise
                  frise={frise.donnees}
                  erreur={frise.erreur}
                  temps={temps}
                  surChoix={(t) => lecteur.current?.allerA(t)}
                />
              </section>

              <div className="space-y-6 self-start">
                <aside
                  aria-label="Transcription"
                  className="flex min-h-0 flex-col rounded-card border border-rule bg-card shadow-card"
                >
                  <div className="flex items-center justify-between gap-3 border-b border-rule px-5 py-4">
                    <h2 className="label-mono text-ink">
                      Transcription <span className="text-ink-faint">· {repliques.length}</span>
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

                {direct && (
                  <section
                    aria-label="Évolution du retard"
                    className="relative rounded-card bg-night p-5 text-white shadow-lift night-grid"
                  >
                    <span aria-hidden className="ruban -top-3 left-8" />
                    <div className="flex items-baseline justify-between gap-3">
                      <p className="label-mono text-white/55">retard du cloud</p>
                      <p className="font-display text-[1.6rem] leading-none font-extrabold text-sun tabular-nums">
                        {formaterRetard(donnees.retard_s)}
                      </p>
                    </div>
                    <div className="mt-5">
                      <Courbe
                        points={retards}
                        hauteur={72}
                        seuils={[60, 600]}
                        sombre
                        libelle="Retard du Cloud depuis l'ouverture de la page"
                      />
                    </div>
                    <p className="mt-4 flex justify-between font-mono text-[0.625rem] text-white/45 tabular-nums">
                      <span>min {valeurs.length ? formaterRetard(Math.min(...valeurs)) : '—'}</span>
                      <span>{retards.length} mesures · 5 s</span>
                      <span>max {valeurs.length ? formaterRetard(Math.max(...valeurs)) : '—'}</span>
                    </p>
                  </section>
                )}
              </div>
            </div>

            <section aria-labelledby="titre-parcours" className="mt-16">
              <TitreSection numero="01" titre="Parcours de la vidéo" id="titre-parcours">
                <p className="label-mono text-ink-faint">de la caméra à cette page</p>
              </TitreSection>
              <div className="mt-8">
                <Parcours video={donnees} frise={frise.donnees} maintenant={misAJour ?? Date.parse(donnees.debut)} />
              </div>
            </section>
          </>
        )}
      </div>
    </div>
  )
}
