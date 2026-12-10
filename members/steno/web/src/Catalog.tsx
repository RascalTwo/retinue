// Housekeeping: what the sweep could not do, what it will do next, what it must never do,
// and the catalog's own review surface (absent media, duplicates, the event log).
// Every write here is a request the next sweep acts on, or one small committed file.
import { useState, type FormEvent, type ReactNode } from 'react'
import { addFirst, addIgnore, addIgnoreSha, clearFirst, getAbsent, getDuplicates, getFirst,
         getIgnores, getLedger, getLog, getRecent, retry } from './api.ts'
import { ago, fileName } from './format.ts'
import { href } from './route.ts'
import { useLoad } from './usePoll.ts'
import { useWrite } from './useWrite.tsx'

const transcriptLink = (record: string) => href('#/transcript', { record })

/** One section's data, reloaded whenever `generation` moves (after any write here). */
function Loaded<T>({ load, generation, name, children }:
  { load: () => Promise<T>; generation: number; name: string; children: (data: T) => ReactNode }) {
  const { data, error } = useLoad(load, `${name}\n${generation}`)
  if (error) return <p className="problem" role="alert">Could not load {name}: {error}</p>
  return data === undefined ? <p className="hint">Loading…</p> : <>{children(data)}</>
}

function Failures({ generation, bump }: { generation: number; bump: () => void }) {
  const w = useWrite(bump)
  return (
    <section aria-labelledby="failed">
      <h2 id="failed">Set aside</h2>
      <Loaded load={getLedger} generation={generation} name="the failure ledger">
        {ledger => {
          const aside = ledger.failed.filter(f => f.set_aside)
          const asked = ledger.retry
          return (
            <>
              <p className="hint">
                Files that failed every attempt; no sweep tries them again until you ask.
                {asked !== null && (asked.length ? ` A retry of ${asked.length} file(s) is waiting for the next sweep.`
                                                 : ' A retry of every failure is waiting for the next sweep.')}
              </p>
              {aside.length === 0 ? <p className="hint" data-none>Nothing is set aside.</p> : (
                <>
                  <table className="ruled-table" data-failed>
                    <thead><tr><th>File</th><th>Why</th><th>Failed</th><th><span className="sr-only">Retry</span></th></tr></thead>
                    <tbody>
                      {aside.map(f => (
                        <tr key={f.path} data-failure={f.path}>
                          <td className="name" title={f.path}>{fileName(f.path)}</td>
                          <td>{f.error}</td>
                          <td className="when">{f.at ? ago(new Date(f.at * 1000)) : ''}</td>
                          <td>
                            <button type="button" disabled={w.busy || asked?.length === 0 || !!asked?.includes(f.path)}
                                    data-retry={f.path} aria-label={`Retry ${fileName(f.path)}`}
                                    onClick={() => void w.run(async () => { await retry([f.path]); return `${fileName(f.path)} goes back in the queue at the next sweep.` })}>
                              {asked?.length === 0 || asked?.includes(f.path) ? 'Retry asked' : 'Retry'}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  <p className="row">
                    <button type="button" disabled={w.busy || asked?.length === 0} data-retry-all
                            onClick={() => void w.run(async () => { const r = await retry(); return `${r.requeued} file(s) go back in the queue at the next sweep.` })}>
                      Retry all {aside.length}
                    </button>
                  </p>
                </>
              )}
              {w.note}
              <h3>Still being written</h3>
              {ledger.waiting.length === 0 ? <p className="hint">Nothing is waiting for a recorder to finish.</p> : (
                <ul className="plain" data-waiting>
                  {ledger.waiting.map(p => <li key={p.path} title={p.path}>{fileName(p.path)}
                    {p.grew_at ? <span className="hint"> · last grew {ago(new Date(p.grew_at * 1000))}</span> : null}</li>)}
                </ul>
              )}
            </>
          )
        }}
      </Loaded>
    </section>
  )
}

function Priority({ generation, bump }: { generation: number; bump: () => void }) {
  const w = useWrite(bump)
  const [path, setPath] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    const p = path.trim()
    if (p) void w.run(async () => { await addFirst([p]); setPath(''); return `${fileName(p)} goes first at the next sweep.` })
  }
  return (
    <section aria-labelledby="first">
      <h2 id="first">Take first</h2>
      <p className="hint">The next sweep on this machine takes these before anything else. It does not interrupt a file in hand.</p>
      <Loaded load={getFirst} generation={generation} name="the priority list">
        {list => list.length === 0 ? <p className="hint">The list is empty.</p> : (
          <ol className="plain" data-first>
            {list.map(p => <li key={p.path} title={p.path}>{fileName(p.path)}{!p.present && <span className="tag warn">missing</span>}</li>)}
          </ol>
        )}
      </Loaded>
      <form className="add" onSubmit={submit}>
        <label>Media file <input value={path} onChange={e => setPath(e.target.value)} placeholder="/full/path/to/recording.mkv"
                                 spellCheck={false} data-first-path /></label>
        <button type="submit" disabled={w.busy || !path.trim()}>Take first</button>
        <button type="button" disabled={w.busy} onClick={() => void w.run(async () => { await clearFirst(); return 'The list is empty.' })}>Clear</button>
      </form>
      {w.note}
    </section>
  )
}

function Ignore({ generation, bump }: { generation: number; bump: () => void }) {
  const w = useWrite(bump)
  const [pattern, setPattern] = useState('')
  const [sha, setSha] = useState('')
  const shaOk = /^[0-9a-fA-F]{64}$/.test(sha.trim())
  return (
    <section aria-labelledby="ignore">
      <h2 id="ignore">Never catalog</h2>
      <p className="hint">Globs over the whole path, <code>/</code> separated, on both machines. <code>**/trimmed/**</code> ignores a folder anywhere.</p>
      <Loaded load={getIgnores} generation={generation} name="the ignore patterns">
        {ig => (
          <ul className="plain" data-ignores>
            {ig.builtin.map(p => <li key={`b${p}`}><code>{p}</code> <span className="hint">built in: macOS metadata files</span></li>)}
            {ig.config.map(p => <li key={`c${p}`}><code>{p}</code> <span className="hint">this machine's config</span></li>)}
            {ig.patterns.map(p => <li key={`p${p}`} data-pattern={p}><code>{p}</code></li>)}
            {ig.shas.map(s => <li key={`s${s}`} data-sha={s}><code>{s.slice(0, 12)}…</code> <span className="hint">this content, wherever it is</span></li>)}
          </ul>
        )}
      </Loaded>
      <form className="add" onSubmit={e => {
        e.preventDefault()
        const p = pattern.trim()
        if (p) void w.run(async () => { const r = await addIgnore(p); setPattern(''); return r.added ? `Ignoring ${r.pattern}.` : `${r.pattern} was already ignored.` })
      }}>
        <label>Pattern <input value={pattern} onChange={e => setPattern(e.target.value)} spellCheck={false} data-ignore-pattern /></label>
        <button type="submit" disabled={w.busy || !pattern.trim() || pattern.trim().startsWith('#')}>Ignore</button>
      </form>
      <form className="add" onSubmit={e => {
        e.preventDefault()
        if (shaOk) void w.run(async () => { const r = await addIgnoreSha(sha.trim()); setSha(''); return r.added ? 'Ignoring that content.' : 'That content was already ignored.' })
      }}>
        <label>sha256 <input value={sha} onChange={e => setSha(e.target.value)} spellCheck={false} size={40} data-ignore-sha /></label>
        <button type="submit" disabled={w.busy || !shaOk}>Ignore content</button>
      </form>
      {w.note}
    </section>
  )
}

function Review({ generation }: { generation: number }) {
  return (
    <>
      <section aria-labelledby="absent">
        <h2 id="absent">Media gone</h2>
        <Loaded load={getAbsent} generation={generation} name="absent records">
          {rows => rows.length === 0 ? <p className="hint">Every transcript still has its media.</p> : (
            <ul className="plain" data-absent>
              {rows.map(r => <li key={r.record}><a href={transcriptLink(r.record)}>{fileName(r.record).replace(/\.json$/, '')}</a>
                <span className="hint"> · {r.record.split('/')[0]} · {r.chars.toLocaleString()} characters</span></li>)}
            </ul>
          )}
        </Loaded>
      </section>
      <section aria-labelledby="duplicates">
        <h2 id="duplicates">Duplicates</h2>
        <Loaded load={getDuplicates} generation={generation} name="duplicates">
          {groups => groups.length === 0 ? <p className="hint">No content is in more than one place.</p> : (
            <ul className="plain" data-duplicates>
              {groups.map(g => (
                <li key={g.sha256} className={g.pending_move ? 'pending-move' : undefined} data-pending-move={g.pending_move || undefined}>
                  <code>{g.sha256.slice(0, 12)}</code>
                  {g.pending_move && <span className="tag warn">a move not yet consolidated</span>}
                  <ul className="plain">
                    {g.records.map(r => <li key={r.record}><a href={transcriptLink(r.record)}>{r.record}</a>
                      <span className="hint"> · {r.media ?? '?'}</span></li>)}
                  </ul>
                </li>
              ))}
            </ul>
          )}
        </Loaded>
      </section>
      <section aria-labelledby="log">
        <h2 id="log">Catalog events</h2>
        <Loaded load={() => getLog(25)} generation={generation} name="the event log">
          {events => events.length === 0 ? <p className="hint">No catalog events yet.</p> : (
            <table className="ruled-table" data-log>
              <thead><tr><th>When</th><th>Machine</th><th>What</th></tr></thead>
              <tbody>
                {events.map((e, i) => (
                  <tr key={`${e.date}${i}`}><td className="when">{e.date.replace('T', ' ').slice(0, 16)}</td>
                    <td>{e.machine}</td><td className="name">{e.subject}</td></tr>
                ))}
              </tbody>
            </table>
          )}
        </Loaded>
      </section>
      <section aria-labelledby="recent">
        <h2 id="recent">Newest here</h2>
        <Loaded load={() => getRecent(10)} generation={generation} name="recent recordings">
          {rows => rows.length === 0 ? <p className="hint">Nothing transcribed on this machine yet.</p> : (
            <ul className="plain" data-recent>
              {rows.map(r => <li key={r.record}><a href={transcriptLink(r.record)}>{fileName(r.media)}</a>
                <span className="hint"> · {ago(new Date(r.recorded_at * 1000))}</span></li>)}
            </ul>
          )}
        </Loaded>
      </section>
    </>
  )
}

export function CatalogScreen() {
  const [generation, setGeneration] = useState(0)
  const bump = () => setGeneration(g => g + 1)
  return (
    <div className="catalog">
      <h1>Catalog</h1>
      <div className="sheets">
        <Failures generation={generation} bump={bump} />
        <Priority generation={generation} bump={bump} />
        <Ignore generation={generation} bump={bump} />
        <Review generation={generation} />
      </div>
    </div>
  )
}
