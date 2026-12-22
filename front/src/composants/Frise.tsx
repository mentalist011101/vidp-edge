import type { MouseEvent, ReactNode } from 'react'
import { compterFrise, type CaseFrise, type Frise as DonneesFrise } from '../frise'
import { formaterPosition } from '../format'

interface Props {
  frise: DonneesFrise | null | undefined
  temps: number
  surChoix: (t: number) => void
  erreur?: Error
}

const COULEURS: Record<CaseFrise['etat'], string> = {
  principal: 'bg-ink',
  substitue: 'bg-ember rayures',
  attente: 'border border-dashed border-ink/35 bg-transparent',
}

/**
 * Frise des segments reçus par le Cloud : une ligne par variante, une case par segment de 6 s
 * (largeur proportionnelle à sa durée). Sur la ligne 480p : 480p publié, 360p substitué
 * (bascule) ou 480p encore attendu. Trait jaune : coupure de la caméra. Un clic place la
 * lecture à cet endroit.
 */
export function Frise({ frise, temps, surChoix, erreur }: Props) {
  const c = compterFrise(frise)
  if (!frise || c.total === 0) {
    return (
      <p className="rounded-card border border-dashed border-rule-strong px-4 py-5 text-sm text-ink-soft">
        {erreur ? 'Frise indisponible : listes HLS illisibles.' : 'Aucun segment publié pour le moment.'}
      </p>
    )
  }
  const position = Math.min(Math.max(temps / c.duree, 0), 1) * 100
  const choisir = (e: MouseEvent<HTMLDivElement>) => {
    const boite = e.currentTarget.getBoundingClientRect()
    surChoix(((e.clientX - boite.left) / boite.width) * c.duree)
  }
  const resume =
    `${c.total} segments ${frise.repli} ; ${frise.principale} : ${c.principal} publiés, ` +
    `${c.substitue} remplacés par le ${frise.repli}, ${c.attente} attendus ; ${c.coupures} coupure(s)`

  const ligne = (variante: 'repli' | 'principale') => (
    <div className="flex h-6 gap-px">
      {frise.cases.map((s) => (
        <div
          key={s.numero}
          style={{ flexGrow: s.duree, flexBasis: 0 }}
          className={`relative min-w-0 rounded-[1px] ${
            variante === 'repli' ? 'bg-ink-faint/70' : COULEURS[s.etat]
          }`}
        >
          {s.coupure && (
            <span aria-hidden className="absolute -inset-y-1.5 -left-[2px] w-[3px] rounded-full bg-sun" />
          )}
        </div>
      ))}
    </div>
  )

  return (
    <figure className="rounded-card border border-rule bg-card p-5 shadow-card">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="label-mono text-ink">Segments reçus par le Cloud</span>
        <span className="font-mono text-[0.6875rem] text-ink-faint tabular-nums">
          {c.total} × 6 s · {formaterPosition(c.duree)}
          {frise.terminee ? ' · complet' : ''}
        </span>
      </figcaption>
      <div className="mt-4 grid grid-cols-[2.75rem_minmax(0,1fr)] items-center gap-x-3 gap-y-2">
        <span className="label-mono text-[0.625rem] text-ink-faint">{frise.repli}</span>
        <div className="row-span-2 cursor-pointer" onClick={choisir} role="img" aria-label={resume}>
          <div className="relative space-y-2">
            {ligne('repli')}
            {ligne('principale')}
            <span
              aria-hidden
              className="pointer-events-none absolute -inset-y-2 w-0.5 -translate-x-1/2 rounded-full bg-rust transition-[left] duration-300"
              style={{ left: `${position}%` }}
            />
          </div>
        </div>
        <span className="label-mono text-[0.625rem] text-ink-faint">{frise.principale}</span>
      </div>
      <div className="mt-2 ml-[3.5rem] flex justify-between font-mono text-[0.625rem] text-ink-faint tabular-nums">
        <span>00:00</span>
        <span>{formaterPosition(c.duree / 2)}</span>
        <span>{formaterPosition(c.duree)}</span>
      </div>
      <ul className="mt-4 flex flex-wrap gap-x-5 gap-y-2 border-t border-rule pt-3 text-[0.75rem] text-ink-soft">
        <Legende classe="bg-ink">
          {frise.principale} publié · <b className="font-medium text-ink tabular-nums">{c.principal}</b>
        </Legende>
        <Legende classe="bg-ember rayures">
          {frise.repli} à la place du {frise.principale} ·{' '}
          <b className="font-medium text-ink tabular-nums">{c.substitue}</b>
        </Legende>
        <Legende classe="border border-dashed border-ink/40">
          {frise.principale} attendu · <b className="font-medium text-ink tabular-nums">{c.attente}</b>
        </Legende>
        <Legende classe="w-[3px]! bg-sun">
          coupure de la caméra · <b className="font-medium text-ink tabular-nums">{c.coupures}</b>
        </Legende>
      </ul>
    </figure>
  )
}

function Legende({ classe, children }: { classe: string; children: ReactNode }) {
  return (
    <li className="inline-flex items-center gap-2">
      <span aria-hidden className={`inline-block h-3 w-4 rounded-[1px] ${classe}`} />
      <span>{children}</span>
    </li>
  )
}
