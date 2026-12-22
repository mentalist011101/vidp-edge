import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import { decouperId, listerVideos, type VideoResume } from '../api'
import { Courbe } from '../composants/Courbe'
import { BandeauErreur, Squelette } from '../composants/Etats'
import { PastilleEtat, Retard } from '../composants/Pastilles'
import { Pipeline } from '../composants/Pipeline'
import { Fraicheur, TitreSection } from '../composants/Section'
import { formaterDebut, formaterDuree, formaterPosition, formaterRetard, nomLangue, trier } from '../format'
import { useInterrogation } from '../interrogation'
import type { Point } from '../series'
import { useSeries } from '../series'
import { parSite } from '../sites'

/** Seuils du retard tracés sur les courbes : 1 min et 10 min (couleurs du retard). */
const SEUILS = [60, 600]

function lien(video: VideoResume) {
  const { node, video: nom } = decouperId(video.id)
  return { nom, href: `/videos/${encodeURIComponent(node)}/${encodeURIComponent(nom)}` }
}

function Champ({ libelle, children }: { libelle: string; children: ReactNode }) {
  return (
    <div>
      <dt className="label-mono text-[0.625rem] text-ink-faint">{libelle}</dt>
      <dd className="mt-0.5 tabular-nums">{children}</dd>
    </div>
  )
}

function EnTeteCarte({ rang, video }: { rang: number; video: VideoResume }) {
  return (
    <div className="flex items-center gap-3">
      <span className="label-mono text-ink-faint">{String(rang).padStart(2, '0')}</span>
      <span aria-hidden className="h-px flex-1 bg-rule" />
      <PastilleEtat etat={video.etat} />
    </div>
  )
}

const CLASSE_CARTE =
  'group relative flex h-full flex-col gap-5 rounded-card border border-rule bg-card p-6 shadow-card transition-all duration-300 ease-out-soft hover:-translate-y-1 hover:border-rule-strong hover:shadow-lift'

/** Carte d'un direct : courbe du retard depuis l'ouverture de la page. */
function CarteDirect({
  video,
  rang,
  serie,
  maintenant,
}: {
  video: VideoResume
  rang: number
  serie: readonly Point[]
  maintenant: number
}) {
  const { nom, href } = lien(video)
  const depuis = (maintenant - Date.parse(video.debut)) / 1000
  return (
    <li className="animate-reveal" style={{ animationDelay: `${Math.min(rang, 8) * 60}ms` }}>
      <Link to={href} className={CLASSE_CARTE}>
        <EnTeteCarte rang={rang} video={video} />
        <div>
          <p className="label-mono text-ink-faint">{video.site}</p>
          <h3 className="mt-2 text-[1.6rem] leading-tight tracking-tight group-hover:text-rust">
            {video.titre}
          </h3>
          <p className="mt-1 font-mono text-[0.75rem] break-all text-ink-faint">{nom}</p>
        </div>
        <div className="rounded-[4px] border border-rule bg-paper/60 px-4 pt-3 pb-4">
          <div className="flex items-baseline justify-between gap-3">
            <span className="label-mono text-[0.625rem] text-ink-faint">Retard du Cloud</span>
            <span className="font-display text-[1.35rem] font-extrabold tabular-nums">
              <Retard secondes={video.retard_s} />
            </span>
          </div>
          <div className="mt-3">
            <Courbe points={serie} hauteur={44} seuils={SEUILS} libelle={`Retard de ${video.titre}`} />
          </div>
        </div>
        <dl className="grid grid-cols-3 gap-x-4 text-[0.875rem]">
          <Champ libelle="Début">{formaterDebut(video.debut).split(', ')[1] ?? formaterDebut(video.debut)}</Champ>
          <Champ libelle="En direct depuis">
            <span className="text-rust">{Number.isFinite(depuis) ? formaterRetard(depuis) : 'direct'}</span>
          </Champ>
          <Champ libelle="Langue">{nomLangue(video.langue)}</Champ>
        </dl>
      </Link>
    </li>
  )
}

/** Carte d'une vidéo traitée. */
function CarteTraitee({ video, rang }: { video: VideoResume; rang: number }) {
  const { nom, href } = lien(video)
  return (
    <li className="animate-reveal" style={{ animationDelay: `${Math.min(rang, 8) * 50}ms` }}>
      <Link to={href} className={CLASSE_CARTE}>
        <EnTeteCarte rang={rang} video={video} />
        <div className="flex-1">
          <p className="label-mono text-ink-faint">{video.site}</p>
          <h3 className="mt-2 text-[1.3rem] leading-tight tracking-tight group-hover:text-rust">
            {video.titre}
          </h3>
          <p className="mt-1 font-mono text-[0.75rem] break-all text-ink-faint">{nom}</p>
        </div>
        <dl className="grid grid-cols-[1.6fr_1fr_1fr] gap-x-4 border-t border-rule pt-4 text-[0.875rem]">
          <Champ libelle="Début">{formaterDebut(video.debut)}</Champ>
          <Champ libelle="Durée">{formaterDuree(video.duree_s)}</Champ>
          <Champ libelle="Langue">{nomLangue(video.langue)}</Champ>
        </dl>
      </Link>
    </li>
  )
}

function Statistique({ libelle, valeur, note, accent }: { libelle: string; valeur: ReactNode; note?: string; accent?: boolean }) {
  return (
    <div className="border-rule px-5 py-5 even:border-l max-sm:nth-[-n+2]:border-b sm:border-l sm:first:border-l-0">
      <dt className="label-mono text-[0.625rem] text-ink-faint">{libelle}</dt>
      <dd
        className={`mt-2 font-display text-[clamp(1.6rem,3.2vw,2.3rem)] leading-none font-extrabold tracking-[-0.03em] tabular-nums ${
          accent ? 'text-rust' : ''
        }`}
      >
        {valeur}
      </dd>
      {note && <p className="mt-2 text-[0.75rem] text-ink-soft">{note}</p>}
    </div>
  )
}

export function Liste() {
  const { donnees, erreur, chargement, misAJour } = useInterrogation(listerVideos, 'liste')
  const [site, setSite] = useState<string | null>(null)

  useEffect(() => {
    document.title = 'Vidéos · VidP-Edge'
  }, [])

  const toutes = donnees ? trier(donnees) : []
  const series = useSeries(
    donnees?.filter((v) => v.etat === 'en_cours').map((v) => [v.id, v.retard_s] as const),
    misAJour,
  )
  const videos = site ? toutes.filter((v) => v.site === site) : toutes
  const directs = videos.filter((v) => v.etat === 'en_cours')
  const traitees = videos.filter((v) => v.etat === 'traitee')
  const retardMax = directs.reduce<number | null>(
    (m, v) => (v.retard_s === null ? m : Math.max(m ?? 0, v.retard_s)),
    null,
  )
  const archive = traitees.reduce((s, v) => s + (v.duree_s ?? 0), 0)
  const sites = parSite(toutes)

  return (
    <div>
      <section className="border-b border-rule bg-paper-alt grid-paper">
        <div className="shell grid items-center gap-12 py-12 sm:py-16 lg:grid-cols-[minmax(0,1fr)_27rem]">
          <div className="animate-reveal">
            <p className="eyebrow">Flux des caméras, analysés à la périphérie</p>
            <h1 className="mt-2 text-[clamp(2.8rem,7vw,4.75rem)] leading-[0.92] tracking-[-0.04em]">
              Vidéos
            </h1>
            <p className="mt-6 max-w-xl text-[1.0625rem] leading-[1.7] text-ink-soft">
              Chaque Edge filme, découpe et transcrit sur place, puis envoie au Cloud ce qui est
              utile : métadonnées, 360p, puis 480p. Quand le réseau se dégrade, le retard grandit
              mais rien n'est perdu.
            </p>
            <div className="mt-6">
              <Fraicheur misAJour={misAJour} erreur={erreur} />
            </div>
          </div>
          <div className="animate-reveal [animation-delay:120ms]">
            {donnees ? <Pipeline videos={toutes} /> : <Squelette className="h-64" />}
          </div>
        </div>
      </section>

      <div className="shell pb-16">
        {erreur && (
          <div className="mt-8">
            <BandeauErreur erreur={erreur} donneesAffichees={donnees !== undefined} />
          </div>
        )}

        {donnees && (
          <dl className="mt-10 grid grid-cols-2 rounded-card border border-rule bg-card shadow-card sm:grid-cols-4">
            <Statistique libelle="Vidéos" valeur={videos.length} note={`${sites.length} site${sites.length > 1 ? 's' : ''} Edge`} />
            <Statistique libelle="En direct" valeur={directs.length} accent={directs.length > 0} note="rafraîchi toutes les 5 s" />
            <Statistique
              libelle="Retard max."
              valeur={<Retard secondes={retardMax} />}
              note="du Cloud sur les directs"
            />
            <Statistique libelle="Archivé" valeur={formaterPosition(archive)} note="durée des vidéos traitées" />
          </dl>
        )}

        {sites.length > 1 && (
          <div role="group" aria-label="Filtrer par site" className="mt-8 flex flex-wrap items-center gap-2">
            <span className="label-mono mr-2 text-ink-faint">Site</span>
            {[null, ...sites.map((s) => s.nom)].map((nom) => (
              <button
                key={nom ?? 'tous'}
                type="button"
                aria-pressed={site === nom}
                onClick={() => setSite(nom)}
                className={`rounded-full border px-3.5 py-1.5 text-[0.8125rem] transition-colors duration-200 ${
                  site === nom
                    ? 'border-ink bg-ink text-paper'
                    : 'border-rule-strong text-ink-soft hover:border-ink hover:text-ink'
                }`}
              >
                {nom ?? 'Tous'}
              </button>
            ))}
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

        {donnees && toutes.length === 0 && (
          <div className="mt-10 rounded-card border border-dashed border-rule-strong px-6 py-12 text-center">
            <p className="font-display text-xl font-extrabold">Aucune vidéo pour le moment</p>
            <p className="mt-2 text-sm text-ink-soft">
              Les vidéos apparaissent ici dès qu'un Edge envoie ses premières métadonnées.
            </p>
          </div>
        )}

        {toutes.length > 0 && (
          <>
            <section aria-labelledby="titre-directs" className="mt-14">
              <TitreSection numero="01" titre="En direct" id="titre-directs">
                <p className="label-mono text-ink-faint">
                  {directs.length} flux · courbe : retard depuis l'ouverture de la page
                </p>
              </TitreSection>
              {directs.length === 0 ? (
                <p className="mt-6 text-sm text-ink-soft">Aucun direct en ce moment.</p>
              ) : (
                <ul className="mt-8 grid gap-6 md:grid-cols-2">
                  {directs.map((v, i) => (
                    <CarteDirect
                      key={v.id}
                      video={v}
                      rang={i + 1}
                      serie={series.get(v.id) ?? []}
                      maintenant={misAJour ?? Date.parse(v.debut)}
                    />
                  ))}
                </ul>
              )}
            </section>

            <section aria-labelledby="titre-traitees" className="mt-16">
              <TitreSection numero="02" titre="Vidéos traitées" id="titre-traitees">
                <p className="label-mono text-ink-faint">{traitees.length} vidéo{traitees.length > 1 ? 's' : ''} · fin reçue par le Cloud</p>
              </TitreSection>
              {traitees.length === 0 ? (
                <p className="mt-6 text-sm text-ink-soft">Aucune vidéo terminée pour le moment.</p>
              ) : (
                <ul className="mt-8 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
                  {traitees.map((v, i) => (
                    <CarteTraitee key={v.id} video={v} rang={i + 1} />
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  )
}
