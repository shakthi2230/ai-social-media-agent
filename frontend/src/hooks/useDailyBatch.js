import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api'

const localDay = () => new Intl.DateTimeFormat('en-CA').format(new Date())

export function useDailyBatch(companyId, enabled, onReady) {
  const [status, setStatus] = useState({ state: enabled ? 'idle' : 'disabled', today: localDay(), error: '' })
  const attempted = useRef(new Set())
  const poller = useRef(null)
  const readyNotified = useRef(new Set())
  const lastFocusRefresh = useRef(0)
  const onReadyRef = useRef(onReady)
  onReadyRef.current = onReady

  const poll = useCallback(async id => {
    if (poller.current) clearInterval(poller.current)
    const read = async () => {
      try {
        const value = await api.dailyStatus(id)
        setStatus({ ...value, error: value.error || '' })
        if (value.state === 'ready') {
          clearInterval(poller.current); poller.current = null
          const key = `${id}:${value.today}`
          if (!readyNotified.current.has(key)) { readyNotified.current.add(key); onReadyRef.current?.() }
        }
        if (value.state === 'failed') { clearInterval(poller.current); poller.current = null }
        return value.state
      } catch (error) {
        clearInterval(poller.current); poller.current = null
        setStatus({ state: error.status === 404 ? 'unsupported' : 'failed', today: localDay(), error: error.status === 404 ? 'Update the server to enable daily posts.' : error.message })
        return error.status === 404 ? 'unsupported' : 'failed'
      }
    }
    const initialState = await read()
    if (initialState === 'running' || initialState === 'idle') poller.current = setInterval(read, 3000)
  }, [])

  const ensure = useCallback(async (force = false, explicitId = companyId) => {
    if (!explicitId) return
    try {
      const value = await api.ensureToday(explicitId, force)
      if (value.state === 'ready') {
        setStatus({ state: 'ready', today: localDay(), batch_date: value.date, error: '' })
        onReadyRef.current?.()
      } else if (value.state === 'failed') {
        setStatus({ state: 'failed', today: localDay(), error: value.error, retryAfter: value.retry_after_seconds })
      } else {
        readyNotified.current.delete(`${explicitId}:${value.today || localDay()}`)
        setStatus({ state: 'running', today: localDay(), started_at: value.started_at, error: '' })
        await poll(explicitId)
      }
    } catch (error) {
      setStatus({ state: error.status === 404 ? 'unsupported' : 'failed', today: localDay(), error: error.status === 404 ? 'Update the server to enable daily posts.' : error.message })
    }
  }, [companyId, poll])

  useEffect(() => {
    if (!enabled || !companyId) { setStatus({ state: 'disabled', today: localDay(), error: '' }); return }
    const key = `${companyId}:${localDay()}`
    if (!attempted.current.has(key)) { attempted.current.add(key); void ensure(false, companyId) }
    return () => { if (poller.current) clearInterval(poller.current); poller.current = null }
  }, [companyId, enabled, ensure])

  useEffect(() => {
    if (!enabled || !companyId) return
    let lastDay = localDay()
    const check = () => {
      const day = localDay()
      if (day !== lastDay) { lastDay = day; attempted.current.delete(`${companyId}:${day}`); setStatus({ state: 'idle', today: day, error: '' }); void ensure(false, companyId) }
      else if (document.visibilityState === 'visible' && Date.now() - lastFocusRefresh.current > 5000) {
        lastFocusRefresh.current = Date.now()
        onReadyRef.current?.()
      }
    }
    const timer = setInterval(check, 60000)
    window.addEventListener('focus', check)
    document.addEventListener('visibilitychange', check)
    return () => { clearInterval(timer); window.removeEventListener('focus', check); document.removeEventListener('visibilitychange', check) }
  }, [companyId, enabled, ensure])

  useEffect(() => () => { if (poller.current) clearInterval(poller.current) }, [])
  return { ...status, enabled, ensure }
}
