import { useEffect, useRef } from 'react'
import type { Replique } from '../api'
import { formaterPosition } from '../format'

interface Props {
  repliques: readonly Replique[]
  /** Indice de la réplique en cours (-1 : aucune). */
  courante: number
  surChoix: (t: number) => void
  enDirect: boolean
}

/**
 * Transcription à côté du lecteur. Le texte vient de l'API : il est rendu comme du texte par
 * React, jamais injecté comme du HTML (F5). Un clic sur une réplique place la lecture à cet
 * instant ; la réplique en cours reste visible pendant la lecture.
 */
export function Transcription({ repliques, courante, surChoix, enDirect }: Props) {
  const liste = useRef<HTMLOListElement>(null)

  useEffect(() => {
    const el = liste.current?.querySelector<HTMLElement>('[aria-current="true"]')
    // Défilement dans la liste seulement (pas de la page) ; absent dans jsdom.
    el?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' })
  }, [courante])

  if (repliques.length === 0) {
    return (
      <p className="px-5 py-8 text-sm text-ink-soft">
        {enDirect
          ? 'Pas encore de parole retranscrite. Les répliques apparaissent ici au fil du direct.'
          : 'Aucune parole retranscrite dans cette vidéo.'}
      </p>
    )
  }

  return (
    <ol ref={liste} className="max-h-[32rem] overflow-y-auto overscroll-contain">
      {repliques.map((r, i) => {
        const active = i === courante
        return (
          <li key={`${r.t}-${i}`} className="border-b border-rule last:border-b-0">
            <button
              type="button"
              onClick={() => surChoix(r.t)}
              aria-current={active ? 'true' : undefined}
              className={`group flex w-full gap-4 border-l-2 px-5 py-3 text-left transition-colors duration-200 ${
                active ? 'border-ember bg-sun/25' : 'border-transparent hover:bg-ink/[0.035]'
              }`}
            >
              <span className="mt-0.5 shrink-0 font-mono text-[0.75rem] text-rust tabular-nums">
                {formaterPosition(r.t)}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block text-[0.9375rem] leading-relaxed text-ink">{r.texte}</span>
                {r.version === 'brouillon' && (
                  <span className="label-mono mt-1 block text-[0.625rem] text-ink-faint">
                    Brouillon de l'Edge
                  </span>
                )}
              </span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}
