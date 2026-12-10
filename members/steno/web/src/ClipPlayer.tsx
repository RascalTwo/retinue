// One clip of a recording, with everything a reviewer needs to trust what they hear: a
// visible scrubber and clock, which tracks are playing (and a choice of them), a little
// context either side, and the video when there is one. Context and video stick across
// cards; the track never does, so one card's "call audio" cannot silently mute the next
// card's speaker (the local voice is never on the call track).
import { useEffect, useRef, useState, type RefObject } from 'react'
import { clipFailure, clipUrl, videoUrl } from './api.ts'

export type Track = 'mix' | 'remote' | 'mic'
/** What the screen's keys drive. `clip` belongs to a voice card (play its clip n). */
export type Player = {
  toggle: () => void; pause: () => void; mix: () => void; video?: () => void; context?: () => void; even?: () => void
  clip?: (i: number) => void
}

const TRACKS: [Track, string][] = [['mix', 'All tracks'], ['remote', 'Call audio'], ['mic', 'Mic / room']]
const PAD = 2         // seconds of context either side, when asked for

type Prefs = { video: boolean; context: boolean; even: boolean }
const KEY = 'steno.player'
function load(): Prefs {
  // even: on unless turned off, for a room recording swinging from near voices to far ones
  try { return { video: false, context: false, even: true, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') } } catch { return { video: false, context: false, even: true } }
}

export function ClipPlayer({ record, start, end, fallback, playerRef, onEnded, extra }: {
  record: string
  start: number
  end: number
  fallback: Track                       // the track to play until the reviewer picks one
  playerRef: RefObject<Player>
  onEnded?: () => void
  extra?: Partial<Player>               // keys the card adds (a voice card's clip numbers)
}) {
  const [prefs, setPrefs] = useState<Prefs>(load)
  const save = (p: Partial<Prefs>) => setPrefs(old => {
    const next = { ...old, ...p }
    localStorage.setItem(KEY, JSON.stringify(next))
    return next
  })
  const [picked, setPicked] = useState<Track>()
  const track = picked ?? fallback
  const from = prefs.context ? Math.max(0, start - PAD) : start
  const to = prefs.context ? end + PAD : end
  const url = prefs.video ? videoUrl(record, from, to, prefs.even) : clipUrl(record, from, to, track, prefs.even)
  const media = useRef<HTMLMediaElement | null>(null)
  const [problem, setProblem] = useState<string>()
  const [playing, setPlaying] = useState(false)

  useEffect(() => {
    const el = media.current
    if (!el) return
    const play = () => {
      setProblem(undefined)
      el.currentTime = 0
      el.play().catch(async (e: unknown) => {
        if (e instanceof DOMException && e.name === 'AbortError') return   // a newer play() took over
        const why = e instanceof DOMException && e.name === 'NotAllowedError' ? 'Press Space to play.'
          : await clipFailure(url, e)
        if (el.getAttribute('src') === url) setProblem(prefs.video && /no video/i.test(why) ? 'This recording has no video.' : why)
      })
    }
    playerRef.current = {
      toggle: () => { if (el.paused) void el.play().catch(() => play()); else el.pause() },
      pause: () => el.pause(),
      mix: () => setPicked(track === 'mix' ? fallback === 'mix' ? 'remote' : fallback : 'mix'),
      video: () => save({ video: !prefs.video }),
      context: () => save({ context: !prefs.context }),
      even: () => save({ even: !prefs.even }),
      ...extra,
    }
    play()
    return () => el.pause()
    // `extra` is rebuilt every render; its closures read the card's current state anyway
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, playerRef])

  const common = {
    src: url, controls: true, preload: 'auto' as const,
    onPlay: () => setPlaying(true), onPause: () => setPlaying(false),
    onEnded: () => { setPlaying(false); onEnded?.() },
  }
  return (
    <div className="player" data-player>
      {prefs.video
        ? <video ref={el => { media.current = el }} {...common} className="clip-video" data-video />
        : <audio ref={el => { media.current = el }} {...common} data-audio />}
      <div className="player-options">
        <button type="button" data-replay aria-pressed={playing} onClick={() => playerRef.current.toggle()}>
          {playing ? 'Pause' : 'Play'} <kbd>Space</kbd>
        </button>
        <fieldset className="tracks" disabled={prefs.video} data-tracks>
          <legend className="sr-only">Tracks to hear</legend>
          {TRACKS.map(([t, label]) => (
            <label key={t}>
              <input type="radio" name="track" value={t} checked={track === t} onChange={() => setPicked(t)} />
              {label}
            </label>
          ))}
        </fieldset>
        <label><input type="checkbox" checked={prefs.context} onChange={() => save({ context: !prefs.context })} />
          {PAD} s either side <kbd>C</kbd></label>
        <label><input type="checkbox" checked={prefs.video} onChange={() => save({ video: !prefs.video })} />
          Video <kbd>V</kbd></label>
        <label title="Level out loud and quiet stretches, near voices and far ones"><input type="checkbox" checked={prefs.even} onChange={() => save({ even: !prefs.even })} data-even />
          Even out volume <kbd>E</kbd></label>
      </div>
      <p className="hint" data-track={prefs.video ? 'video' : track}>
        {playing ? 'playing' : 'paused'}: {prefs.video ? 'video, with all tracks' : TRACKS.find(([t]) => t === track)?.[1]}
        {track === 'remote' && !prefs.video && ' (your own voice is never on the call track)'}
      </p>
      {problem && <p className="problem clip-problem" role="alert" data-clip-problem>{problem}</p>}
    </div>
  )
}
