import { useState } from 'react'
import { getProgress, getStatus, putGear, type ProgressRow, type Stage, type Status } from './api.ts'
import { ago, duration, eta, fileName, percent, powerText } from './format.ts'
import { usePoll } from './usePoll.ts'

// This machine is cheap to ask and changes by the minute; the others change only
// when a sync brings their published numbers in.
const LIVE_MS = 5_000
const OTHERS_MS = 30_000

function Bar({ done, queued, label }: { done: number; queued: number; label: string }) {
  return (
    <div className="bar" role="progressbar" aria-label={label}
         aria-valuemin={0} aria-valuemax={done + queued} aria-valuenow={done}>
      <span style={{ width: `${percent(done, queued)}%` }} />
    </div>
  )
}

function Estimate({ s }: { s: Status }) {
  const transcribe = s.stages.find(st => st.stage === 'transcribe')
  if (transcribe?.gear === 'off') return <>Transcription is off on this machine.</>
  if (s.on_battery && transcribe?.gear === 'normal') {
    return <>Paused: on battery. Put transcribe in turbo to keep going.</>
  }
  if (!s.queued) return <>Nothing left to transcribe.</>
  const left = eta(s.queued, s.pace)
  if (left === null || !s.pace) {
    return <>No estimate yet: the sweep has not timed two transcriptions on this machine.</>
  }
  return (
    <>
      <strong data-eta>{duration(left)}</strong>, at {duration(s.pace.seconds_per_file)} per
      recording (median of the last {s.pace.files})
    </>
  )
}

const GEARS: Stage['gear'][] = ['off', 'normal', 'turbo']

/** Why a stage is not running, when its gear alone does not say. */
const idle = (st: Stage, onBattery: boolean) =>
  !st.enabled ? 'not enabled here' : st.gear === 'normal' && onBattery ? 'paused: on battery' : ''

// One stage at a time, and no switch for all of them: one click must never reset every
// stage's gear at once.
function Gears({ s, onChange }: { s: Status; onChange: (stages: Stage[]) => void }) {
  const [saving, setSaving] = useState<string>()
  const [error, setError] = useState<string>()
  const set = async (stage: Stage['stage'], gear: Stage['gear']) => {
    setSaving(stage)
    try {
      onChange(await putGear(stage, gear))
      setError(undefined)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
    setSaving(undefined)
  }
  return (
    <div className="gears">
      <h3>Stages on this machine</h3>
      <p className="hint">
        Off: the daemon never runs it. Normal: low priority, paused on battery.
        Turbo: normal priority, on battery too.
      </p>
      {s.stages.map(st => (
        <fieldset key={st.stage} data-stage={st.stage} disabled={saving === st.stage}>
          <legend>{st.stage}</legend>
          {GEARS.map(g => (
            <label key={g}>
              <input type="radio" name={`gear-${st.stage}`} value={g} checked={st.gear === g}
                     onChange={() => void set(st.stage, g)} />
              {g}
            </label>
          ))}
          {idle(st, s.on_battery) && <span className="hint">{idle(st, s.on_battery)}</span>}
        </fieldset>
      ))}
      {error && <p className="problem" role="alert">The gear did not change: {error}</p>}
    </div>
  )
}

function ThisMachine({ s, onGears }: { s: Status; onGears: (stages: Stage[]) => void }) {
  const upNext = s.next.filter(p => p !== s.processing?.path)
  return (
    <section className="column" aria-labelledby="this-machine">
      <h2 id="this-machine">{s.machine} <span className="tag">this machine, live</span></h2>
      <p className="figure">
        <span className="big" data-done>{s.records.toLocaleString()}</span>
        <span className="of"> of {(s.records + s.queued).toLocaleString()} recordings transcribed</span>
      </p>
      <Bar done={s.records} queued={s.queued} label={`${s.machine} progress`} />
      <dl className="facts">
        <dt>Queued</dt>
        <dd data-queued>{s.queued.toLocaleString()}</dd>
        <dt>Time left</dt>
        <dd><Estimate s={s} /></dd>
        <dt>Now</dt>
        <dd data-processing>
          {s.processing
            ? <>Transcribing <strong>{fileName(s.processing.path)}</strong>, started{' '}
                {ago(new Date(s.processing.since * 1000))}</>
            : 'Idle between sweeps'}
        </dd>
        <dt>Power</dt>
        <dd data-power className={s.on_battery ? 'warn' : undefined}>{powerText(s.power, s.on_battery)}</dd>
        <dt>Last sweep</dt>
        <dd>{s.last_sweep ? ago(new Date(s.last_sweep * 1000)) : 'Never'}</dd>
        <dt>Sync</dt>
        <dd>{s.sync}</dd>
        {s.waiting > 0 && (
          <>
            <dt>Still recording</dt>
            <dd>{s.waiting} not finished writing</dd>
          </>
        )}
        {s.failed.length > 0 && (
          <>
            <dt>Set aside</dt>
            <dd className="warn">
              {s.failed.length} failed {s.max_attempts} times (<code>steno retry</code> requeues)
            </dd>
          </>
        )}
      </dl>
      <Gears s={s} onChange={onGears} />
      {upNext.length > 0 && (
        <>
          <h3>Up next</h3>
          <ol className="queue">
            {upNext.map(p => <li key={p} title={p}>{fileName(p)}</li>)}
          </ol>
        </>
      )}
    </section>
  )
}

function OtherMachines({ rows }: { rows: ProgressRow[] | undefined }) {
  const others = rows?.filter(r => !r.live)
  return (
    <section className="column others" aria-labelledby="other-machines">
      <h2 id="other-machines">Other machines</h2>
      {others === undefined ? <p className="hint">Loading…</p>
        : others.length === 0 ? <p className="hint">No other machine has published its progress.</p>
        : others.map(r => (
          <article key={r.machine} className="machine" data-machine={r.machine}>
            <h3>{r.machine}</h3>
            <p className="figure small">
              <span className="big">{r.done.toLocaleString()}</span>
              <span className="of"> of {(r.done + r.queued).toLocaleString()}</span>
            </p>
            <Bar done={r.done} queued={r.queued} label={`${r.machine} progress`} />
            <p className="hint">
              {r.queued.toLocaleString()} queued, as last published
              {r.as_of ? ` ${ago(new Date(r.as_of))}` : ''}
            </p>
          </article>
        ))}
    </section>
  )
}

export function StatusScreen() {
  const status = usePoll(getStatus, LIVE_MS)
  const progress = usePoll(getProgress, OTHERS_MS)
  const s = status.data
  return (
    <div className="status">
      <h1>Status</h1>
      {status.error && (
        <p className="problem" role="alert">
          Cannot reach steno ui ({status.error}).
          {status.at ? ` Showing numbers from ${status.at.toLocaleTimeString()}.` : ''}
        </p>
      )}
      {s ? (
        <>
        <div className="pad">
          <ThisMachine s={s} onGears={stages => { status.setData({ ...s, stages }); status.refresh() }} />
          <OtherMachines rows={progress.data} />
        </div>
        </>
      ) : !status.error && <p className="hint">Loading…</p>}
    </div>
  )
}
