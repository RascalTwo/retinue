import { getSearch } from './api.ts'
import { clock, highlight, recordedLabel } from './format.ts'
import { href, navigate } from './route.ts'
import { useLoad } from './usePoll.ts'

export function Search({ params }: { params: URLSearchParams }) {
  const q = params.get('q') ?? ''
  const offset = Number(params.get('offset') ?? 0) || 0
  const { data, error } = useLoad(() => q ? getSearch(q, offset) : Promise.resolve(undefined), params.toString())
  return (
    <div className="search">
      <h1>Search</h1>
      <form role="search" onSubmit={e => {
        e.preventDefault()
        const value = new FormData(e.currentTarget).get('q')
        navigate(href('#/search', { q: String(value ?? '').trim() }))
      }}>
        <input type="search" name="q" defaultValue={q} key={q} aria-label="Search transcripts"
               placeholder="words said in a recording" />
        <button type="submit">Search</button>
      </form>
      {error && <p className="problem" role="alert">Search failed: {error}</p>}
      {q && !data && !error && <p className="hint">Searching…</p>}
      {q && data && (
        <>
          <p className="hint" data-total={data.total}>
            {data.total ? `${data.total.toLocaleString()} recording${data.total === 1 ? '' : 's'} mention it`
              : 'Nothing matches. Every word must appear in one line; each matches as a word start.'}
          </p>
          <ol className="results">
            {data.results.map(r => (
              <li key={r.record} data-result={r.record}>
                <h2>
                  <a href={href('#/transcript', { record: r.record })}>{r.name}</a>
                  <span className="tag">{recordedLabel(r.recorded)} · {r.machine} · {r.hits} line{r.hits === 1 ? '' : 's'}</span>
                </h2>
                <ul className="hits">
                  {r.matches.map(m => (
                    <li key={m.index}>
                      <a href={href('#/transcript', { record: r.record, at: m.index })} data-hit={m.index}>
                        <span className="time">{clock(m.start)}</span>
                        <span>{highlight(m.text, m.marks).map((p, i) =>
                          p.mark ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>)}</span>
                      </a>
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
          {data.total > offset + data.results.length && (
            <a className="more" href={href('#/search', { q, offset: offset + data.results.length })}>More results</a>
          )}
        </>
      )}
    </div>
  )
}
