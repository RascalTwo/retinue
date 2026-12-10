// What can be done to one recording, under its transcript: download it, and, on the
// machine that owns it, group its voices, drop it, ignore its path, and delete its media. Another machine's record shows the same controls disabled, saying
// why: only the owner may change its files or reach its media (docs/DESIGN.md#identity).
import { useState } from 'react'
import { deleteMedia, dropRecord, getActions, groupVoices, ignoreRecord, renderUrl } from './api.ts'
import { sizeText } from './format.ts'
import { Modal } from './Session.tsx'
import { jobText, type JobState } from './useJob.ts'
import { useLoad } from './usePoll.ts'
import { useWrite } from './useWrite.tsx'

const FORMATS = ['txt', 'srt', 'vtt', 'tsv'] as const
type Dialog = 'drop' | 'delete'

/** The id of a finished voice grouping on `record`, or '': part of a load key, so a
 *  finished job reloads what it changed. */
export const passDone = (job: JobState, record: string) =>
  job.job?.kind === 'voices' && job.job.state === 'done' && job.job.record !== null &&
  (record === job.job.record || record.endsWith(`/records/${job.job.record}`)) ? job.job.id : ''

/** `job`: the Transcript screen's, whose finished pass on this record reloads both. */
export function RecordActions({ record, name, job, onDropped }:
  { record: string; name: string; job: JobState; onDropped: () => void }) {
  const [generation, setGeneration] = useState(0)
  const { data: a, error } = useLoad(() => getActions(record), `${record}\n${generation}\n${passDone(job, record)}`)
  const [dialog, setDialog] = useState<Dialog>()
  const { busy, said, setSaid, run, note } = useWrite(() => setGeneration(g => g + 1))
  const [typed, setTyped] = useState('')

  /** A write that closes the dialog it came from once it worked. */
  const act = (work: () => Promise<string>, after?: () => void) =>
    run(work, () => { setDialog(undefined); after?.() })
  const open = (d: Dialog) => { setSaid(undefined); setTyped(''); setDialog(d) }

  const downloads = (
    <p className="row downloads" data-downloads>
      <span className="hint">Download</span>
      {FORMATS.map(f => (
        <a key={f} href={renderUrl(record, f)} download={`${name}.${f}`} data-format={f}>{f}</a>
      ))}
    </p>
  )
  if (error) return <>{downloads}<p className="problem" role="alert">Actions unavailable: {error}</p></>
  if (!a) return downloads

  const mine = a.mine
  const noMedia = mine && !a.media_exists ? `${a.media_name} is not on this machine any more` : null
  const passRunning = job.running && job.job?.kind === 'voices'
  // One reason per control that cannot be used, shown beside it.
  const why = (extra?: string | null) => (!mine ? a.why_not : extra) ?? undefined
  const ours = job.job && job.job.record === a.record ? job.job : null
  // The server refuses these while a job works on this record (409 busy): it would write
  // back the copy it read over them.
  const jobHere = ours?.state === 'running' ? 'voices are being grouped on this recording' : null

  return (
    <section className="record-actions" aria-label="Recording actions" data-actions data-mine={mine}>
      {downloads}
      <div className="row">
        <button type="button" disabled={!mine || !!noMedia || job.running} data-act-voices
                title={why(noMedia ?? (job.running ? 'a job is running' : null))}
                onClick={() => void act(async () => {
                  job.started(await groupVoices(record, a.voice_pass))
                  return 'Grouping voices. DiariZen takes minutes; then name them under Review.'
                })}>
          {passRunning && ours ? 'Grouping voices…' : a.voice_pass ? 'Group voices again' : 'Group voices'}
        </button>
        <button type="button" disabled={!mine || busy || !!jobHere} data-act-ignore title={why(jobHere)}
                onClick={() => void act(async () => {
                  const r = await ignoreRecord(record)
                  return r.added ? `Ignored: steno will not catalog ${a.media_name} again.` : 'Already ignored.'
                })}>Ignore this path</button>
        <button type="button" disabled={!mine || busy || !!jobHere} data-act-drop title={why(jobHere)} onClick={() => open('drop')}>
          Drop transcript
        </button>
        <button type="button" className="danger" disabled={!mine || !!noMedia || busy || !!jobHere} data-act-delete
                title={why(noMedia ?? jobHere)} onClick={() => open('delete')}>Delete media file…</button>
      </div>
      {!mine && <p className="hint" data-why-not>{a.why_not}</p>}
      {mine && jobHere && <p className="hint" data-busy>Drop, delete and ignore wait: {jobHere}.</p>}
      {ours && <p className={ours.state === 'failed' ? 'problem' : 'hint'} role="status" data-job={ours.state}>{jobText(ours)}</p>}
      {note}

      {dialog === 'delete' && (
        <Modal kind="delete" onClose={() => setDialog(undefined)}>
          <h2 id="modal-title">Delete this recording from disk?</h2>
          <p className="path">{a.media_path}</p>
          <p className="hint">{sizeText(a.size)}. On a Mac the file goes to the Trash; elsewhere it is deleted for good. The transcript
            stays, and the next sweep marks its media gone.</p>
          <form onSubmit={e => {
            e.preventDefault()
            if (typed === a.media_name) void act(async () => {
              const r = await deleteMedia(record, typed)
              return `Deleted ${r.path} (${sizeText(r.bytes)}).${r.trash ? ` It is in the Trash: ${r.trash}` : ''}`
            })
          }}>
            <label className="confirm-name"><span>Type the file name, <strong>{a.media_name}</strong>, to confirm</span>
              <input name="confirm" autoComplete="off" spellCheck={false} value={typed}
                     onChange={e => setTyped(e.target.value)} data-confirm-name />
            </label>
            {said && !said.ok && <p className="problem" role="alert">{said.text}</p>}
            <div className="row">
              <button type="button" onClick={() => setDialog(undefined)}>Keep it</button>
              <button type="submit" className="danger" data-modal-confirm disabled={typed !== a.media_name || busy}>
                Delete {a.media_name}
              </button>
            </div>
          </form>
        </Modal>
      )}
      {dialog === 'drop' && (
        <Modal kind="drop" onClose={() => setDialog(undefined)}>
          <h2 id="modal-title">Drop this transcript?</h2>
          <p>The record is removed, and the next sweep transcribes {a.media_name} again.</p>
          <p className="hint">Human labels on it stay in the overlay but only apply if the new transcript has the same lines.</p>
          <div className="row">
            <button type="button" onClick={() => setDialog(undefined)}>Keep it</button>
            <button type="button" className="danger" data-modal-confirm disabled={busy}
                    onClick={() => void act(async () => { await dropRecord(record); return 'Dropped.' }, onDropped)}>
              Drop
            </button>
          </div>
        </Modal>
      )}
    </section>
  )
}
