import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useInterrogation } from './interrogation'

describe('interrogation régulière', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('recharge toutes les 5 s et garde les dernières données après une erreur', async () => {
    const charger = vi
      .fn()
      .mockResolvedValueOnce('a')
      .mockRejectedValueOnce(new Error('coupure'))
      .mockResolvedValueOnce('b')
    const { result } = renderHook(() => useInterrogation(charger, 'cle', 5000))

    await act(async () => {})
    expect(result.current.donnees).toBe('a')
    expect(charger).toHaveBeenCalledTimes(1)

    await act(async () => vi.advanceTimersByTimeAsync(5000))
    expect(charger).toHaveBeenCalledTimes(2)
    expect(result.current.erreur?.message).toBe('coupure')
    expect(result.current.donnees).toBe('a')

    await act(async () => vi.advanceTimersByTimeAsync(5000))
    expect(result.current.donnees).toBe('b')
    expect(result.current.erreur).toBeUndefined()
  })

  it('s’arrête au démontage', async () => {
    const charger = vi.fn().mockResolvedValue('a')
    const { unmount } = renderHook(() => useInterrogation(charger, 'cle', 5000))
    await act(async () => {})
    unmount()
    await act(async () => vi.advanceTimersByTimeAsync(20000))
    expect(charger).toHaveBeenCalledTimes(1)
  })

  it('repart de zéro quand la clé change', async () => {
    const charger = vi.fn().mockImplementation(async () => 'x')
    const { result, rerender } = renderHook(({ cle }) => useInterrogation(charger, cle, 5000), {
      initialProps: { cle: 'v1' },
    })
    await act(async () => {})
    expect(result.current.donnees).toBe('x')
    rerender({ cle: 'v2' })
    expect(result.current.donnees).toBeUndefined()
    await act(async () => {})
    expect(result.current.donnees).toBe('x')
    expect(charger).toHaveBeenCalledTimes(2)
  })
})
