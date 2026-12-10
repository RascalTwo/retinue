// Hash routes with a query: "#/transcript?record=pc%2F…&at=12". The server serves one
// index.html, so no router and no rewrites; the query keeps filters in the URL, so
// reload and Back return to the same view.
import { useEffect, useState } from 'react'
import { query } from './api.ts'

export function useRoute() {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  const [path = '', search = ''] = hash.split('?', 2)
  return { path, params: new URLSearchParams(search) }
}

export function href(path: string, params: Record<string, string | number | undefined> = {}) {
  const q = query(params)
  return q ? `${path}?${q}` : path
}

export function navigate(to: string) {
  window.location.hash = to
}
