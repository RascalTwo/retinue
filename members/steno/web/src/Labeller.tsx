// The four answers about a voice or a line, shared by the Review screen (keyboard first)
// and the Transcript screen (any line, inline).
import { useId, type Ref } from 'react'
import { getNames, getPlaceholder, type Action, type Speaker, type Suggestion } from './api.ts'
import { act, useReview } from './reviewStore.ts'
import { useLoad } from './usePoll.ts'

export type Target = { id: string; record: string; speaker: Speaker | null; suggestion?: Suggestion | null }

/** The name a plain "yes" confirms: the label, or else the suggestion (as the API does). */
export const guessOf = (t: Target) => t.speaker?.name ?? t.suggestion?.name ?? null

export function Labeller({ target, keys = false, renameRef, onDecided, several = 'Several people', prefill }: {
  target: Target
  keys?: boolean
  renameRef?: Ref<HTMLInputElement>
  onDecided?: (action: Action, name: string | null) => void
  several?: string                  // a voice group's "several" splits it into its lines
  prefill?: string                  // a weak guess, typed in the name box but not taken
}) {
  const { busy } = useReview()
  const names = useLoad(() => getNames(target.record), target.record).data ?? []
  const list = useId()
  const guess = guessOf(target)
  const decide = async (action: Action, name?: string, isNew = false) => {
    // a yes names the guess outright: a live suggestion is not stored on the item
    const said = name ?? (action === 'confirm' ? guess ?? undefined : undefined)
    if (await act(target.id, action, said, { new: isNew })) onDecided?.(action, said ?? null)
  }
  const key = (k: string) => keys ? <kbd>{k}</kbd> : null
  return (
    <div className="labeller" data-labeller={target.id}>
      <button type="button" data-act="confirm" disabled={!guess || busy}
              title={guess ? undefined : 'Nobody is named or suggested: rename instead'}
              onClick={() => void decide('confirm')}>
        {guess ? `Yes, ${guess}` : 'Yes'} {key('Y')}
      </button>
      <form className="rename" onSubmit={e => {
        e.preventDefault()
        const name = String(new FormData(e.currentTarget).get('name') ?? '').trim()
        // A name not in the list is a new person. The API still maps a mere case or
        // punctuation variant onto the known spelling.
        if (name) void decide('rename', name, !names.includes(name))
      }}>
        <input key={prefill ?? ''} defaultValue={prefill} ref={renameRef} name="name" list={list} placeholder="Someone else…" aria-label="Rename to"
               autoComplete="off" onKeyDown={e => { if (e.key === 'Escape') e.currentTarget.blur() }} />
        <datalist id={list}>{names.map(n => <option key={n} value={n} />)}</datalist>
        <button type="submit" data-act="rename" disabled={busy}>Rename {key('R')}</button>
      </form>
      <button type="button" data-act="several" disabled={busy} onClick={() => void decide('several')}>
        {several} {key('S')}
      </button>
      <button type="button" data-act="placeholder" disabled={busy}
              title="One person you can't name yet: steno names them 'Unnamed voice Agnes' (Boris, Clara…), a real person in the library, renamed later on People"
              onClick={() => void getPlaceholder().then(n => decide('rename', n, true))}>
        Unnamed voice {key('G')}
      </button>
      <button type="button" data-act="unknown" disabled={busy} onClick={() => void decide('unknown')}
              title="A person, but nobody you can name: marked done, never asked again, never enrolled">
        Unknown person {key('X')}
      </button>
      <button type="button" data-act="reject" disabled={busy} onClick={() => void decide('reject')}
              title="Not speech: music, noise, a video playing">
        Not a person {key('N')}
      </button>
    </div>
  )
}
