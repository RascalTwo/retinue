import { useCallback, useEffect, useRef, useState } from 'react'
import { errorText } from './format.ts'

/** Fetch now, then every `ms` while the tab is visible. Keeps the last good data
 *  through a failed fetch, so a dropped server shows stale numbers, labelled. */
export function usePoll<T>(load: () => Promise<T>, ms: number) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState<string>()
  const [at, setAt] = useState<Date>()
  const kick = useRef<() => void>(() => {})

  useEffect(() => {
    let alive = true
    let timer: number | undefined
    let busy = false
    let again = false     // refresh() while a fetch is out: fetch once more after it
    const run = async () => {
      window.clearTimeout(timer)
      timer = undefined
      if (busy) { again = true; return }
      busy = true
      try {
        const next = await load()
        if (alive) { setData(next); setError(undefined); setAt(new Date()) }
      } catch (e) {
        if (alive) setError(errorText(e))
      }
      busy = false
      if (alive && again) { again = false; void run() }
      else if (alive && !document.hidden) timer = window.setTimeout(run, ms)
    }
    const wake = () => { if (!document.hidden && timer === undefined) void run() }
    kick.current = () => void run()
    void run()
    document.addEventListener('visibilitychange', wake)
    return () => {
      alive = false
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', wake)
    }
  }, [load, ms])

  const refresh = useCallback(() => kick.current(), [])
  return { data, error, at, refresh, setData }
}

/** Fetch once per `key`; the latest key wins, so a stale answer never overwrites. */
export function useLoad<T>(load: () => Promise<T>, key: string) {
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>({ key: '' })
  const latest = useRef(load)
  useEffect(() => { latest.current = load })
  useEffect(() => {
    let alive = true
    latest.current().then(
      data => { if (alive) setState({ key, data }) },
      (e: unknown) => { if (alive) setState({ key, error: errorText(e) }) })
    return () => { alive = false }
  }, [key])
  return state.key === key ? state : { key }  // neither data nor error: loading
}
