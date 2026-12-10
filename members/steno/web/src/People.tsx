// The voice library: who steno can suggest, from how many voiceprints on each machine, and
// how well it knows each of them; renaming a person everywhere; and the human labels whose
// voiceprints a review could not take at the time. Only a review grows the library (docs/SPEAKERS.md).
import { useState, type FormEvent } from 'react'
import { enrolDeferred, getPeople, getScorecard, renamePerson, type Person } from './api.ts'
import { errorText } from './format.ts'
import { jobText, useJob } from './useJob.ts'
import { useLoad } from './usePoll.ts'
import { useWrite } from './useWrite.tsx'

function Rename({ person, onDone }: { person: Person; onDone: (text: string) => void }) {
  const [name, setName] = useState(person.name)
  const [isNew, setIsNew] = useState(false)
  const { busy, said, run, note } = useWrite()
  const submit = (e: FormEvent) => {
    e.preventDefault()
    void run(async () => {
      const r = await renamePerson(person.name, name, isNew)
      return `${r.old} is ${r.new} now: ${r.segments} line(s) in ${r.records} recording(s)` +
             `${r.profiles ? ', and this machine\'s voiceprints' : ''}.`
    }, onDone)     // the list says it, and closes this form: only a failure is said here
  }
  return (
    <form className="rename-person" onSubmit={submit} aria-busy={busy} data-rename-form>
      <label>New name <input name="new-name" value={name} onChange={e => setName(e.target.value)}
                             spellCheck={false} data-new-name /></label>
      <label className="row"><input type="checkbox" checked={isNew} onChange={e => setIsNew(e.target.checked)} data-new-person />
        a new person, not a spelling of someone steno knows</label>
      <button type="submit" className="primary" disabled={busy || !name.trim() || name.trim() === person.name}>
        {busy ? 'Renaming… (reads every transcript)' : 'Rename everywhere'}
      </button>
      {said?.ok === false && note}
    </form>
  )
}

export function PeopleScreen() {
  const [generation, setGeneration] = useState(0)
  const job = useJob()
  // A finished enrolment changes both lists: its id is part of their keys.
  const done = job.job?.state === 'done' ? job.job.id : ''
  const people = useLoad(getPeople, `people\n${generation}\n${done}`)
  const scores = useLoad(getScorecard, `scorecard\n${generation}\n${done}`)
  const [renaming, setRenaming] = useState<string>()
  const { setSaid, note } = useWrite()
  const here = people.data?.this_machine

  const start = async (work: () => ReturnType<typeof enrolDeferred>) => {
    try { job.started(await work()); setSaid(undefined) } catch (e) { setSaid({ ok: false, text: errorText(e) }) }
  }

  return (
    <div className="people">
      <h1>People</h1>
      {note}
      {job.job && <p className={job.job.state === 'failed' ? 'problem' : 'hint'} role="status" data-job={job.job.state}>{jobText(job.job)}</p>}

      <section aria-labelledby="library">
        <h2 id="library">Voice profiles</h2>
        {people.error && <p className="problem" role="alert">Could not load profiles: {people.error}</p>}
        {!people.data ? !people.error && <p className="hint">Loading…</p>
          : people.data.people.length === 0 ? <p className="hint">No one is enrolled yet.</p> : (
            <table className="ruled-table" data-people>
              <thead><tr><th>Name</th><th className="num">Voiceprints</th><th>By machine</th><th><span className="sr-only">Rename</span></th></tr></thead>
              <tbody>
                {people.data.people.map(p => [
                  <tr key={p.name} data-person={p.name}>
                    <td className="name">{p.name}
                      {p.aliases.length > 0 && <span className="hint"> · also {p.aliases.join(', ')}</span>}
                    </td>
                    <td className="num">{p.voiceprints}</td>
                    <td>{Object.entries(p.machines).map(([m, n]) => `${m}${m === here ? ' (here)' : ''} ${n}`).join(' · ')}</td>
                    <td>
                      <button type="button" data-rename={p.name} aria-expanded={renaming === p.name}
                              onClick={() => setRenaming(r => r === p.name ? undefined : p.name)}>
                        {renaming === p.name ? 'Cancel' : 'Rename'}
                      </button>
                    </td>
                  </tr>,
                  renaming === p.name && (
                    <tr key={`${p.name} rename`} className="rename-row">
                      <td colSpan={4}>
                        <Rename person={p} onDone={text => {
                          setRenaming(undefined); setSaid({ ok: true, text }); setGeneration(g => g + 1)
                        }} />
                      </td>
                    </tr>
                  ),
                ])}
              </tbody>
            </table>
          )}
      </section>

      <section aria-labelledby="scorecard">
        <h2 id="scorecard">How well steno knows each voice</h2>
        <p className="hint">Each line a review named, guessed the way steno suggests a name, from the library without that
          line's own recording. Someone in only one recording can't be graded yet: without it, steno has none of their voice.</p>
        {scores.error && <p className="problem" role="alert">Could not grade the library: {scores.error}</p>}
        {!scores.data ? !scores.error && <p className="hint">Grading…</p>
          : scores.data.length > 0 && (
            <table className="ruled-table" data-scorecard>
              <thead><tr><th>Name</th><th className="num">Recordings</th><th className="num">Lines</th>
                <th className="num">Right</th><th className="num">Unnamed</th><th className="num">Named as someone else</th>
                <th className="num">Others named as them</th></tr></thead>
              <tbody>
                {scores.data.map(s => (
                  <tr key={s.name} data-score={s.name}>
                    <td className="name">{s.name}</td>
                    <td className="num">{s.recordings}</td>
                    <td className="num">{s.lines}</td>
                    {s.testable
                      ? <><td className="num" data-right>{s.right}</td><td className="num">{s.unnamed}</td><td className="num">{s.misnamed}</td></>
                      : <td colSpan={3} className="hint">one recording only</td>}
                    <td className="num" data-wrongly>{s.wrongly_theirs}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
      </section>

      <section aria-labelledby="deferred">
        <h2 id="deferred">Deferred enrolments</h2>
        <p className="hint">A review saves its labels even when it cannot take their voiceprints (no model here, or the
          other machine asleep). This takes them now: every human label with no voiceprint yet, one commit.</p>
        <button type="button" disabled={job.running} data-enrol-deferred onClick={() => void start(enrolDeferred)}>
          Enrol deferred voiceprints
        </button>
      </section>
    </div>
  )
}
