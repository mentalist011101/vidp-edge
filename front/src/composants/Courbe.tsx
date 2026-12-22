import { useId } from 'react'
import type { Point } from '../series'

interface Props {
  points: readonly Point[]
  /** Hauteur en pixels ; la largeur suit le conteneur. */
  hauteur?: number
  /** Seuils horizontaux (même unité que les points), tracés en pointillés s'ils sont visibles. */
  seuils?: readonly number[]
  sombre?: boolean
  libelle: string
}

/**
 * Petite courbe en aire (retard du Cloud au fil des réponses). Échelle verticale de 0 au
 * maximum observé ; il faut au moins deux points pour tracer.
 */
export function Courbe({ points, hauteur = 48, seuils = [], sombre = false, libelle }: Props) {
  const id = useId()
  const trait = sombre ? '#f2ce1b' : '#b4400f'
  const fond = sombre ? '#f2ce1b' : '#e0661c'
  if (points.length < 2) {
    return (
      <div
        role="img"
        aria-label={`${libelle} : en attente de mesures`}
        style={{ height: hauteur }}
        className={`flex items-center border-b border-dashed ${sombre ? 'border-white/25' : 'border-rule-strong'}`}
      >
        <span className={`label-mono text-[0.5625rem] ${sombre ? 'text-white/40' : 'text-ink-faint'}`}>
          mesures en cours…
        </span>
      </div>
    )
  }
  const t0 = points[0].t
  const etendue = Math.max(points[points.length - 1].t - t0, 1)
  const max = Math.max(...points.map((p) => p.v), 1) * 1.15
  const x = (t: number) => ((t - t0) / etendue) * 100
  const y = (v: number) => 100 - (v / max) * 100
  const ligne = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(p.t).toFixed(2)},${y(p.v).toFixed(2)}`).join(' ')
  const dernier = points[points.length - 1]
  return (
    <div className="relative" style={{ height: hauteur }}>
      <svg
        role="img"
        aria-label={libelle}
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="absolute inset-0 size-full overflow-visible"
      >
        <defs>
          <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor={fond} stopOpacity={sombre ? 0.35 : 0.28} />
            <stop offset="1" stopColor={fond} stopOpacity="0" />
          </linearGradient>
        </defs>
        {seuils
          .filter((s) => s < max)
          .map((s) => (
            <line
              key={s}
              x1="0"
              x2="100"
              y1={y(s)}
              y2={y(s)}
              stroke={sombre ? '#ffffff40' : '#16181d40'}
              strokeDasharray="2 2"
              vectorEffect="non-scaling-stroke"
            />
          ))}
        <path d={`${ligne} L100,100 L0,100 Z`} fill={`url(#${id})`} />
        <path d={ligne} fill="none" stroke={trait} strokeWidth="1.75" vectorEffect="non-scaling-stroke" />
      </svg>
      <span
        aria-hidden
        className="absolute size-2 -translate-1/2 rounded-full ring-2"
        style={{
          left: '100%',
          top: `${y(dernier.v)}%`,
          backgroundColor: trait,
          // Anneau de la couleur du fond pour détacher le point de la courbe.
          ['--tw-ring-color' as string]: sombre ? '#151c2e' : '#fffdf8',
        }}
      />
    </div>
  )
}
