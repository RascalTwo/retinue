import { useEffect, useRef, useState } from 'react'
import { clipFailure, clipUrl, getTranscript, type Line } from './api.ts'
import { clock, decisionText, recordedLabel, speakerText } from './format.ts'
import { Labeller } from './Labeller.tsx'
import { pending, useReview } from './reviewStore.ts'
import { passDone, RecordActions } from './RecordActions.tsx'
import { CaptureTags } from './Recordings.tsx'
import { useJob } from './useJob.ts'
import { useLoad } from './usePoll.ts'

type Playing = { index: number; state: 'loading' | 'playing' | 'failed'; problem?: string }

export function TranscriptScreen({ params }: { params: URLSearchParams }) {
  const record = params.get('record') ?? ''
  const raw = params.get('at')
  const at = raw !== null && /^\d+$/.test(raw) ? raw : null     // a line number, or nothing
  const review = useReview()
  // A commit or discard changes what the records say: reload then.
  // …and so does grouping its voices (passDone below).
  const [dropped, setDropped] = useState<string>()
  const job = useJob()
  const { data, error } = useLoad(() => getTranscript(record),
                                  `${record}\n${review.generation}\n${passDone(job, record)}`)
  const [playing, setPlaying] = useState<Playing>()
  const [selected, setSelected] = useState<number>()
  const decisions = pending(review.status)
  const audio = useRef<HTMLAudioElement>(null)
  const playable = data?.media !== 'absent'

  // Arriving from a search hit or the review card: bring that line into view and focus it.
  useEffect(() => {
    if (!data || at === null) return
    const line = document.querySelector<HTMLElement>(`[data-line="${at}"] [data-open-line]`)
    line?.scrollIntoView({ block: 'center' })
    line?.focus({ preventScroll: true })
  }, [data, at])

  const play = async (line: Line) => {
    const player = audio.current
    if (!player || !playable) return
    const url = clipUrl(record, line.start, line.end)
    setPlaying({ index: line.index, state: 'loading' })
    player.src = url
    try {
      await player.play()
      setPlaying({ index: line.index, state: 'playing' })
    } catch (e) {
      // A newer play() or a pause took over: not a failure. Nor is it one if another
      // line was clicked while the reason was being fetched.
      if (e instanceof DOMException && e.name === 'AbortError') return
      if (player.getAttribute('src') !== url) return
      const problem = await clipFailure(url, e)
      if (player.getAttribute('src') === url) setPlaying({ index: line.index, state: 'failed', problem })
    }
  }
  /** Clicking the line that is playing stops it; any other line starts. */
  const toggle = (line: Line) => {
    if (playing?.index === line.index && playing.state === 'playing') audio.current?.pause()
    else void play(line)
  }

  if (dropped === record) {
    return (
      <p className="hint" role="status" data-dropped>Dropped. The next sweep on this machine transcribes it
        again. <a href="#/recordings">Back to Recordings</a></p>
    )
  }
  if (error) return <p className="problem" role="alert">Could not open this transcript: {error}</p>
  if (!data) return <p className="hint">Loading…</p>
  return (
    <div className="transcript">
      <h1>{data.name}</h1>
      <p className="hint" title={data.media_path}>
        {recordedLabel(data.recorded)} · {data.machine} · {data.lines.length} line{data.lines.length === 1 ? '' : 's'}
        {playable ? ' · click a line to hear it and label it' : ' · media gone, transcript only: click a line to label it'}
        <CaptureTags capture={data.capture} />
      </p>
      <RecordActions record={data.record} name={data.name} job={job} onDropped={() => setDropped(record)} />
      <audio ref={audio} onEnded={() => setPlaying(undefined)}
             onPause={() => setPlaying(p => p?.state === 'playing' ? undefined : p)} />
      {playing?.state === 'failed' && (
        <p className="problem clip-problem" role="alert" data-clip-problem>
          Cannot play {clock(data.lines[playing.index]?.start ?? 0)}: {playing.problem}
        </p>
      )}
      <ol className="lines">
        {data.lines.map(line => {
          const sure = line.speaker?.name ? 'solid' : 'unknown'
          const now = playing?.index === line.index ? playing.state : undefined
          const id = `${data.record}#${line.index}`
          const decision = decisions.get(id)
          const open = selected === line.index
          return (
            <li key={line.index} data-line={line.index} data-selected={open || undefined}
                className={[String(line.index) === at && 'target', open && 'selected'].filter(Boolean).join(' ') || undefined}>
              {playable ? (
                <button type="button" className="time play" data-play data-state={now} onClick={() => toggle(line)}
                        aria-pressed={now === 'playing'} aria-busy={now === 'loading'}
                        aria-label={`Play ${clock(line.start)}`}>{clock(line.start)}</button>
              ) : <span className="time">{clock(line.start)}</span>}
              <button type="button" className="line" data-open-line aria-expanded={open}
                      onClick={() => { setSelected(line.index); toggle(line) }}>
                {decision ? (
                  <span className="speaker pending" data-pending={decision.action}
                        title={`was: ${speakerText(line.speaker)}; saved when the review is Done`}>
                    → {decisionText(decision)}
                  </span>
                ) : line.probable ? (
                  <span className="speaker probable" data-speaker="probable"
                        title="the voice library's guess; no person has confirmed it">probably {line.probable}?</span>
                ) : <span className={`speaker ${sure}`} data-speaker={sure}>{speakerText(line.speaker)}</span>}
                <span className="said">{line.text.trim()}</span>
              </button>
              {open && (
                <div className="inline-label">
                  <p className="hint">
                    {line.speaker ? 'a person named this line'
                      : line.probable ? `nobody has named this line; the voice sounds like ${line.probable}`
                      : 'nobody has named this line'}
                    {decision && ` · your answer: ${decisionText(decision)}, not saved yet`}
                  </p>
                  <Labeller target={{ ...line, id, record: data.record }} />
                </div>
              )}
            </li>
          )
        })}
      </ol>
    </div>
  )
}
