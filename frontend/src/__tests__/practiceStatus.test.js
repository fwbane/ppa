import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import {
  PRACTICE_POLL_INTERVAL_MS,
  formatPracticeStatus,
  listRefetchInterval,
  pollWhileProcessing,
} from '../practiceStatus.js'

describe('pollWhileProcessing', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('polls every 2 s until the practice leaves processing', async () => {
    const responses = [{ status: 'processing' }, { status: 'processing' }, { status: 'ready' }]
    const fetchPractice = vi.fn(async () => responses.shift())
    const onUpdate = vi.fn()

    pollWhileProcessing(fetchPractice, onUpdate)
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS - 1)
    expect(fetchPractice).not.toHaveBeenCalled()

    await vi.advanceTimersByTimeAsync(1)
    expect(fetchPractice).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 2)
    expect(fetchPractice).toHaveBeenCalledTimes(3)
    expect(onUpdate).toHaveBeenLastCalledWith({ status: 'ready' })

    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 5)
    expect(fetchPractice).toHaveBeenCalledTimes(3)
  })

  it('works with a bare status payload (no notes) as the polled value', async () => {
    const responses = [
      { id: 'p1', status: 'processing', error_message: null },
      { id: 'p1', status: 'ready', error_message: null },
    ]
    const fetchStatus = vi.fn(async () => responses.shift())
    const onUpdate = vi.fn()
    pollWhileProcessing(fetchStatus, onUpdate)
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 5)
    expect(fetchStatus).toHaveBeenCalledTimes(2)
    expect(onUpdate).toHaveBeenLastCalledWith({ id: 'p1', status: 'ready', error_message: null })
  })

  it('stops after a failed status too', async () => {
    const fetchPractice = vi.fn(async () => ({ status: 'failed', error_message: 'boom' }))
    const onUpdate = vi.fn()
    pollWhileProcessing(fetchPractice, onUpdate)
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 4)
    expect(fetchPractice).toHaveBeenCalledTimes(1)
    expect(onUpdate).toHaveBeenCalledWith({ status: 'failed', error_message: 'boom' })
  })

  it('keeps polling through fetch errors', async () => {
    const fetchPractice = vi
      .fn()
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValueOnce({ status: 'ready' })
    const onUpdate = vi.fn()
    const onError = vi.fn()
    pollWhileProcessing(fetchPractice, onUpdate, { onError })
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 2)
    expect(onError).toHaveBeenCalledTimes(1)
    expect(onUpdate).toHaveBeenCalledWith({ status: 'ready' })
  })

  it('cancel stops further fetches and drops in-flight results', async () => {
    let resolve
    const fetchPractice = vi.fn(() => new Promise((r) => (resolve = r)))
    const onUpdate = vi.fn()
    const cancel = pollWhileProcessing(fetchPractice, onUpdate)
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS)
    cancel()
    resolve({ status: 'processing' })
    await vi.advanceTimersByTimeAsync(PRACTICE_POLL_INTERVAL_MS * 3)
    expect(onUpdate).not.toHaveBeenCalled()
    expect(fetchPractice).toHaveBeenCalledTimes(1)
  })
})

describe('list helpers', () => {
  it('refetches lists only while a row is processing', () => {
    expect(listRefetchInterval([{ status: 'ready' }, { status: 'processing' }])).toBe(PRACTICE_POLL_INTERVAL_MS)
    expect(listRefetchInterval([{ status: 'ready' }, { status: 'failed' }])).toBe(false)
    expect(listRefetchInterval(undefined)).toBe(false)
  })

  it('labels statuses', () => {
    expect(formatPracticeStatus('processing')).toBe('Processing…')
    expect(formatPracticeStatus('failed')).toBe('Failed')
    expect(formatPracticeStatus('ready')).toBe('Ready')
  })
})
