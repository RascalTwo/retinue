// One recording's voices, one at a time, big and calm: hear a few clips of a voice, answer
// with one key. Then, optionally, the lines where voices overlap, one by one. Decisions
// land in the session; Done commits them all at once.
import { useEffect, useRef, useState, type RefObject } from 'react'
import { getPlaceholder, getSuggestion, getTranscript, getVoiceRecords, resetRecording, type Action, type LiveSuggestion, type ReviewItem, type VoiceRecord } from './api.ts'
import { Modal } from './Session.tsx'
import { ClipPlayer, type Player } from './ClipPlayer.tsx'
import { clock, countsText, decisionText, errorText, fileName, speakerText } from './format.ts'
import { Labeller, guessOf } from './Labeller.tsx'
import { href } from './route.ts'
import { act, setNotHere, start, undo, useReview } from './reviewStore.ts'
import { useLoad } from './usePoll.ts'

const KIND: Record<ReviewItem['kind'], string> = {
  picked: 'picked from a transcript',
  group: 'one voice: who is it?',
  crosstalk: 'two voices overlap here: who said this line?',
  split: 'a line from a voice you split',
}

/** Where a key press is someone else's: a link's Enter, a button's Space, typing. */
const OWN_KEYS = 'a, button, input, select, textarea, [contenteditable], [role="dialog"], dialog'

/** The first undecided item at or after `from`, wrapping; -1 when all are decided. */
function nextOpen(items: ReviewItem[], from: number): number {
  for (let k = 0; k < items.length; k++) {
    const i = (from + k) % items.length
    if (!items[i]?.decision) return i
  }
  return -1
}

export function ReviewScreen() {
  const { status, busy, generation } = useReview()
  // The cursor belongs to one session: a new one starts at its first open line.
  // (`generation` moves on every commit and discard; `started` covers the CLI's sessions)
  const session = `${generation} ${status?.started ?? ''}`
  const [cursor, setCursor] = useState<{ session: string; pos: number }>()
  const pos = cursor?.session === session ? cursor.pos : undefined
  const setPos = (p: number) => setCursor({ session, pos: p })
  const items = status?.open ? status.items : []
  const at = pos ?? nextOpen(items, 0)
  const item = at >= 0 ? items[at] : undefined
  // Who this item sounds like now: asked again whenever the session's answers change, so a
  // voice named a moment ago is suggested on the next overlapping line.
  const answered = items.filter(i => i.decision).length
  const absent = status?.open ? status.not_here : []
  const live = useLoad(() => item ? getSuggestion(item.id) : Promise.resolve(null),
                       `${item?.id ?? ''}\n${answered}\n${absent.join('|')}`)
  // The live guess; without one (no model here), what the voice pass stored, which already
  // cleared the strict cross-meeting rule.
  const stored: LiveSuggestion | undefined = item?.suggestion ? { ...item.suggestion, source: 'library', confident: true } : undefined
  const suggestion = live.data ?? stored
  // A confident guess is on the Yes button; a weak one is pre-typed into the name box, shown
  // as "Closest match". Y takes either: the card says which it is.
  const sure = suggestion?.confident ? suggestion : undefined
  const target = item && { ...item, suggestion: sure ?? null }
  const looking = !('data' in live) && !live.error
  const rename = useRef<HTMLInputElement>(null)
  const playerRef = useRef<Player>({ toggle: () => {}, pause: () => {}, mix: () => {} })

  const decided = (action: Action, name: string | null) => {
    // on to the first item still open after this one (-1: all answered)
    setPos(nextOpen(items.map((it, i) => i === at ? { ...it, decision: { action, name } } : it), at + 1))
  }
  const takeBack = async () => {
    const before = items
    const now = await undo()
    if (!now) return
    const i = now.items.findIndex((it, k) => JSON.stringify(it.decision) !== JSON.stringify(before[k]?.decision))
    if (i >= 0) setPos(i)
  }

  // Keys: the screen is keyboard-first, but only while focus is on the page or the
  // card. A focused link, button or field keeps its own keys; so does a dialog.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!items.length || document.querySelector('dialog[open]')) return
      const t = e.target
      if (t !== document.body && !(t instanceof Element && t.closest('.review') && !t.closest(OWN_KEYS))) return
      const undoKey = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z'
      if (!item) {                       // all answered: going back or undoing still make sense
        if (e.key === 'ArrowLeft' || e.key.toLowerCase() === 'k') setPos(items.length - 1)
        else if ((undoKey || (e.key.toLowerCase() === 'u' && !e.metaKey && !e.ctrlKey)) && !busy) { e.preventDefault(); void takeBack() }
        return
      }
      if (e.metaKey || e.ctrlKey || e.altKey) { if (!undoKey) return }
      const k = e.key.toLowerCase()
      const run = (fn: () => unknown) => { e.preventDefault(); if (!busy) void fn() }
      if (undoKey || k === 'u') run(takeBack)
      else if (k === 'enter' || k === 'y') {
        // Y takes the confident suggestion; failing that, the name in the box (a weak guess
        // pre-typed there, or one typed); with neither, it goes to the box to type one.
        run(() => {
          const guess = target ? guessOf(target) : null
          if (guess) return act(item.id, 'confirm', guess).then(s => s && decided('confirm', guess))
          const box = rename.current
          if (box?.value.trim()) box.form?.requestSubmit()
          else box?.focus()
        })
      } else if (k === 'r') run(() => { rename.current?.focus(); rename.current?.select() })   // typing replaces a typed-in guess
      else if (k === 's') run(() => act(item.id, 'several').then(s => s && decided('several', null)))
      else if (k === 'n') run(() => act(item.id, 'reject').then(s => s && decided('reject', null)))
      else if (k === 'x') run(() => act(item.id, 'unknown').then(s => s && decided('unknown', null)))
      else if (k === 'g') run(async () => {
        const name = await getPlaceholder()
        if (await act(item.id, 'rename', name, { new: true })) decided('rename', name)
      })
      else if (k === 'arrowright' || k === 'j') run(() => setPos(Math.min(items.length - 1, at + 1)))
      else if (k === 'arrowleft' || k === 'k') run(() => setPos(Math.max(0, at - 1)))
      else if (k === ' ' || k === 'p') { e.preventDefault(); playerRef.current.toggle() }
      else if (item.kind === 'group' && /^[1-9]$/.test(k)) { e.preventDefault(); playerRef.current.clip?.(Number(k) - 1) }
      else if (k === 'escape') playerRef.current.pause()
      else if (k === 'm') { e.preventDefault(); playerRef.current.mix() }
      else if (k === 'v') { e.preventDefault(); playerRef.current.video?.() }
      else if (k === 'c') { e.preventDefault(); playerRef.current.context?.() }
      else if (k === 'e') { e.preventDefault(); playerRef.current.even?.() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (!status) return <p className="hint">Loading…</p>
  if (!status.open) {
    return (
      <section className="review">
        <h1>Review</h1>
        <p className="lede">Name the voices in a recording: hear a few clips of each, say who it is. Nothing is
          written until you press Done, and then it is one commit you can see in git.</p>
        <VoiceRecordings busy={busy} />
      </section>
    )
  }
  if (!items.length) {
    return (
      <section className="review">
        <h1>Review</h1>
        <p className="lede">Nothing needs a human right now. Label any line from its transcript instead.</p>
      </section>
    )
  }
  const line = `Line ${at >= 0 ? at + 1 : items.length} of ${items.length}`
  const voices = items.some(it => it.kind === 'group')
  return (
    <section className="review">
      <h1>Review</h1>
      <p className="progress" data-progress>
        <strong aria-hidden="true">{at >= 0 ? at + 1 : items.length} of {items.length}</strong>
        <span className="hint"> · {countsText(status.counts)} · {status.counts.pending ?? 0} to go</span>
      </p>
      {voices && <VoicesProgress items={items} />}
      {absent.length > 0 && (
        <p className="hint" data-not-here>Not in this recording, never suggested: {absent.map(n => (
          <button key={n} type="button" className="link" title="Put them back" onClick={() => void setNotHere(n, true)}>{n} ×</button>
        ))}</p>
      )}
      <p className="sr-only" aria-live="polite" data-live>{item ? `${line}: ${KIND[item.kind]}` : 'All lines answered.'}</p>
      {item ? (item.kind === 'group'
        ? <GroupCard key={item.id} item={item} suggestion={suggestion} looking={looking} rename={rename} playerRef={playerRef} onDecided={decided} />
        : <Card key={item.id} item={item} suggestion={suggestion} looking={looking} rename={rename} playerRef={playerRef} onDecided={decided} />)
        : (
          <div className="card done" data-all-decided>
            <p className="lede">All {items.length} lines have an answer.</p>
            <p className="hint">Press Done above to save them as one commit, or go back with ← to change one.</p>
          </div>
        )}
      {items.length > 0 && (
        <p className="card-nav">
          <button type="button" data-back disabled={at === 0} onClick={() => setPos(Math.max(0, (at < 0 ? items.length : at) - 1))}>← Back <kbd>K</kbd></button>
          <button type="button" data-next disabled={at < 0 || at >= items.length - 1} onClick={() => setPos(Math.min(items.length - 1, at + 1))}>Next → <kbd>J</kbd></button>
          <button type="button" data-undo disabled={busy || !items.some(i => i.decision)} onClick={() => void takeBack()}>Undo last answer <kbd>U</kbd></button>
          <span className="hint">Changed your mind? Go back to it and answer again: the latest answer wins. Nothing is saved until Done.</span>
        </p>
      )}
      <p className="hint keys">{item?.kind === 'group'
        ? 'Y or Enter yes (or the name in the box) · R name them · S mixed voices: split into lines · G unnamed voice (name later) · X unknown person · N not a person · Space play/pause · 1–5 one clip · M tracks · C context · V video · E even volume · → or J next · ← or K back · U undo'
        : 'Y or Enter yes (or the name in the box) · R rename · S several people · G unnamed voice · X unknown person · N not a person · Space play/pause · M tracks · C context · V video · E even volume · → or J next · ← or K back · U undo'}</p>
    </section>
  )
}

/** A voices session: the voices are the job; the overlapping lines after them are optional,
 *  and one left alone stays unnamed, which is never wrong, only less complete. */
function VoicesProgress({ items }: { items: ReviewItem[] }) {
  const groups = items.filter(it => it.kind === 'group')
  const named = groups.filter(it => it.decision).length
  const lines = items.filter(it => it.kind !== 'group')
  const answered = lines.filter(it => it.decision).length
  return (
    <p className="hint" data-voices-progress>
      {named < groups.length
        ? `Voices: ${named} of ${groups.length} named.`
        : `All ${groups.length} voices answered: press Done to save.`}
      {lines.length > 0 && ` ${lines.length - answered} overlapping line${lines.length - answered === 1 ? '' : 's'} after them are optional: skip them and they stay unnamed.`}
    </p>
  )
}


/** Recordings the voice pass grouped: review one's voices, or reset its names. */
function VoiceRecordings({ busy }: { busy: boolean }) {
  const [generation, setGeneration] = useState(0)
  const all = useLoad(getVoiceRecords, `voices\n${generation}`).data ?? []
  const [resetting, setResetting] = useState<VoiceRecord>()
  const [said, setSaid] = useState<string>()
  if (!all.length) return null
  const name = (r: VoiceRecord) => fileName(r.record.replace(/\.json$/, ''))
  const reset = async (r: VoiceRecord) => {
    try {
      const done = await resetRecording(r.record)
      setSaid(`${name(r)}: ${done.labels} names and ${done.voiceprints} voiceprints taken back.`)
    } catch (e) { setSaid(errorText(e)) }
    setResetting(undefined)
    setGeneration(g => g + 1)
  }
  return (
    <div className="voice-records" data-voice-records>
      <h2>Voices to name</h2>
      <p className="hint">One recording at a time: hear a few clips of each voice, then name it once.</p>
      {said && <p className="hint" role="status" data-reset-said>{said}</p>}
      <ul>
        {all.map(r => (
          <li key={r.record}>
            <button type="button" data-voices={r.record} disabled={busy || r.open_groups + r.open_lines === 0} onClick={() => void start(r.record)}>
              {name(r)}
            </button>
            <span className="hint"> · {r.open_groups ? `${r.open_groups} of ${r.groups} voices to name` : `all ${r.groups} voices named`}
              {r.open_lines > 0 && `, ${r.open_lines} overlapping line${r.open_lines === 1 ? '' : 's'} left (optional)`}
              {r.open_groups + r.open_lines === 0 && ' · done'} · {r.minutes} min</span>{' '}
            <button type="button" className="link" data-reset={r.record} disabled={busy} onClick={() => setResetting(r)}>Reset names</button>
          </li>
        ))}
      </ul>
      {resetting && (
        <Modal kind="reset" onClose={() => setResetting(undefined)}>
          <h2 id="modal-title">Reset the names in {name(resetting)}?</h2>
          <p>Every name this machine gave its lines goes, and so do the voiceprints taken from it. Its voices stay
            grouped, all to name again. One commit, so git can bring it back.</p>
          <div className="row">
            <button type="button" onClick={() => setResetting(undefined)}>Keep them</button>
            <button type="button" className="danger" data-modal-confirm onClick={() => void reset(resetting)}>Reset names</button>
          </div>
        </Modal>
      )}
    </div>
  )
}

/** One voice: its clips, chosen far apart so a second person hiding in it is heard. Space
 *  plays them in turn; a number plays one. Naming it names every line it holds. */
/** Who the voice library thinks it is, however weak, and against what: "Sounds like" when
 *  sure enough for a one-key yes, "Closest match" otherwise. */
function SoundsLike({ suggestion, looking }: { suggestion?: LiveSuggestion; looking: boolean }) {
  if (!suggestion) return looking ? <><dt>Sounds like</dt><dd className="hint" data-suggestion-looking>listening for a match…</dd></> : null
  const from = suggestion.source === 'session' ? 'a voice you named in this review' : 'the voice library'
  return (
    <>
      <dt>{suggestion.confident ? 'Sounds like' : 'Closest match'}</dt>
      <dd data-suggestion data-confident={suggestion.confident} className={suggestion.confident ? undefined : 'weak'}>{suggestion.name}
        <span className="hint"> · voice score {suggestion.score.toFixed(2)}, from {from}
          {!suggestion.confident && ' · weak: listen first, then Y takes it'}</span>{' '}
        <button type="button" className="link" data-not-here-person={suggestion.name}
                title="Leave them out of every suggestion for the rest of this recording"
                onClick={() => void setNotHere(suggestion.name)}>Not in this recording</button></dd>
    </>
  )
}

function GroupCard({ item, suggestion, looking, rename, playerRef, onDecided }: {
  item: ReviewItem
  suggestion?: LiveSuggestion
  looking: boolean
  rename: RefObject<HTMLInputElement | null>
  playerRef: RefObject<Player>
  onDecided: (action: Action, name: string | null) => void
}) {
  const clips = item.clips ?? []
  const title = useRef<HTMLHeadingElement>(null)
  const [at, setAt] = useState(0)
  const [run, setRun] = useState(true)          // play on into the next clip
  const clip = clips[at]
  useEffect(() => { title.current?.focus() }, [])
  const pick = (i: number) => { if (i < clips.length) { setRun(false); setAt(i) } }

  return (
    <article className="card group" data-item={item.id} data-kind="group" aria-labelledby={`card-${item.id}`}>
      <h2 className="card-title" id={`card-${item.id}`} tabIndex={-1} ref={title} data-card-title>
        {KIND.group}
      </h2>
      <p className="where hint">
        <a href={href('#/transcript', { record: item.record, at: item.index })}>{fileName(item.record.replace(/\.json$/, ''))}</a>
        {' '}· voice {item.group} · {Math.round((item.seconds ?? 0) / 60 * 10) / 10} min of speech · clip {at + 1} of {clips.length}
      </p>
      <div className="card-cols">
      <div className="card-text">
      <ol className="clips" data-clips>
        {clips.map((c, i) => (
          <li key={c.index} data-clip={i} aria-current={i === at ? 'true' : undefined}>
            <button type="button" onClick={() => pick(i)}>
              <kbd>{i + 1}</kbd> {clock(c.start)} · {Math.round(c.end - c.start)} s
            </button>
            <span className="said">{c.text}</span>
          </li>
        ))}
      </ol>
      </div>
      <div className="card-controls">
      <dl className="who">
        <SoundsLike suggestion={suggestion} looking={looking} />
        {item.on_screen && (
          <>
            <dt>On screen</dt>
            <dd data-on-screen>probably {item.on_screen.name}
              <span className="hint"> · the call highlighted them in {item.on_screen.agree} of {item.on_screen.frames} frames; a guess, so listen first</span></dd>
          </>
        )}
        {item.decision && (
          <>
            <dt>Your answer</dt>
            <dd data-decision={item.decision.action}>{decisionText(item.decision)}
              <span className="hint"> · answer again to change it</span></dd>
          </>
        )}
      </dl>
      {clip && (
        <ClipPlayer record={item.record} start={clip.start} end={clip.end} fallback="mix" playerRef={playerRef}
                    onEnded={() => { if (run && at < clips.length - 1) setAt(at + 1) }}
                    extra={{ clip: pick }} />
      )}
      <Labeller target={{ ...item, suggestion: suggestion?.confident ? suggestion : null }} keys renameRef={rename}
                onDecided={onDecided} several="Mixed voices: split into lines"
                prefill={suggestion?.confident ? undefined : item.on_screen?.name ?? suggestion?.name} />
      </div>
      </div>
    </article>
  )
}

function Card({ item, suggestion, looking, rename, playerRef, onDecided }: {
  item: ReviewItem
  suggestion?: LiveSuggestion
  looking: boolean
  rename: RefObject<HTMLInputElement | null>
  playerRef: RefObject<Player>
  onDecided: (action: Action, name: string | null) => void
}) {
  const context = useLoad(() => getTranscript(item.record), item.record).data
  const title = useRef<HTMLHeadingElement>(null)

  // A new card is where the keyboard is: focus its title, so the next key answers it.
  useEffect(() => { title.current?.focus() }, [])

  const prev = context?.lines[item.index - 1]
  const next = context?.lines[item.index + 1]
  return (
    <article className="card" data-item={item.id} data-kind={item.kind} aria-labelledby={`card-${item.index}`}>
      <h2 className="card-title" id={`card-${item.index}`} tabIndex={-1} ref={title} data-card-title>
        {KIND[item.kind]}
      </h2>
      <p className="where hint">
        <a href={href('#/transcript', { record: item.record, at: item.index })}>{fileName(item.record.replace(/\.json$/, ''))}</a>
        {' '}at {clock(item.start)}
      </p>
      <div className="card-cols">
      <div className="card-text">
      {prev && <p className="context">{prev.text.trim()}</p>}
      <blockquote className="said">{item.text}</blockquote>
      {next && <p className="context">{next.text.trim()}</p>}
      </div>
      <div className="card-controls">
      <dl className="who">
        {item.speaker && (
          <>
            <dt>Named</dt>
            <dd data-speaker>{speakerText(item.speaker)}</dd>
          </>
        )}
        <SoundsLike suggestion={suggestion} looking={looking} />
        {item.decision && (
          <>
            <dt>Your answer</dt>
            <dd data-decision={item.decision.action}>{decisionText(item.decision)}
              <span className="hint"> · answer again to change it</span></dd>
          </>
        )}
      </dl>
      <ClipPlayer record={item.record} start={item.start} end={item.end} fallback={item.track} playerRef={playerRef} />
      <Labeller target={{ ...item, suggestion: suggestion?.confident ? suggestion : null }} keys renameRef={rename}
                onDecided={onDecided} prefill={suggestion && !suggestion.confident ? suggestion.name : undefined} />
      </div>
      </div>
    </article>
  )
}
