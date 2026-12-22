import { describe, expect, it } from 'vitest'
import { ajouterPoints, POINTS_MAX } from './series'

describe('séries mesurées', () => {
  it('un point par clé, valeurs nulles ignorées', () => {
    const s = ajouterPoints(new Map(), [['a', 1], ['b', null]], 10)
    expect(s.get('a')).toEqual([{ t: 10, v: 1 }])
    expect(s.has('b')).toBe(false)
  })

  it(`garde les ${POINTS_MAX} derniers points`, () => {
    let s = ajouterPoints(new Map(), [], 0)
    for (let i = 0; i < POINTS_MAX + 5; i++) s = ajouterPoints(s, [['a', i]], i)
    const points = s.get('a')!
    expect(points).toHaveLength(POINTS_MAX)
    expect(points[0].v).toBe(5)
  })
})
