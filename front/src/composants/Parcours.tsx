import type { ReactNode } from 'react'
import type { VideoDetail } from '../api'
import { compterFrise, type Frise } from '../frise'
import { formaterDebut, formaterPosition, formaterRetard, niveauRetard } from '../format'

type Etat = 'fait' | 'en_cours' | 'alerte' | 'attente'

const PASTILLE: Record<Etat, string> = {
  fait: 'bg-ink',
  en_cours: 'bg-ember animate-pouls',
  alerte: 'bg-rust',
  attente: 'border border-ink-faint bg-transparent',
}

const ETIQUETTE: Record<Etat, string> = {
  fait: 'terminé',
  en_cours: 'en cours',
  alerte: 'en retard',
  attente: 'en attente',
}

function Etape({
  numero,
  titre,
  lieu,
  etat,
  valeur,
  children,
}: {
  numero: string
  titre: string
  lieu: string
  etat: Etat
  valeur: ReactNode
  children?: ReactNode
}) {
  return (
    <li className="relative flex flex-col rounded-card border border-rule bg-card p-5 shadow-card">
      <div className="flex items-center gap-3">
        <span className="label-mono text-rust">{numero}</span>
        <span aria-hidden className="h-px flex-1 bg-rule" />
        <span className="label-mono inline-flex items-center gap-1.5 text-[0.5625rem] text-ink-faint">
          <span aria-hidden className={`size-1.5 rounded-full ${PASTILLE[etat]}`} />
          {ETIQUETTE[etat]}
        </span>
      </div>
      <h3 className="mt-4 text-[1.05rem] leading-tight tracking-tight">{titre}</h3>
      <p className="label-mono mt-1 text-[0.5625rem] text-ink-faint">{lieu}</p>
      <p className="mt-4 font-display text-[1.45rem] leading-none font-extrabold tracking-[-0.02em] tabular-nums">
        {valeur}
      </p>
      <div className="mt-2 text-[0.75rem] leading-relaxed text-ink-soft">{children}</div>
    </li>
  )
}

/**
 * Parcours de la vidéo, de la caméra à cette page, en cinq étapes. Tout vient de l'API F5
 * (état, retard, transcription) et des listes HLS F6 (segments) ; rien n'est inventé.
 */
export function Parcours({
  video,
  frise,
  maintenant,
}: {
  video: VideoDetail
  frise: Frise | null | undefined
  maintenant: number
}) {
  const direct = video.etat === 'en_cours'
  const c = compterFrise(frise)
  const finales = video.transcription.filter((r) => r.version === 'finale').length
  const total = video.transcription.length
  const niveau = niveauRetard(video.retard_s)
  const depuis = (maintenant - Date.parse(video.debut)) / 1000

  return (
    <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
      <Etape
        numero="01"
        titre="Captation et découpage"
        lieu={`Edge · ${video.site}`}
        etat={direct ? 'en_cours' : 'fait'}
        valeur={direct ? formaterRetard(Math.max(depuis, 0)) : formaterPosition(video.duree_s ?? 0)}
      >
        {direct ? 'de direct' : 'filmées'}, depuis le {formaterDebut(video.debut)}
      </Etape>
      <Etape
        numero="02"
        titre="Envoi par le WAN"
        lieu="Edge → Cloud, HTTPS"
        etat={!direct ? 'fait' : niveau === 'fort' || niveau === 'eleve' ? 'alerte' : 'en_cours'}
        valeur={direct ? formaterRetard(video.retard_s) : 'fini'}
      >
        {direct
          ? 'de retard du Cloud sur le direct ; il grandit quand le lien se dégrade.'
          : 'Fin reçue : tous les segments annoncés sont arrivés.'}
      </Etape>
      <Etape
        numero="03"
        titre="Réception et stockage"
        lieu="Cloud · segments"
        etat={c.total === 0 ? 'attente' : c.attente > 0 ? 'en_cours' : 'fait'}
        valeur={`${c.total} seg.`}
      >
        {frise ? (
          <>
            {frise.principale} : {c.principal} · remplacés par le {frise.repli} : {c.substitue} · attendus :{' '}
            {c.attente}
          </>
        ) : (
          'Lecture des listes HLS…'
        )}
      </Etape>
      <Etape
        numero="04"
        titre="Transcription"
        lieu="Edge (brouillon) → Cloud (finale)"
        etat={total === 0 ? 'attente' : finales === total && !direct ? 'fait' : 'en_cours'}
        valeur={total === 0 ? '—' : `${Math.round((finales / total) * 100)} %`}
      >
        {total === 0 ? (
          'Pas encore de parole retranscrite.'
        ) : (
          <>
            <span className="mt-1 mb-2 flex h-1.5 overflow-hidden rounded-full bg-ink/10" aria-hidden>
              <span className="bg-ink" style={{ width: `${(finales / total) * 100}%` }} />
            </span>
            {finales} répliques finales sur {total} ; le reste vient du brouillon de l'Edge.
          </>
        )}
      </Etape>
      <Etape
        numero="05"
        titre="Publication HLS"
        lieu="Cloud → navigateur"
        etat={frise?.terminee ? 'fait' : c.total > 0 ? 'en_cours' : 'attente'}
        valeur={frise?.terminee ? 'fermée' : c.total > 0 ? 'ouverte' : '—'}
      >
        {frise?.terminee
          ? frise.principaleComplete
            ? `Liste fermée ; le ${frise.principale} complet est proposé aux nouveaux lecteurs.`
            : 'Liste fermée : la vidéo se lit en entier.'
          : 'Liste qui grandit : le lecteur la recharge pendant le direct.'}
      </Etape>
    </ol>
  )
}
