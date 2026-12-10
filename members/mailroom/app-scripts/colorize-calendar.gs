/**
 * Auto-color Google Calendar events by title.
 * Runs on a time-driven trigger; colors matching events on the primary calendar.
 *
 * Setup:
 *   1. paste into script.google.com
 *   2. Project Settings -> Script Properties, add CLIENT_DOMAIN and CLIENT_TITLE
 *      (documented below). They live there rather than in this file so that a
 *      real client's domain and real meeting names never reach version control.
 *   3. run setup() once and authorize
 *   4. run previewRules() to see what the rules would color, before they do
 */

const DAYS_AHEAD = 30;

// Colors: CalendarApp.EventColor.{PALE_BLUE=1, PALE_GREEN=2, MAUVE=3, PALE_RED=4,
// YELLOW=5, ORANGE=6, CYAN=7, GRAY=8, BLUE=9, GREEN=10, RED=11}
const CLIENT_COLOR = CalendarApp.EventColor.ORANGE;

/**
 * Script Properties — set in the Apps Script UI, never committed. Either may be
 * omitted, which simply turns that signal off.
 *
 *   CLIENT_DOMAIN  A bare email domain, no `@`, e.g. `example.com`. The primary
 *                  signal: anyone from it is on the invite.
 *   CLIENT_TITLE   A regex source for the title fallback, matched case
 *                  insensitively, e.g. `standup|sprint|\bproj-\d+\b`. Needed
 *                  because events with no guest list — notably the [Webex]
 *                  copies mirrored by hand, created with zero attendees so they
 *                  notify nobody — have no domain to match on.
 *
 * Mind word boundaries in CLIENT_TITLE: a bare `ai pod` also matches
 * "AI Podcast". previewRules() is how you find that out cheaply.
 */
function prop_(name) {
  return PropertiesService.getScriptProperties().getProperty(name);
}

function clientDomainRe_() {
  const d = prop_('CLIENT_DOMAIN');
  return d ? new RegExp('@' + d.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '$', 'i') : null;
}

function clientTitleRe_() {
  const t = prop_('CLIENT_TITLE');
  return t ? new RegExp(t, 'i') : null;
}

function colorizeCalendar() {
  const cal = CalendarApp.getDefaultCalendar();
  const from = new Date();
  const to = new Date(from.getTime() + DAYS_AHEAD * 864e5);
  const seenSeries = new Set();
  let changed = 0;

  for (const ev of cal.getEvents(from, to)) {
    const want = ruleFor_(ev);
    if (!want) continue;

    // Recurring: color the whole series, once. Coloring the instance would leave
    // every other occurrence unchanged.
    const target = ev.isRecurringEvent() ? ev.getEventSeries() : ev;
    if (ev.isRecurringEvent()) {
      const id = target.getId();
      if (seenSeries.has(id)) continue;
      seenSeries.add(id);
    }
    if (target.getColor() !== want) { target.setColor(want); changed++; }
  }
  console.log(`colored ${changed}`);
}

function ruleFor_(ev) {
  if (hasClientGuest_(ev) || matchesTitle_(ev.getTitle())) return CLIENT_COLOR;
  return null;
}

function hasClientGuest_(ev) {
  const re = clientDomainRe_();
  return re ? ev.getGuestList().some(g => re.test(g.getEmail())) : false;
}

function matchesTitle_(title) {
  const re = clientTitleRe_();
  return re ? re.test(title) : false;
}

/** Run once to install the hourly trigger. Safe to re-run; replaces the old one. */
function setup() {
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'colorizeCalendar')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('colorizeCalendar').timeBased().everyHours(1).create();
  colorizeCalendar();
}

/**
 * Dry run. Prints every upcoming event and whether the rules would color it,
 * changing nothing. Replaces a hardcoded list of expected titles: it checks the
 * pattern against the real calendar instead of against remembered examples, and
 * it keeps nobody's meeting names in this file.
 */
function previewRules() {
  const cal = CalendarApp.getDefaultCalendar();
  const from = new Date();
  const to = new Date(from.getTime() + DAYS_AHEAD * 864e5);
  console.log(`CLIENT_DOMAIN=${prop_('CLIENT_DOMAIN') || '(unset)'} CLIENT_TITLE=${prop_('CLIENT_TITLE') || '(unset)'}`);
  for (const ev of cal.getEvents(from, to)) {
    console.log(`${ruleFor_(ev) ? 'COLOR' : '  -  '}  ${ev.getTitle()}`);
  }
}
