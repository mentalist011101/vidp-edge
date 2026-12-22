import type { ReactNode } from 'react'

/** Sans accents ni capitales, pour chercher « periph » dans « périphérie ». */
export function normaliser(texte: string): string {
  return texte.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('fr')
}

/**
 * Découpe `texte` autour des occurrences de `terme` (sans tenir compte des accents ni des
 * capitales). Rendu en nœuds texte et `<mark>` : jamais de HTML venu de l'API.
 */
export function surligner(texte: string, terme: string): ReactNode[] {
  const cherche = normaliser(terme.trim())
  if (!cherche) return [texte]
  // La forme normalisée garde une lettre par lettre de base : on retrouve les positions en
  // normalisant caractère par caractère.
  const morceaux: ReactNode[] = []
  const lettres = [...texte]
  const plat = lettres.map((c) => normaliser(c))
  let debut = 0
  let i = 0
  while (i < lettres.length) {
    let j = i
    let lu = ''
    while (j < lettres.length && lu.length < cherche.length) lu += plat[j++]
    if (lu === cherche) {
      if (i > debut) morceaux.push(lettres.slice(debut, i).join(''))
      morceaux.push(
        <mark key={i} className="rounded-[2px] bg-sun/70 text-ink">
          {lettres.slice(i, j).join('')}
        </mark>,
      )
      debut = i = j
    } else {
      i += 1
    }
  }
  if (debut < lettres.length) morceaux.push(lettres.slice(debut).join(''))
  return morceaux
}

