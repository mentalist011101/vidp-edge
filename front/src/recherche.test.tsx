import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { normaliser, surligner } from './recherche'

describe('recherche dans la transcription', () => {
  it('ignore accents et capitales', () => {
    expect(normaliser('Périphérie')).toBe('peripherie')
  })

  it('surligne chaque occurrence, accents compris, sans HTML', () => {
    const { container } = render(<p>{surligner("L'accès à l'ACCUEIL, <b>accès</b>", 'acces')}</p>)
    expect([...container.querySelectorAll('mark')].map((m) => m.textContent)).toEqual(['accès', 'accès'])
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).toBe("L'accès à l'ACCUEIL, <b>accès</b>")
  })

  it('terme vide : texte inchangé', () => {
    expect(surligner('texte', '  ')).toEqual(['texte'])
  })
})
