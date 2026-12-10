import { useState } from 'react'
import { errorText } from './format.ts'

export type Said = { ok: boolean; text: string }

/** A write from a screen: whether one is out, and what the last one said, as the
 *  paragraph to show. `run`'s work returns the sentence to say; `after` runs once it
 *  settles either way (reload what it changed), `onOk` with the sentence only when it worked. */
export function useWrite(after?: () => void) {
  const [busy, setBusy] = useState(false)
  const [said, setSaid] = useState<Said>()
  const run = async (work: () => Promise<string>, onOk?: (text: string) => void) => {
    setBusy(true)
    try {
      const text = await work()
      setSaid({ ok: true, text })
      onOk?.(text)
    } catch (e) {
      setSaid({ ok: false, text: errorText(e) })
    }
    setBusy(false)
    after?.()
  }
  const note = said && <p className={said.ok ? 'hint' : 'problem'} role={said.ok ? 'status' : 'alert'} data-said>{said.text}</p>
  return { busy, said, setSaid, run, note }
}
