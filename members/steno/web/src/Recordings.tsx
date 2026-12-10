import { getRecordings, type Recordings as List } from './api.ts'
import { captureBadges, clock, recordedLabel } from './format.ts'
import { href, navigate } from './route.ts'
import { useLoad } from './usePoll.ts'

const PAGE = 50

/** What the recording's call audio and screen carried, as neutral tags. */
export function CaptureTags({ capture }: { capture: List['records'][number]['capture'] }) {
  return captureBadges(capture).map(b => (
    <span key={b.label} className="tag" title={b.title} data-capture={b.label}>{b.label}</span>
  ))
}
const FILTERS = ['machine', 'since', 'until', 'status'] as const

export function Recordings({ params }: { params: URLSearchParams }) {
  const filters = Object.fromEntries(FILTERS.map(k => [k, params.get(k) ?? '']))
  const offset = Number(params.get('offset') ?? 0) || 0
  const { data, error } = useLoad(() => getRecordings({ ...filters, limit: PAGE, offset }),
                                  params.toString())
  // The filters live in the URL: changing one navigates, so Back undoes it.
  const go = (changes: Record<string, string | number | undefined>) => {
    navigate(href('#/recordings', { ...filters, offset, ...changes }))
  }
  const set = (key: string) => (e: { target: { value: string } }) =>
    go({ [key]: e.target.value, offset: undefined })

  return (
    <div className="recordings">
      <h1>Recordings</h1>
      <form className="filters" onSubmit={e => e.preventDefault()} aria-label="Filters">
        <label>Machine
          <select value={filters.machine} onChange={set('machine')}>
            <option value="">all</option>
            {data?.machines.map(m => <option key={m}>{m}</option>)}
          </select>
        </label>
        <label>From <input type="date" value={filters.since} onChange={set('since')} /></label>
        <label>To <input type="date" value={filters.until} onChange={set('until')} /></label>
        <label>Status
          <select value={filters.status} onChange={set('status')}>
            <option value="">any</option>
            <option value="transcribed">media present</option>
            <option value="absent">media gone</option>
            <option value="has-speakers">has speakers</option>
          </select>
        </label>
      </form>
      {error && <p className="problem" role="alert">Could not list recordings: {error}</p>}
      {!data ? !error && <p className="hint">Loading… (the first visit indexes the catalog)</p> : (
        <>
          <p className="hint" data-total={data.total}>
            {data.total === 0 ? 'No recordings match.'
              : `${offset + 1}–${offset + data.records.length} of ${data.total.toLocaleString()}`}
          </p>
          <table className="ruled-table">
            <thead>
              <tr><th>Recorded</th><th>Recording</th><th>Machine</th><th>Length</th><th>Notes</th></tr>
            </thead>
            <tbody>
              {data.records.map(r => (
                <tr key={r.record} data-record={r.record}>
                  <td className="when">{recordedLabel(r.recorded)}</td>
                  <td className="name">
                    <a href={href('#/transcript', { record: r.record })} title={r.media_path}>{r.name}</a>
                  </td>
                  <td>{r.machine}</td>
                  <td className="num">{r.duration === null ? '' : clock(r.duration)}</td>
                  <td className="notes">
                    {r.media === 'absent' && <span className="tag">media gone</span>}
                    {r.speakers && <span className="tag">speakers</span>}
                    <CaptureTags capture={r.capture} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <nav className="pager" aria-label="Pages">
            <button type="button" disabled={offset === 0}
                    onClick={() => go({ offset: Math.max(0, offset - PAGE) || undefined })}>Newer</button>
            <button type="button" disabled={offset + PAGE >= data.total}
                    onClick={() => go({ offset: offset + PAGE })}>Older</button>
          </nav>
        </>
      )}
    </div>
  )
}
