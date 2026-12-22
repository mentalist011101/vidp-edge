import type { VideoResume } from '../api'
import { formaterRetard, niveauRetard } from '../format'
import { parSite } from '../sites'

const TRAIT = { aucun: '#ffffff33', normal: '#f2ce1b', eleve: '#e0661c', fort: '#e0661c' } as const

/**
 * Le pipeline en ce moment, d'après la liste F5 : un lien par site Edge vers le Cloud. Le lien
 * s'anime quand le site a un direct ; sa couleur suit le retard (jaune, puis braise au-delà
 * d'une minute). Carte sombre façon terminal, comme celles du portfolio.
 */
export function Pipeline({ videos }: { videos: readonly VideoResume[] }) {
  const sites = parSite(videos)
  const stockees = videos.length
  return (
    <section
      aria-label="Le pipeline en ce moment"
      className="relative rotate-[0.6deg] rounded-card bg-night p-6 text-white shadow-lift night-grid sm:p-7"
    >
      <span aria-hidden className="ruban -top-3 right-10" />
      <div className="flex items-center justify-between gap-3">
        <p className="label-mono text-white/55">le pipeline, maintenant</p>
        <p className="hidden font-mono text-[0.625rem] text-white/35 sm:block">GET /api/v1/videos</p>
      </div>

      {sites.length === 0 ? (
        <p className="mt-6 font-mono text-[0.75rem] text-white/55">aucun Edge n'a encore envoyé de vidéo</p>
      ) : (
        <div className="mt-6 flex items-stretch gap-3">
          <ul className="min-w-0 flex-1 space-y-5">
            {sites.map((s) => {
              const niveau = s.directs > 0 ? niveauRetard(s.retard) : 'aucun'
              return (
                <li key={s.nom}>
                  <div className="flex items-center gap-3">
                    <p className="inline-flex shrink-0 items-center gap-2 rounded-[4px] border border-white/20 bg-white/[0.06] px-2.5 py-1.5 font-mono text-[0.75rem] text-white">
                      <span
                        aria-hidden
                        className={`size-1.5 rounded-full ${s.directs > 0 ? 'animate-pouls bg-ember' : 'bg-white/30'}`}
                      />
                      {s.nom}
                    </p>
                    <svg aria-hidden className="h-3 min-w-6 flex-1 overflow-visible" viewBox="0 0 100 12" preserveAspectRatio="none">
                      <line
                        x1="0"
                        x2="100"
                        y1="6"
                        y2="6"
                        stroke={TRAIT[niveau]}
                        strokeWidth="1.5"
                        strokeDasharray={s.directs > 0 ? '4 2' : '1 3'}
                        vectorEffect="non-scaling-stroke"
                        className={s.directs > 0 ? 'animate-flux' : ''}
                      />
                    </svg>
                    <span aria-hidden className="-ml-3 font-mono text-[0.75rem] leading-none" style={{ color: TRAIT[niveau] }}>
                      ▸
                    </span>
                  </div>
                  <p className="mt-1.5 font-mono text-[0.625rem] text-white/45">
                    {s.directs > 0 ? (
                      <>
                        {s.directs} direct{s.directs > 1 ? 's' : ''} · retard{' '}
                        <span className={niveau === 'normal' ? 'text-sun' : 'text-ember'}>
                          {formaterRetard(s.retard)}
                        </span>
                      </>
                    ) : (
                      `${s.videos} vidéo${s.videos > 1 ? 's' : ''} · au repos`
                    )}
                  </p>
                </li>
              )
            })}
          </ul>
          <div className="flex w-24 shrink-0 flex-col items-center justify-center rounded-[4px] border border-sun/40 bg-sun/10 px-3 py-3 text-center">
            <p className="font-mono text-[0.75rem] text-sun">cloud</p>
            <p className="mt-2 font-display text-[1.75rem] leading-none font-extrabold tabular-nums">{stockees}</p>
            <p className="mt-1 font-mono text-[0.5625rem] tracking-wider text-white/50 uppercase">
              vidéo{stockees > 1 ? 's' : ''}
            </p>
          </div>
        </div>
      )}

      <p className="mt-6 border-t border-white/10 pt-4 font-mono text-[0.6875rem] leading-relaxed text-white/55">
        <span className="text-white/30">$</span> caméra <span className="text-white/30">→</span>{' '}
        <span className="text-sun">edge</span> <span className="text-white/30">→</span>{' '}
        <span className="text-sun">wan</span> <span className="text-white/30">→</span>{' '}
        <span className="text-sun">cloud</span> <span className="text-white/30">→</span> cette page
      </p>
    </section>
  )
}
