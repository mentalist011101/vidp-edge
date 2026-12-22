import type { ReactNode } from 'react'

/** Titre de section numéroté, comme les sections du portfolio (« 01 —— »). */
export function TitreSection({
  numero,
  titre,
  children,
  id,
}: {
  numero: string
  titre: string
  children?: ReactNode
  id?: string
}) {
  return (
    <div>
      <div className="flex items-center gap-4">
        <span className="label-mono text-rust">{numero}</span>
        <span aria-hidden className="h-px flex-1 bg-rule-strong" />
      </div>
      <div className="mt-3 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-2">
        <h2 id={id} className="text-[clamp(1.5rem,3vw,2.1rem)] leading-tight tracking-[-0.025em]">
          {titre}
        </h2>
        {children}
      </div>
    </div>
  )
}

/** Heure de la dernière réponse du Cloud, ou signal de coupure. */
export function Fraicheur({ misAJour, erreur }: { misAJour?: number; erreur?: Error }) {
  if (misAJour === undefined) return null
  const heure = new Date(misAJour).toLocaleTimeString('fr-FR')
  return (
    <p className="label-mono inline-flex items-center gap-2 text-[0.625rem] text-ink-faint">
      <span
        aria-hidden
        className={`size-1.5 rounded-full ${erreur ? 'bg-rust' : 'animate-pouls bg-ember'}`}
      />
      {erreur ? `Dernière réponse à ${heure}` : `À jour · ${heure} · toutes les 5 s`}
    </p>
  )
}
