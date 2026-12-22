import { useEffect, useMemo, useRef, useState } from 'react'
import type { Replique } from '../api'
import { formaterPosition } from '../format'
import { normaliser, surligner } from '../recherche'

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
 * instant ; la réplique en cours reste visible pendant la lecture. Un champ filtre les
 * répliques.
 */
export function Transcription({ repliques, courante, surChoix, enDirect }: Props) {
  const liste = useRef<HTMLOListElement>(null)
  const [terme, setTerme] = useState('')

  const visibles = useMemo(() => {
    const cherche = normaliser(terme.trim())
    return repliques
      .map((r, i) => ({ r, i }))
      .filter(({ r }) => !cherche || normaliser(r.texte).includes(cherche))
  }, [repliques, terme])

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
    <>
      <div className="border-b border-rule px-5 py-3">
        <label className="flex items-center gap-2 rounded-btn border border-rule-strong bg-paper/60 px-3 py-1.5 focus-within:border-ink">
          <span aria-hidden className="font-mono text-[0.75rem] text-ink-faint">/</span>
          <input
            type="search"
            value={terme}
            onChange={(e) => setTerme(e.target.value)}
            placeholder="Chercher dans la transcription"
            aria-label="Chercher dans la transcription"
            className="w-full bg-transparent text-[0.875rem] outline-none placeholder:text-ink-faint"
          />
          {terme && (
            <span className="shrink-0 font-mono text-[0.625rem] text-ink-faint tabular-nums">
              {visibles.length}/{repliques.length}
            </span>
          )}
        </label>
      </div>
      {visibles.length === 0 ? (
        <p className="px-5 py-6 text-sm text-ink-soft">Aucune réplique ne contient « {terme} ».</p>
      ) : (
        <ol ref={liste} className="max-h-[30rem] overflow-y-auto overscroll-contain">
          {visibles.map(({ r, i }) => {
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
                    <span className="block text-[0.9375rem] leading-relaxed text-ink">
                      {surligner(r.texte, terme)}
                    </span>
                    <span className="label-mono mt-1 inline-flex items-center gap-1.5 text-[0.5625rem] text-ink-faint">
                      <span
                        aria-hidden
                        className={`size-1.5 rounded-full ${
                          r.version === 'finale' ? 'bg-ink' : 'border border-ink-faint'
                        }`}
                      />
                      {r.version === 'finale' ? 'Finale du Cloud' : "Brouillon de l'Edge"}
                      {' · '}
                      {r.langue}
                    </span>
                  </span>
                </button>
              </li>
            )
          })}
        </ol>
      )}
    </>
  )
}
