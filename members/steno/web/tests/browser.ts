// THE BROWSER SUITE: headless Chrome against the REAL FastAPI app over a throwaway
// catalog (tests/ui_fixture.py), asserting on the DOM the user would see.
//
//   node tests/browser.ts        # needs web/dist: `npm run build` first
//
// puppeteer-core drives the Chrome already installed, as Timeline Studio's harness
// does: no browser download, one dependency. PUPPETEER_EXECUTABLE_PATH overrides.
import { execFileSync, spawn } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import puppeteer, { type Page } from 'puppeteer-core'
import type { Ledger, People, ProgressRow, Recordings, ReviewStatus, SearchResults, Stage, Status, Transcript } from '../src/api.ts'
import { duration, eta, fileName } from '../src/format.ts'

const STENO = join(dirname(fileURLToPath(import.meta.url)), '..', '..')
const SHOT = process.env.STENO_SCREENSHOT ?? '/tmp/steno-status.png'
const shot = (name: string) => SHOT.replace(/status(?=\.png$)/, name)

// git exports GIT_DIR and friends to hooks, and they beat `git -C`: under the
// pre-commit hook the fixture's commits would land in the real repo. STENO_DATA
// would point the catalog at the live data. Neither reaches the fixture.
const env = Object.fromEntries(Object.entries(process.env).filter(
  ([k]) => !k.startsWith('GIT_') && k !== 'STENO_DATA'))

const failures: string[] = []
function check(name: string, ok: boolean, detail = '') {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}${ok || !detail ? '' : `: ${detail}`}`)
  if (!ok) failures.push(name)
}

// Own process group, so uv AND the python it starts both stop, and on ANY exit: a throw
// before the try below once orphaned the fixture and hung ./check on its open stdout.
const fixture = spawn('uv', ['run', '--locked', 'python', 'tests/ui_fixture.py'],
                      { cwd: STENO, env, stdio: ['ignore', 'pipe', 'inherit'], detached: true })
const stopFixture = (signal: NodeJS.Signals) => {
  try { if (fixture.pid) process.kill(-fixture.pid, signal) } catch { /* already gone */ }
}
process.on('exit', () => stopFixture('SIGKILL'))
const exited = new Promise(resolve => fixture.on('exit', resolve))
const ready = await Promise.race([
  new Promise<{ url: string; repo: string }>(resolve =>
    createInterface({ input: fixture.stdout }).once('line', l => resolve(JSON.parse(l)))),
  exited.then(() => { throw new Error('ui_fixture.py exited before serving') }),
  new Promise<never>((_, reject) => setTimeout(() => reject(new Error('fixture timeout')), 60_000)),
])
const api = async <T>(path: string) => (await (await fetch(ready.url + path)).json()) as T

const CHROME = [
  process.env.PUPPETEER_EXECUTABLE_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome', '/usr/bin/chromium',
].find(p => p && existsSync(p))
if (!CHROME) throw new Error('no Chrome found; set PUPPETEER_EXECUTABLE_PATH')
const browser = await puppeteer.launch({ headless: true, executablePath: CHROME })

const text = (page: Page, selector: string) =>
  page.$eval(selector, el => el.textContent ?? '').catch(() => '')
const attr = (page: Page, selector: string, name: string) =>
  page.$eval(selector, (el, n) => el.getAttribute(n), name).catch(() => null)
/** A wait as the check's own verdict: true if it came, false if it timed out. */
const came = (wait: Promise<unknown>) => wait.then(() => true, () => false)
const gearIs = (page: Page, stage: string, gear: string) =>
  came(page.waitForSelector(`[data-stage="${stage}"] input[value="${gear}"]:checked`, { timeout: 5000 }))
/** What has focus, as a selector-ish string: `tag[data-*]` is enough to tell. */
const focused = (page: Page) => page.evaluate(() => {
  const el = document.activeElement
  return el ? `${el.tagName.toLowerCase()} ${[...el.attributes].map(a => a.name).filter(n => n.startsWith('data-')).join(' ')}` : ''
})
/** axe-core's WCAG 2 A/AA rules over the page as it stands: the violations, by rule and target. */
const AXE = createRequire(import.meta.url).resolve('axe-core')
async function axe(page: Page): Promise<string[]> {
  await page.addScriptTag({ path: AXE })
  return page.evaluate(async () => {
    const run = (window as unknown as { axe: { run: (c: Document, o: object) => Promise<{
      violations: { id: string; nodes: { target: string[] }[] }[] }> } }).axe.run
    const out = await run(document, { runOnly: ['wcag2a', 'wcag2aa'] })
    return out.violations.map(v => `${v.id}: ${v.nodes.map(n => n.target.join(' ')).join(', ')}`)
  })
}

try {
  const page = await browser.newPage()
  const errors: string[] = []
  page.on('pageerror', e => errors.push(String(e)))
  // Clip answers are kept apart: one test fails a clip on purpose and reads the reason.
  const clips: { status: number; type: string; url: string }[] = []
  page.on('dialog', d => { errors.push(`browser dialog: ${d.message()}`); void d.dismiss() })
  page.on('response', r => {
    if (r.url().includes('/api/clip')) clips.push({ status: r.status(), type: r.headers()['content-type'] ?? '', url: r.url() })
    else if (r.status() >= 400) errors.push(`HTTP ${r.status()} ${r.url()}`)
  })
  await page.setViewport({ width: 1280, height: 800 })
  await page.goto(ready.url, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-done]', { timeout: 10_000 })
  await page.waitForSelector('[data-machine]', { timeout: 10_000 })

  // --- the numbers on screen are the API's numbers ---------------------------------
  const s = await api<Status>('api/status')
  const rows = await api<ProgressRow[]>('api/progress')
  check('fixture really swept: 2 done, 2 queued', s.records === 2 && s.queued === 2,
        JSON.stringify({ records: s.records, queued: s.queued }))
  check('done count', (await text(page, '[data-done]')) === String(s.records))
  check('queued count', (await text(page, '[data-queued]')) === String(s.queued))
  const bar = `[aria-label="${s.machine} progress"]`
  check('progress bar carries done/total',
        (await attr(page, bar, 'aria-valuenow')) === String(s.records) &&
        (await attr(page, bar, 'aria-valuemax')) === String(s.records + s.queued))
  check('now processing names the file',
        s.processing !== null && (await text(page, '[data-processing]')).includes(fileName(s.processing.path)))
  // build_repo puts every stage in turbo, so the estimate shows on battery too.
  const etaWanted = s.pace ? duration(eta(s.queued, s.pace) ?? 0) : '(no pace)'
  check('an ETA from the measured pace', s.stages[0]?.gear === 'turbo' && (await text(page, '[data-eta]')) === etaWanted,
        `${await text(page, '[data-eta]')} vs ${etaWanted}`)
  const pc = rows.find(r => r.machine === 'pc-desktop')
  const pcText = await text(page, '[data-machine="pc-desktop"]')
  check('other machine as last published',
        pc !== undefined && pcText.includes('400') && pcText.includes('7,000') &&
        pcText.includes('as last published'), pcText)
  check('up next skips the file in hand',
        (await page.$$eval('.queue li', li => li.map(l => l.textContent))).join() ===
        s.next.filter(p => p !== s.processing?.path).map(fileName).join())
  await page.screenshot({ path: SHOT, fullPage: true })

  // --- one stage's gear round-trips to the file the sweep reads -----------------------
  const gearsFile = () => JSON.parse(readFileSync(join(ready.repo, '.steno.gears'), 'utf8')) as Record<string, string>
  const before = await api<Stage[]>('api/gears')
  check('every stage starts in turbo (build_repo)',
        before.every(st => st.gear === 'turbo') && await gearIs(page, 'transcribe', 'turbo'))
  check('one control per stage, and none for all of them',
        (await page.$$eval('.gears fieldset', f => f.map(e => e.getAttribute('data-stage')))).join() ===
        before.map(st => st.stage).join() && (await page.$$('[role="switch"]')).length === 0)
  await page.click('[data-stage="transcribe"] input[value="off"]')
  check('transcribe shows off', await gearIs(page, 'transcribe', 'off'))
  check('API and file say transcribe off, every other stage untouched',
        (await api<Stage[]>('api/gears')).map(st => st.gear).join() === 'off,turbo,turbo,turbo' &&
        gearsFile().transcribe === 'off' && gearsFile()['embed-transcript'] === 'turbo')
  check('the estimate says transcription is off',
        await came(page.waitForFunction(() => document.body.textContent?.includes('Transcription is off'))))
  await page.reload({ waitUntil: 'networkidle0' })
  check('off survives a reload', await gearIs(page, 'transcribe', 'off'))
  await page.click('[data-stage="transcribe"] input[value="turbo"]')
  check('transcribe back in turbo', await gearIs(page, 'transcribe', 'turbo') && gearsFile().transcribe === 'turbo')

  // --- the ruling follows the text ------------------------------------------------
  // Each block of text carries its own rules from its own top, and is a whole number
  // of lines tall, so wrapped text sits on the rules whatever sits above it.
  const offGrid = (sel: string) => page.$$eval(sel, els => els.flatMap(e => {
    const h = e.getBoundingClientRect().height
    const ruled = getComputedStyle(e).backgroundImage.includes('linear-gradient')
    return ruled && h % 28 === 0 ? [] : [`${e.tagName} ${h}px ${ruled ? '' : 'unruled '}"${e.textContent?.slice(0, 30)}"`]
  }))
  const RULED = '.pad :is(h2, h3, p, dt, dd, li)'
  check('every text block on Status is ruled and whole lines tall', (await offGrid(RULED)).length === 0,
        (await offGrid(RULED)).join('; '))
  await page.setViewport({ width: 760, height: 800 })          // narrow: text wraps
  check('still on the rules when text wraps', (await offGrid(RULED)).length === 0,
        (await offGrid(RULED)).join('; '))
  await page.setViewport({ width: 1280, height: 800 })

  // --- the shell ------------------------------------------------------------------
  await page.click('a[href="#/review"]')
  await page.waitForFunction(() => document.querySelector('h1')?.textContent === 'Review')
  check('nav reaches Review', (await attr(page, 'a[href="#/review"]', 'aria-current')) === 'page')
  await page.click('a[href="#/status"]')
  check('nav returns to Status', await came(page.waitForSelector('[data-done]')))

  // --- Recordings: every machine, filtered --------------------------------------------
  const all = await api<Recordings>('api/recordings')
  await page.click('a[href="#/recordings"]')
  await page.waitForSelector('tr[data-record]')
  const listed = () => page.$$eval('tr[data-record]', rows => rows.map(r => r.getAttribute('data-record')))
  check('the list is the API\'s, both machines', (await listed()).join() === all.records.map(r => r.record).join() &&
        all.machines.join() === `pc-desktop,${s.machine}`.split(',').sort().join(), JSON.stringify(await listed()))
  check('machine shown per row', (await text(page, `tr[data-record^="pc-desktop/"] td:nth-child(3)`)) === 'pc-desktop')
  await page.select('select', 'pc-desktop')
  check('machine filter narrows to the PC', await came(page.waitForFunction(() =>
    document.querySelectorAll('tr[data-record]').length === 2 &&
    [...document.querySelectorAll('tr[data-record]')].every(r => r.getAttribute('data-record')?.startsWith('pc-desktop/')))))
  await page.select('form[aria-label="Filters"] label:nth-child(4) select', 'absent')
  await page.waitForFunction(() => document.querySelectorAll('tr[data-record]').length === 1)
  check('status filter: media gone', (await text(page, 'tr[data-record] .notes')).includes('media gone'))
  check('filters live in the URL', page.url().includes('machine=pc-desktop') && page.url().includes('status=absent'))
  await page.goto(ready.url + '#/recordings', { waitUntil: 'networkidle0' })
  await page.waitForSelector('tr[data-record]')
  // Capture is badged, neutrally; no verdict, or no call track or video, is no badge.
  const badges = Object.fromEntries(await page.$$eval('tr[data-record]', rows => rows.map(r =>
    [r.getAttribute('data-record') ?? '', [...r.querySelectorAll('[data-capture]')].map(b => b.textContent).join()])))
  const badged = Object.entries(badges).filter(([, b]) => b).map(([r, b]) => `${r.split('/').pop()}:${b}`)
  // 09-01 is the sweep's own verdict on the fixture's media, which is black video.
  check('capture badges: the PC call with sources off, the screen off midway part-time, black video no screen',
        badged.sort().join(' ') === '2026-08-30 14-00-00.mkv.json:no call audio,no screen ' +
          '2026-09-01 09-00-00.mp4.json:no screen 2026-09-02 09-00-00.mp4.json:screen part-time',
        badged.join(' '))
  const badgeClasses = await page.$$eval('[data-capture]', els => [...new Set(els.map(e => e.className))])
  check('capture badges are neutral, not warnings', badgeClasses.join() === 'tag', badgeClasses.join())
  await page.screenshot({ path: shot('recordings'), fullPage: true })

  // --- list -> transcript -> click to play -----------------------------------------
  const spoken = all.records.find(r => r.speakers)
  check('fixture has a record with speakers', spoken !== undefined)
  await page.click(`tr[data-record="${spoken?.record}"] a`)
  await page.waitForSelector('[data-line]')
  check('transcript opens from the list', (await text(page, 'h1')) === spoken?.name)
  check('its header carries the capture badge, saying how much', (await text(page, '.transcript > .hint [data-capture]')) === 'screen part-time' &&
        ((await attr(page, '[data-capture]', 'title')) ?? '').includes('screen black (47%)'), await text(page, '.transcript > .hint'))
  const labels = await page.$$eval('[data-speaker]', els => els.map(e => `${e.getAttribute('data-speaker')}:${e.textContent}`))
  // Lines 3-6 are only grouped: a voice group is no name, so they read unknown, or a marked
  // guess where the group's voice was recognised or the call highlighted someone.
  check('speakers: the names people gave, a marked guess for a recognised voice, unknown for the rest',
        labels.join('|') === 'solid:Doe, Jane|solid:Roe, Rick|unknown:unknown|probable:probably Doe, Jane?|' +
          'probable:probably Poe, Pat?|probable:probably Doe, Jane?|unknown:unknown', labels.join('|'))
  check('a guess is set apart from a name', await page.$eval('.speaker.probable', e => getComputedStyle(e).fontStyle) === 'italic')
  check('a name is set apart from unknown', await page.$eval('.speaker.solid', e => getComputedStyle(e).fontWeight) === '600')
  check('transcript lines are on the rules', (await offGrid('.lines li')).length === 0, (await offGrid('.lines li')).join('; '))
  await page.click('[data-line="1"] [data-play]')
  const played = await page.waitForFunction(() => {
    const a = document.querySelector('audio')
    return a && a.duration > 0 && (a.currentTime > 0 || a.ended) ? a.duration : 0
  }, { timeout: 15_000 }).then(h => h.jsonValue() as Promise<number>, () => 0)
  check('the clip request answers 200 WAV', clips.some(c => c.status === 200 && c.type === 'audio/wav'), JSON.stringify(clips))
  check('the line\'s audio loads and plays', Number(played) > 0.5 && Number(played) < 0.7, String(played))
  check('no clip problem shown', (await page.$('[data-clip-problem]')) === null)
  // Two quick clicks on one line: the second play() aborts the first, which is no failure.
  clips.length = 0
  await page.click('[data-line="1"] [data-play]')
  await page.click('[data-line="1"] [data-play]')
  await came(page.waitForFunction(() => document.querySelector('audio')?.ended, { timeout: 5000 }))
  check('a double click plays, and says nothing failed', (await page.$('[data-clip-problem]')) === null,
        await text(page, '[data-clip-problem]'))
  // Clicking the line that is playing stops it (WCAG 1.4.2: audio the user can pause).
  await page.click('[data-line="3"] [data-open-line]')
  const line3Playing = await came(page.waitForSelector('[data-line="3"] [data-play][aria-pressed="true"]', { timeout: 10_000 }))
  await page.click('[data-line="3"] [data-open-line]')
  check('clicking the playing line pauses it', line3Playing &&
        await came(page.waitForSelector('[data-line="3"] [data-play][aria-pressed="false"]', { timeout: 5000 })) &&
        await page.$eval('audio', a => (a as HTMLAudioElement).paused && !(a as HTMLAudioElement).ended))
  check('play and label are two controls, never one with both states',
        (await page.$$('[aria-pressed][aria-expanded]')).length === 0 &&
        (await attr(page, '[data-line="3"] [data-open-line]', 'aria-expanded')) === 'true')
  await page.screenshot({ path: shot('transcript'), fullPage: true })

  // --- search -> hit -> transcript at that line ---------------------------------------
  const found = await api<SearchResults>('api/search?q=budget')
  await page.click('a[href="#/search"]')
  await page.waitForSelector('input[type="search"]')
  await page.type('input[type="search"]', 'budget')
  await page.keyboard.press('Enter')
  await page.waitForSelector('[data-result]')
  const results = await page.$$eval('[data-result]', els => els.map(e => e.getAttribute('data-result')))
  check('search hits are the API\'s, both machines', found.total === 3 &&
        results.join() === found.results.map(r => r.record).join(), results.join())
  const marked = await page.$$eval('mark', els => els.map(e => e.textContent?.toLowerCase()))
  check('matched words highlighted', marked.length >= 4 && marked.every(m => m?.startsWith('budget')), marked.join())
  await page.screenshot({ path: shot('search'), fullPage: true })
  await page.click(`[data-result="${spoken?.record}"] a[data-hit="1"]`)
  await page.waitForSelector('[data-line="1"].target')
  check('a hit opens its transcript at that line, focused', (await text(page, '.target .said')) === 'Budgets again?' &&
        await page.evaluate(() => document.activeElement?.closest('[data-line]')?.getAttribute('data-line')) === '1')

  // --- a clip that cannot be fetched says why ------------------------------------------
  const pcRecord = found.results.find(r => r.machine === 'pc-desktop' && r.media === 'present')
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(pcRecord?.record ?? '')}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector(`[data-line="0"]`)
  check('the PC\'s transcript opens here', (await text(page, 'h1')) === pcRecord?.name)
  await page.click('[data-line="0"] [data-play]')
  await page.waitForSelector('[data-clip-problem]', { timeout: 15_000 }).catch(() => null)
  const problem = await text(page, '[data-clip-problem]')
  check('the PC\'s clip fails with the API\'s reason', problem.includes('no media_hosts entry') &&
        clips.some(c => c.status === 503), problem)
  await page.screenshot({ path: shot('clip-error'), fullPage: true })
  // Now give the PC a media_hosts entry: the fixture's ssh answers as a host that is off.
  const config = join(ready.repo, 'config', `${s.machine}.json`)
  const config0 = readFileSync(config, 'utf8')
  writeFileSync(config, JSON.stringify({ ...JSON.parse(config0), media_hosts: { 'pc-desktop': 'pc.invalid' } }))
  await page.reload({ waitUntil: 'networkidle0' })
  await page.click('[data-line="0"] [data-play]')
  await page.waitForSelector('[data-clip-problem]', { timeout: 15_000 }).catch(() => null)
  const asleep = await text(page, '[data-clip-problem]')
  check('a peer that does not answer says so', asleep.includes('is not answering (asleep, or off the tailnet)'), asleep)
  writeFileSync(config, config0)
  // A record whose media is gone offers no playback at all, and says why.
  const gone = all.records.find(r => r.media === 'absent')
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(gone?.record ?? '')}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-line="0"]')
  check('media gone: no play control, the header says so', (await page.$$('[data-play]')).length === 0 &&
        (await text(page, '.transcript > .hint')).includes('media gone, transcript only: click a line to label it'),
        await text(page, '.transcript > .hint'))

  // --- review: one recording's voices, answered by keyboard, then discarded --------------
  const git = (...args: string[]) => execFileSync('git', ['-C', ready.repo, ...args], { env, encoding: 'utf8' }).trim()
  const rel = spoken?.record ?? ''
  const recordFile = join(ready.repo, 'records', rel)
  const head0 = git('rev-parse', 'HEAD')
  const bytes0 = readFileSync(recordFile)
  const progressIs = (n: number, of: number) => page.waitForFunction(
    (t: string) => document.querySelector('[data-progress] strong')?.textContent === t, { timeout: 5000 }, `${n} of ${of}`)
    .then(() => true, () => false)
  const kind = () => attr(page, '[data-item]', 'data-kind')
  const startVoices = async () => {
    await page.waitForSelector(`[data-voices="${rel}"]`, { timeout: 15_000 })
    await page.click(`[data-voices="${rel}"]`)
    await page.waitForSelector('[data-item]')
  }
  await page.click('a[href="#/review"]')
  clips.length = 0
  await startVoices()
  check('a voices review starts on the first voice, 1 of 3', await kind() === 'group' && await progressIs(1, 3), String(await kind()))
  check('the voice shows its clips and its suggestion',
        (await page.$$('[data-clips] li')).length === 2 && (await text(page, '[data-suggestion]')).startsWith('Doe, Jane'))
  const heard = await page.waitForFunction(() => {
    const a = document.querySelector('.card audio') as HTMLAudioElement | null
    return a && a.duration > 0 && (a.currentTime > 0 || a.ended) ? a.duration : 0
  }, { timeout: 15_000 }).then(h => h.jsonValue() as Promise<number>, () => 0)
  check('its first clip plays by itself, from every track mixed', Number(heard) > 1.9 && Number(heard) < 2.1 &&
        clips.some(c => c.status === 200 && c.url.includes('start=2') && c.url.includes('track=mix')),
        `${heard} ${JSON.stringify(clips)}`)
  check('no clip problem on review', (await page.$('[data-clip-problem]')) === null, await text(page, '[data-clip-problem]'))
  check('focus starts on the card', (await focused(page)).includes('data-card-title'), await focused(page))
  const pressed = (on: boolean) => came(page.waitForSelector(`[data-replay][aria-pressed="${on}"]`, { timeout: 5000 }))
  const cardAudio = () => page.$eval('.card audio', a => ({ paused: (a as HTMLAudioElement).paused }))

  // Pause and play: Esc pauses, Space toggles, and the button says which (aria-pressed).
  await page.keyboard.press('Escape')
  check('Esc pauses', await pressed(false) && (await cardAudio()).paused)
  await page.keyboard.press('Space')
  const spacePlays = await pressed(true)
  await page.keyboard.press('Escape')
  check('Space plays, Esc pauses again', spacePlays && await pressed(false))
  // A focused button keeps its own Space: pressed once, not once by it and once by the screen.
  await page.focus('[data-replay]')
  await page.keyboard.press('Space')
  check('Space on a focused button presses that button, once', await pressed(true))
  await page.keyboard.press('Space')
  check('and again pauses it', await pressed(false))
  await page.focus('[data-card-title]')
  // M: the call's track only, and the screen says so; M again, every track.
  clips.length = 0
  await page.keyboard.press('m')
  check('M plays the call\'s track alone, and says so',
        await came(page.waitForSelector('[data-track="remote"]', { timeout: 5000 })) &&
        (await page.$('[data-tracks] input[value="remote"]:checked')) !== null &&
        await came(page.waitForFunction(() => performance.getEntriesByType('resource')
          .some(e => e.name.includes('/api/clip') && e.name.includes('track=remote') && e.name.includes('start=2')), { timeout: 5000 })))
  await page.keyboard.press('m')
  check('M again: every track', await came(page.waitForSelector('[data-track="mix"]', { timeout: 5000 })))
  await page.keyboard.press('Escape')
  await page.screenshot({ path: shot('review-controls') })

  // A focused link's Enter follows the link: it never answers the card.
  await page.keyboard.press('Tab')
  const onLink = (await focused(page)).startsWith('a')
  await page.keyboard.press('Enter')
  check('Tab to the transcript link, Enter: it navigates and records nothing', onLink &&
        await came(page.waitForFunction(() => location.hash.startsWith('#/transcript'), { timeout: 5000 })) &&
        (await api<ReviewStatus>('api/review')).items.every(i => !i.decision), await focused(page))
  await page.waitForSelector('[data-line]')
  await page.goBack()
  await page.waitForSelector('[data-item][data-kind="group"]')

  await page.keyboard.press('Enter')
  check('Enter confirms the suggestion and moves on to the next voice', await progressIs(2, 3) && await kind() === 'group')
  check('focus moves to the new card, and a live region says where',
        (await focused(page)).includes('data-card-title') &&
        (await text(page, '[data-live]')).startsWith('Line 2 of 3'), `${await focused(page)} ${await text(page, '[data-live]')}`)
  check('the banner counts one unsaved decision', (await attr(page, '[data-session]', 'data-session')) === '1')
  check('a voice the call highlighted shows it as a guess, its name typed in but not taken',
        (await text(page, '[data-on-screen]')).startsWith('probably Poe, Pat') &&
        await page.$eval('[data-item] input[name="name"]', i => (i as HTMLInputElement).value) === 'Poe, Pat',
        await text(page, '[data-on-screen]'))
  check('axe: the Review screen has no WCAG A/AA violations', (await axe(page)).length === 0, (await axe(page)).join('; '))

  // The modal: a real <dialog>, Esc closes it and focus goes back to what opened it.
  await page.click('[data-open="discard"]')
  await page.waitForSelector('dialog[open][data-modal="discard"]')
  check('the modal holds focus', await page.evaluate(() => !!document.activeElement?.closest('dialog[open]')))
  check('axe: the modal has no WCAG A/AA violations', (await axe(page)).length === 0, (await axe(page)).join('; '))
  await page.screenshot({ path: shot('discard-modal') })
  await page.keyboard.press('Escape')
  check('Esc closes it, focus back on Discard', await came(page.waitForFunction(() => !document.querySelector('dialog')))
        && (await focused(page)).includes('data-open'), await focused(page))
  await page.click('[data-open="discard"]')
  await page.waitForSelector('[data-modal="discard"]')
  await page.click('[data-modal-confirm]')
  await page.waitForSelector(`[data-voices="${rel}"]`, { timeout: 15_000 })
  check('discard: no session, no commit, the record byte-identical',
        !(await api<ReviewStatus>('api/review')).open && git('rev-parse', 'HEAD') === head0 &&
        readFileSync(recordFile).equals(bytes0) && (await page.$('[data-session]')) === null)

  // --- review again: yes, name, several, undo, not a person ------------------------------
  await startVoices()
  await page.keyboard.press('j')
  const jNext = await progressIs(2, 3)
  await page.keyboard.press('k')
  check('J goes on, K goes back', jNext && await progressIs(1, 3))
  await page.keyboard.press('y')
  check('Y confirms', await progressIs(2, 3))
  await page.keyboard.press('r')
  check('R focuses the name box, the typed-in guess selected so typing replaces it',
        await page.evaluate(() => { const e = document.activeElement as HTMLInputElement
                                    return e?.name === 'name' && e.selectionStart === 0 && e.selectionEnd === e.value.length && e.value === 'Poe, Pat' }))
  await page.keyboard.type('Moe, Max')
  await page.keyboard.press('Enter')
  check('naming moves on to the overlapping line', await progressIs(3, 3) && await kind() === 'crosstalk')
  await page.screenshot({ path: shot('review') })
  const countIs = async (key: string, n: number) => {
    for (let i = 0; i < 50; i++) {
      if (((await api<ReviewStatus>('api/review')).counts[key] ?? 0) === n) return true
      await new Promise(r => setTimeout(r, 100))
    }
    return false
  }
  await page.keyboard.press('s')
  check('S: several people, and every item has an answer', await countIs('several', 1) &&
        await came(page.waitForSelector('[data-all-decided]', { timeout: 5000 })))
  await page.keyboard.press('u')
  check('U still takes it back once all are answered, and returns to that line', await countIs('several', 0) &&
        await progressIs(3, 3) && await kind() === 'crosstalk')
  await page.keyboard.press('n')
  await countIs('reject', 1)
  const decided = await api<ReviewStatus>('api/review')
  check('the session holds exactly those answers', JSON.stringify(decided.items.map(i => i.decision?.action ?? '-')) ===
        JSON.stringify(['confirm', 'rename', 'reject']), JSON.stringify(decided.counts))

  // --- the transcript shows them pending, voice by voice, and labels a line inline -------
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(rel)}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-line="3"] [data-pending]')
  const marks = () => page.$$eval('[data-pending]', els => els.map(e => `${e.closest('[data-line]')?.getAttribute('data-line')}:${e.getAttribute('data-pending')}`))
  check('review answers show as pending on every line of each voice', (await marks()).join() === '3:confirm,4:rename,5:confirm,6:reject', (await marks()).join())
  await page.click('[data-line="2"] [data-open-line]')
  await page.waitForSelector('[data-line="2"] [data-labeller]')
  await page.click('[data-line="2"] [data-act="several"]')
  await page.waitForSelector('[data-line="2"] [data-pending="several"]')
  check('a line labelled inline is pending too', (await text(page, '[data-line="2"] [data-pending]')).includes('several people') &&
        (await attr(page, '[data-session]', 'data-session')) === '4')
  await page.screenshot({ path: shot('transcript-pending'), fullPage: true })

  // --- Done: one commit, the records carry the human labels ----------------------------
  await page.click('[data-open="done"]')
  await page.waitForSelector('[data-modal="done"]')
  await page.screenshot({ path: shot('done-modal') })
  await page.click('[data-modal-confirm]')
  await page.waitForSelector('[data-modal="result"]', { timeout: 15_000 })
  const changed = git('show', '--name-only', '--format=%s', 'HEAD').split('\n')
  check('Done makes exactly one commit, of this machine\'s labels',
        git('rev-list', '--count', `${head0}..HEAD`) === '1' &&
        changed[0] === 'review: 2 confirmed, 1 renamed, 1 several, 1 rejected, 0 voiceprints (3 not enrolled)' &&
        // decisions go to this machine's overlay, never into a record (DESIGN.md#identity)
        changed.slice(1).filter(Boolean).join() === `labels/${rel.split('/')[0]}.json`, changed.join(' | '))
  const after = await api<Transcript>(`api/transcript?record=${encodeURIComponent(rel)}`)
  const human = after.lines.slice(2).map(l => `${l.speaker?.source}:${l.speaker?.name ?? l.speaker?.verdict}`)
  check('the records carry the human labels', human.join() === 'human:several,human:Doe, Jane,human:Moe, Max,human:Doe, Jane,human:reject', human.join())
  await page.click('[data-modal="result"] button')
  await page.waitForFunction(() => !document.querySelector('[data-pending]') && !document.querySelector('[data-session]'))
  check('the transcript reloads with them, nothing pending', (await text(page, '[data-line="4"] [data-speaker]')) === 'Moe, Max')
  check('a reject reads "not a person"', (await text(page, '[data-line="6"] [data-speaker]')) === 'not a person')

  // --- Catalog: set aside, retry, ignore, the review surface ---------------------------
  const ledger = await api<Ledger>('api/retry')
  const setAside = ledger.failed.map(f => f.path)
  await page.click('a[href="#/catalog"]')
  await page.waitForSelector('[data-failure]')
  const shown = await page.$$eval('[data-failure]', els => els.map(e => e.getAttribute('data-failure')))
  check('Catalog lists the set-aside file and hides its "._" twin',
        setAside.length === 1 && shown.join() === setAside.join() && !shown.join().includes('/._'), shown.join())
  await page.click('[data-retry]')
  // The button disables before the server has written the request: wait for the server
  // to report it, then read the file (reading at once raced under load).
  let asked = false
  for (let i = 0; i < 50 && !asked; i++) {
    asked = JSON.stringify((await api<Ledger>('api/retry')).retry) === JSON.stringify(setAside)
    if (!asked) await new Promise(r => setTimeout(r, 100))
  }
  check('Retry asks the next sweep for exactly that file',
        await came(page.waitForSelector('[data-retry][disabled]', { timeout: 5000 })) && asked,
        JSON.stringify((await api<Ledger>('api/retry')).retry))
  await page.type('[data-ignore-pattern]', '**/trimmed/**')
  await page.keyboard.press('Enter')
  const ignoredSaid = await came(page.waitForFunction(() => [...document.querySelectorAll('[data-said]')]
    .some(e => e.textContent === 'Ignoring **/trimmed/**.'), { timeout: 30_000 }))
  check('an ignore pattern is added, to the file and in a commit', ignoredSaid &&
        await came(page.waitForSelector('[data-pattern="**/trimmed/**"]', { timeout: 5000 })) &&
        readFileSync(join(ready.repo, '.stenoignore'), 'utf8').includes('**/trimmed/**') &&
        git('log', '-1', '--format=%s') === 'ignore: **/trimmed/**',
        `${(await page.$$eval('[data-said]', els => els.map(e => e.textContent))).join(' + ')} | ${git('log', '-1', '--format=%s')}`)
  check('the built-in "._*" is listed', (await text(page, '[data-ignores]')).includes('._*'))
  check('a move not yet consolidated is highlighted in Duplicates',
        (await page.$$('[data-duplicates] [data-pending-move]')).length === 1)
  check('media gone lists the PC\'s absent record', (await text(page, '[data-absent]')).includes('2025-01-15 08-00-00.mkv'))
  check('the event log shows catalog commits', (await text(page, '[data-log]')).includes('ignore: **/trimmed/**'))
  check('axe: Catalog has no WCAG A/AA violations', (await axe(page)).length === 0, (await axe(page)).join('; '))
  await page.screenshot({ path: shot('catalog'), fullPage: true })

  // --- a recording's actions: another machine's are disabled, saying why -------------------
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(pcRecord?.record ?? '')}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-actions]')
  const disabled = await page.$$eval('[data-actions] button', bs => bs.map(b => (b as HTMLButtonElement).disabled))
  check('another machine\'s record: every action disabled, and it says why',
        (await attr(page, '[data-actions]', 'data-mine')) === 'false' && disabled.length === 4 && disabled.every(Boolean) &&
        (await text(page, '[data-why-not]')).startsWith('pc-desktop\'s recording'), await text(page, '[data-why-not]'))
  check('...but it still downloads', (await page.$$('[data-actions] [data-format]')).length === 4)

  // Download: each link is the rendered transcript, named for the recording.
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(rel)}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-actions][data-mine="true"]')
  const srtHref = await attr(page, '[data-format="srt"]', 'href') ?? ''
  const srt = await page.evaluate(async (u: string) => (await fetch(u)).text(), srtHref)
  check('download: the srt link is the rendered transcript, named for the file',
        srt.startsWith('1\n00:00:00,000 --> ') && srt.includes('The budget is due Friday.') &&
        (await attr(page, '[data-format="srt"]', 'download')) === `${spoken?.name}.srt`, srt.slice(0, 80))

  // Delete: refused without the file's exact name; done with it, the record kept.
  const mediaFile = join(dirname(ready.repo), 'media', spoken?.name ?? '')
  const headBefore = git('rev-parse', 'HEAD')
  // Backing out: Escape, or "Keep it", closes the dialog and changes nothing.
  for (const [how, modal] of [['Escape', 'delete'], ['Keep it', 'delete'], ['Escape', 'drop'], ['Keep it', 'drop']]) {
    await page.click(`[data-act-${modal}]`)
    await page.waitForSelector(`dialog[open][data-modal="${modal}"]`)
    if (how === 'Escape') await page.keyboard.press('Escape')
    else await page.$$eval(`[data-modal="${modal}"] button`, bs => bs.find(b => b.textContent === 'Keep it')?.click())
    check(`${how} on the ${modal} dialog closes it and changes nothing`,
          await came(page.waitForFunction(() => !document.querySelector('dialog'), { timeout: 5000 })) &&
          existsSync(mediaFile) && existsSync(recordFile) && git('rev-parse', 'HEAD') === headBefore &&
          (await page.$('[data-said]')) === null)
  }
  // Grouping its voices (the fixture holds the job until released): the actions that would
  // race it are off, saying why, and back once it has finished.
  const racing = ['drop', 'delete', 'ignore'].map(a => `[data-act-${a}]`)
  const racingState = () => page.$$eval(racing.join(), bs => bs.map(b => [(b as HTMLButtonElement).disabled, b.getAttribute('title')]))
  const reason = 'voices are being grouped on this recording'
  await page.click('[data-act-voices]')
  const held = await came(page.waitForSelector('[data-busy]', { timeout: 10_000 }))
  check('while its voices are grouped, drop/delete/ignore are disabled, saying why',
        held && (await text(page, '[data-busy]')).includes(reason) &&
        (await racingState()).every(([off, title]) => off === true && title === reason),
        `${await text(page, '[data-busy]')} | ${JSON.stringify(await racingState())}`)
  writeFileSync(join(dirname(ready.repo), 'release-pass'), '')
  const finished = await came(page.waitForSelector('[data-job="done"]', { timeout: 10_000 }))
  check('...and enabled again once it has finished', finished && (await page.$('[data-busy]')) === null &&
        (await racingState()).every(([off]) => off === false), `${await text(page, '[data-job]')} | ${JSON.stringify(await racingState())}`)

  await page.click('[data-act-delete]')
  await page.waitForSelector('dialog[open][data-modal="delete"]')
  const confirmOff = () => page.$eval('[data-modal="delete"] [data-modal-confirm]', b => (b as HTMLButtonElement).disabled)
  check('the delete dialog starts refusing', await confirmOff())
  const deletes: string[] = []
  const spy = (r: { url: () => string; method: () => string }) => { if (r.url().includes('/api/delete')) deletes.push(r.method()) }
  page.on('request', spy)
  await page.type('[data-confirm-name]', 'nope.mp4')
  await page.keyboard.press('Enter')
  await new Promise(r => setTimeout(r, 300))
  check('a wrong name keeps it refused, and Enter sends nothing', await confirmOff() && existsSync(mediaFile) &&
        (await page.$('dialog[open][data-modal="delete"]')) !== null && deletes.length === 0 &&
        (await page.$('dialog [role="alert"]')) === null, `requests: ${deletes.join()}; ${await text(page, 'dialog [role="alert"]')}`)
  page.off('request', spy)
  const forged = await fetch(ready.url + 'api/delete', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Steno': '1' },
                                                         body: JSON.stringify({ record: rel, confirm: 'nope.mp4' }) })
  check('the API refuses a wrong name too', forged.status === 400 && existsSync(mediaFile), String(forged.status))
  check('axe: the delete dialog has no WCAG A/AA violations', (await axe(page)).length === 0, (await axe(page)).join('; '))
  await page.screenshot({ path: shot('delete-dialog') })
  await page.$eval('[data-confirm-name]', i => { (i as HTMLInputElement).select() })
  await page.type('[data-confirm-name]', spoken?.name ?? '')
  check('the exact name enables it', !(await confirmOff()))
  await page.click('[data-modal="delete"] [data-modal-confirm]')
  check('delete removes the media file and keeps the transcript',
        await came(page.waitForFunction(() => document.querySelector('[data-said]')?.textContent?.startsWith('Deleted'), { timeout: 5000 })) &&
        !existsSync(mediaFile) && existsSync(recordFile), await text(page, '[data-said]'))

  // Drop: the other swept recording's transcript goes; the next sweep redoes it.
  const other = all.records.find(r => r.machine === s.machine && r.record !== rel)
  const otherFile = join(ready.repo, 'records', other?.record ?? '')
  await page.goto(`${ready.url}#/transcript?record=${encodeURIComponent(other?.record ?? '')}`, { waitUntil: 'networkidle0' })
  await page.waitForSelector('[data-act-drop]:not([disabled])')
  await page.click('[data-act-drop]')
  await page.waitForSelector('dialog[open][data-modal="drop"]')
  await page.click('[data-modal="drop"] [data-modal-confirm]')
  check('drop removes the record, in a drop: commit, and says the sweep redoes it',
        await came(page.waitForSelector('[data-dropped]', { timeout: 5000 })) && !existsSync(otherFile) &&
        git('log', '-1', '--format=%s').startsWith('drop: ') &&
        (await text(page, '[data-dropped]')).includes('The next sweep on this machine transcribes it again'),
        `${git('log', '-1', '--format=%s')} | ${await text(page, '[data-dropped]')}`)

  // --- People: the library per machine, and a rename --------------------------------------
  const vp = (start: number) => ({ vec: [1, 0], condition: 'webex', from: { recording: 'call.mkv', start, end: start + 2 } })
  for (const [machine, starts] of [[s.machine, [0, 10]], ['pc-desktop', [20]]] as const) {
    mkdirSync(join(ready.repo, 'profiles', 'roe-rick'), { recursive: true })
    writeFileSync(join(ready.repo, 'profiles', 'roe-rick', `${machine}.json`),
                  JSON.stringify({ name: 'Roe, Rick', aliases: [], voiceprints: starts.map(vp) }))
  }
  await page.click('a[href="#/people"]')
  await page.waitForSelector('[data-person="Roe, Rick"]')
  const row = await text(page, '[data-person="Roe, Rick"]')
  check('People: one row, the union and each machine\'s count', (await text(page, '[data-person="Roe, Rick"] td.num')) === '3' &&
        row.includes(`${s.machine} (here) 2`) && row.includes('pc-desktop 1'), row)
  await page.waitForSelector('[data-score="Roe, Rick"]')
  check('scorecard: one recording is not graded yet', (await text(page, '[data-score="Roe, Rick"]')).includes('one recording only'),
        await text(page, '[data-score="Roe, Rick"]'))
  await page.click('[data-rename="Roe, Rick"]')
  await page.$eval('[data-new-name]', i => { (i as HTMLInputElement).select() })
  await page.type('[data-new-name]', 'Roe, Richard')
  await page.click('[data-new-person]')
  await page.screenshot({ path: shot('people'), fullPage: true })
  await page.click('[data-rename-form] button[type="submit"]')
  await page.waitForSelector('[data-person="Roe, Richard"]', { timeout: 15_000 }).catch(() => null)
  const people = await api<People>('api/people')
  check('rename: the new name, the old kept as an alias, one commit',
        people.people.some(p => p.name === 'Roe, Richard' && p.aliases.includes('Roe, Rick')) &&
        (await text(page, '[data-person="Roe, Richard"]')).includes('also Roe, Rick') &&
        git('log', '-1', '--format=%s') === 'people: Roe, Rick -> Roe, Richard', JSON.stringify(people))
  check('axe: People has no WCAG A/AA violations', (await axe(page)).length === 0, (await axe(page)).join('; '))

  check('no page errors', errors.length === 0, errors.join('; '))
} catch (e) {
  check('suite ran to the end', false, String(e))
} finally {
  await browser.close()
  stopFixture('SIGINT')           // uvicorn stops cleanly and the temp repo is deleted
  await exited
}

console.log(failures.length ? `browser: ${failures.length} FAILED` : `browser: all ok (screenshots ${shot('*')})`)
process.exit(failures.length ? 1 : 0)
