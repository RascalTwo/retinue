// data.ts — the roster as the tour draws it: where each member runs, who it talks to, what to read.

export type Kind = "voice" | "mail" | "record" | "calendar" | "home" | "desk" | "device";

export const kinds: Record<Kind, { label: string; color: string; note: string }> = {
  voice: { label: "Voice", color: "#f6bd60", note: "talk to Claude from the watch or phone" },
  mail: {
    label: "Mail and alerts",
    color: "#ff6b8b",
    note: "things that arrive and must be sorted",
  },
  record: {
    label: "Recordings and memory",
    color: "#b28dff",
    note: "what I said and wrote, kept searchable",
  },
  calendar: {
    label: "Calendar",
    color: "#70a1ff",
    note: "meetings reaching the places that need them",
  },
  home: { label: "Home and lab", color: "#84dcc6", note: "the house, the NAS, the pantry" },
  desk: { label: "At my desk", color: "#c9d1e0", note: "small daily conveniences" },
  device: { label: "Not a member", color: "#7d8aa3", note: "devices and services the members use" },
};

export interface Zone {
  id: string;
  title: string;
  note: string;
  /** First and last grid row the zone covers. */
  rows: [number, number];
  tint: string;
}

export const zones: Zone[] = [
  {
    id: "phone",
    title: "Phone and watch",
    note: "in my pocket and on my wrist",
    rows: [0, 0],
    tint: "#70a1ff",
  },
  {
    id: "nas",
    title: "The NAS",
    note: "always on, the public door and the home lab",
    rows: [1, 1],
    tint: "#84dcc6",
  },
  {
    id: "pc",
    title: "The home PC",
    note: "never sleeps, has the GPU",
    rows: [2, 2],
    tint: "#f6bd60",
  },
  {
    id: "both",
    title: "Mac and PC both",
    note: "the same code runs on each, and they peer with each other",
    rows: [3, 3],
    tint: "#b28dff",
  },
  {
    id: "mac",
    title: "The Mac",
    note: "sleeps and travels, holds most of my sessions",
    rows: [4, 5],
    tint: "#ff6b8b",
  },
];

export interface Card {
  id: string;
  name: string;
  /** Short label under the name, on the map. */
  tag: string;
  kind: Kind;
  col: number;
  row: number;
  /** Not one of the sixteen members: a device or service they use. */
  ghost?: boolean;
  /** Runs on both machines. */
  both?: boolean;
  /** Folder under members/, when it is a member (mailroom's two halves share one). */
  folder?: string;
  where: string;
  what: string;
  why: string;
  clever: string;
}

export const cards: Card[] = [
  // ---- phone and watch ----
  {
    id: "watch",
    name: "Pebble watch",
    tag: "the watch app",
    kind: "device",
    col: 0,
    row: 0,
    ghost: true,
    folder: "switchboard",
    where: "On my wrist",
    what: "A small app that records what I say, shows the text to check, and sends it. The answer comes back as a notification.",
    why: "A wrist is the lowest-friction way to tell an agent something while my hands are busy.",
    clever:
      "The app stays open after sending and shows the answer itself; while it waits, the notification is held back so it never buzzes twice.",
  },
  {
    id: "phone",
    name: "Phone",
    tag: "pages, push",
    kind: "device",
    col: 1,
    row: 0,
    ghost: true,
    where: "In my pocket",
    what: "Runs concierge's page and pantry's app, carries the watch's traffic, and shows the notifications.",
    why: "The watch has no network of its own, so the phone is the bridge to everything.",
    clever:
      "Concierge's page uses the very same client code as the watch app, so both talk to switchboard identically.",
  },
  {
    id: "calview",
    name: "Phone calendar",
    tag: "the watch reads it",
    kind: "device",
    col: 2,
    row: 0,
    ghost: true,
    where: "Phone and watch",
    what: "A calendar named Work on my personal account, which the phone's personal profile and the watch's timeline can read.",
    why: "Work sharing to outside addresses stops at free/busy, and the watch can't see work-profile calendars, so the only way in is a copy.",
    clever:
      "Each copy remembers its source event's id, so nothing downstream ever has to guess which meeting it is.",
  },
  {
    id: "notify",
    name: "Discord and push",
    tag: "where I am told",
    kind: "device",
    col: 6,
    row: 0,
    ghost: true,
    where: "Phone",
    what: "Where the briefings and departure times land.",
    why: "One channel I already look at beats a new app.",
    clever:
      "herald is the only thing that may post here, and it posts what it finds in a queue verbatim.",
  },

  // ---- the NAS ----
  {
    id: "concierge",
    name: "concierge",
    tag: "the voice door",
    kind: "voice",
    col: 1,
    row: 1,
    folder: "concierge",
    where: "The NAS, always on",
    what: "The public door that my watch and phone use to reach switchboard, and the phone page for talking to Claude the way the watch does: talk or type, attach photos and video, pick a session, read the answer.",
    why: "The Mac sleeps and travels, so voice died with its lid. Something always up has to face the internet; the PC does the work behind it.",
    clever:
      "It stores nothing. Conversations come from Claude Code's own transcripts, what I said from switchboard's log, and files stay on the PC. The shared secret is checked at the door before any app code runs, and again by switchboard.",
  },
  {
    id: "pantry",
    name: "pantry",
    tag: "Grocy by picture",
    kind: "home",
    col: 2,
    row: 1,
    folder: "pantry",
    where: "The NAS, tailnet only",
    what: "A phone app over my Grocy inventory: big pictures, search on the home screen, a view per place, and scan, add, use some, move, undo.",
    why: "Grocy stays the database; pantry is a nicer way in than Grocy's Android app, and it holds a Grocy key with full rights, so it only ever makes fixed, known calls.",
    clever:
      "Grocy has no 'percent full', so '½ left' becomes a use of the difference and then an open of what remains, in that order, because that is the only order Grocy's Undo can reverse. A barcode Grocy doesn't know is filled in through a chain of product databases.",
  },
  {
    id: "homelab",
    name: "The home lab",
    tag: "Grocy, Home Assistant",
    kind: "device",
    col: 5,
    row: 1,
    ghost: true,
    where: "The NAS",
    what: "The storage server, its apps, Home Assistant, Uptime Kuma and Grocy.",
    why: "It is what the members look after, not a member itself.",
    clever:
      "Only the caretaker is allowed to talk to Home Assistant, and pantry only talks to Grocy.",
  },

  // ---- the PC ----
  {
    id: "switchboard",
    name: "switchboard",
    tag: "watch to Claude",
    kind: "voice",
    col: 1,
    row: 2,
    folder: "switchboard",
    where: "The home PC (reaches the Mac over ssh)",
    what: "Carries what I dictate on the watch or phone to Claude Code sessions on either computer, and their answers back as notifications. A second process, live, hears and sees what I show my phone's camera and answers aloud.",
    why: "The PC never sleeps and has the GPU, and most sessions live on the Mac, so the work is on the PC and the Mac is reached over ssh by running this same file there. The Mac runs no service of its own.",
    clever:
      "Every message takes the first lane that fits: a reply goes to the session that sent it; a name I said finds that session; a classifier at least 90% sure picks one; anything else goes to a standing Operator session that answers, passes it on or asks me. When a game wants the graphics card, live gives it back and shrinks to voice.",
  },
  {
    id: "pcsess",
    name: "PC sessions",
    tag: "Claude Code",
    kind: "device",
    col: 0,
    row: 2,
    ghost: true,
    where: "Herdr tabs on the PC",
    what: "Long-lived Claude Code sessions: new chats, the Operator, the caretaker.",
    why: "Sessions in a terminal multiplexer outlive any one conversation and can be reached by name.",
    clever:
      "The Operator closes itself after 55 idle minutes, so the next one starts on the current skills, servers and instructions.",
  },
  {
    id: "caretaker",
    name: "caretaker",
    tag: "home lab helper",
    kind: "home",
    col: 5,
    row: 2,
    folder: "caretaker",
    where: "The home PC",
    what: "A long-lived Claude Code session that looks after the NAS, Home Assistant, the cloud front server, the homelab repo and the PC itself. It does what it's told, and asks before anything hard to undo that it thought of itself.",
    why: "It needs the homelab's secrets and a machine that never sleeps, and the PC already holds both. Reached from any session by a skill, or by voice through the Operator.",
    clever:
      "It opens on demand, closes after 55 idle minutes so the next one starts on the current setup, and the message travels on stdin so nothing in it is ever parsed by a shell. It is the only agent allowed to touch Home Assistant.",
  },

  // ---- both machines ----
  {
    id: "steno",
    name: "steno",
    tag: "recordings to text",
    kind: "record",
    col: 3,
    row: 3,
    both: true,
    folder: "steno",
    where: "Mac and PC",
    what: "A transcription catalog for my screen recordings: a verbatim record and nothing else, with speakers labelled and a local web UI.",
    why: "Meetings vanish unless somebody writes them down, and nobody should have to. It keeps only what was said; summaries are a deliberate later stage.",
    clever:
      "A recording's identity is its sha256. Move a file between machines and the other machine copies the existing transcript instead of re-running the GPU; one recording, one record, on the machine that has the file. Its catalog is a separate private repo, because the code and 1.8 GB of transcripts must not share a history.",
  },
  {
    id: "recall",
    name: "recall",
    tag: "search by meaning",
    kind: "record",
    col: 4,
    row: 3,
    both: true,
    folder: "recall",
    where: "Mac and PC",
    what: "Searches my past chats and recordings by meaning (embeddings) and by exact words (BM25) at once, with date and machine filters.",
    why: "'We talked about this' is only useful if I can find the session without remembering its words.",
    clever:
      "Each machine owns its own part of the index and peers copy the other's part read-only over ssh, so there is no shared database to corrupt, and each peer can export just the changes since a sequence number.",
  },
  {
    id: "mediapause",
    name: "mediapause",
    tag: "pause while dictating",
    kind: "desk",
    col: 5,
    row: 3,
    both: true,
    folder: "mediapause",
    where: "Mac and PC",
    what: "Pauses media on both computers while any app is using the microphone, and resumes when it's free.",
    why: "Dictation over music is useless, and I'm rarely at only one machine.",
    clever:
      "It used to watch the dictation hotkey and flip on each press, which drifted whenever anything changed state without the key. It now polls the OS's own record of which apps use the mic every 200 ms, so every poll starts from the truth and nothing can drift. The two peers tell each other over Tailscale.",
  },
  {
    id: "bms",
    name: "basic-memory-sync",
    tag: "notes, offline",
    kind: "record",
    col: 0,
    row: 3,
    both: true,
    folder: "basic-memory-sync",
    where: "Mac and PC",
    what: "Keeps both copies of my Basic Memory notes editable offline and merged.",
    why: "Notes are written on either machine, sometimes while the other is off.",
    clever:
      "A Git branch per device, and only the PC coordinator merges into main. On a same-note conflict a local model proposes a merge that is accepted only if it contains the exact text of both versions; otherwise both versions go verbatim under a Needs review heading. Conflict markers never enter either library.",
  },

  // ---- the Mac, row 1 ----
  {
    id: "lookout",
    name: "lookout",
    tag: "alert triage",
    kind: "mail",
    col: 0,
    row: 4,
    folder: "lookout",
    where: "The Mac",
    what: "Reads a Slack workspace's alert channels and types each new alert into one long-lived Claude Code tab that investigates and ends with what went wrong, the likely cause, the evidence and next steps. It never fixes anything.",
    why: "Reading alerts shouldn't need a Slack app or an admin's blessing, and an alert deserves a first look before I'm at my desk.",
    clever:
      "No Slack app and no token on disk: a script runs inside my already signed-in Slack browser tab and reads with the page's own token. 'Read-only' is enforced by its prompt alone, so it is stated plainly rather than pretended.",
  },
  {
    id: "msess",
    name: "Mac sessions",
    tag: "Claude Code",
    kind: "device",
    col: 1,
    row: 4,
    ghost: true,
    where: "Herdr tabs on the Mac",
    what: "Where most of my work happens: project sessions, and lookout's alert tab.",
    why: "The Mac is where the code is checked out.",
    clever:
      "A sleeping Mac's sessions show greyed out and a message for them is refused at once, never queued.",
  },
  {
    id: "bgrotate",
    name: "bg-rotate",
    tag: "call backgrounds",
    kind: "desk",
    col: 3,
    row: 4,
    folder: "bg-rotate",
    where: "The Mac",
    what: "Every workday, changes my Zoom, Webex and Google Meet background to a random image from a folder, showing each once per cycle.",
    why: "Variety, for free, with no app to remember.",
    clever:
      "Each app keeps your chosen background as a file, so it copies the day's pick over that file and the selection never changes. For Meet that file is a blob inside Chrome's database, padded to its recorded size.",
  },
  {
    id: "porter",
    name: "porter",
    tag: "moves recordings",
    kind: "record",
    col: 4,
    row: 4,
    folder: "porter",
    where: "The Mac",
    what: "At 18:00 on workdays, moves finished screen recordings from the Mac to the home PC's share, then deletes them here.",
    why: "Recordings are large and the Mac's disk is not the place to keep them.",
    clever:
      "A file moves only after steno has transcribed it and it isn't open anywhere; it is copied to a hidden partial file, compared by sha256, renamed, and only then deleted. A failed check deletes the copy and keeps the original.",
  },
  {
    id: "outrider",
    name: "outrider",
    tag: "when to leave",
    kind: "mail",
    col: 5,
    row: 4,
    folder: "outrider",
    where: "The Mac",
    what: "At 05:00 on workdays, reads where my work calendar says I'm working, finds when the low sun will be in my eyes on that drive, and sends two departure times each way.",
    why: "Driving into a low sun is dangerous and entirely predictable.",
    clever:
      "Pure arithmetic, no model: NOAA's solar formulas against the real road's geometry. Glare is the sun at most 25 degrees up and within 30 degrees of the heading. If the calendar can't be read it says so, because silence would read as 'no glare today'.",
  },
  {
    id: "herald",
    name: "herald",
    tag: "announces",
    kind: "mail",
    col: 6,
    row: 4,
    folder: "mailroom",
    where: "The Mac (half of mailroom)",
    what: "Picks up each pile from the queue on its own schedule and says it in plain English on Discord: now within a minute, day and week as digests.",
    why: "Announcing and reading mail are different powers, so they live in different programs.",
    clever:
      "It owns Discord and has no Gmail access at all, by design. An alert or a meeting's action items arrive already in words and are rendered without a model; mail is turned into plain English by one.",
  },

  // ---- the Mac, row 2 ----
  {
    id: "usher",
    name: "usher",
    tag: "runs the syncs",
    kind: "calendar",
    col: 1,
    row: 5,
    folder: "usher",
    where: "The Mac",
    what: "Every 15 minutes from 06:00 to 18:00, runs my calendar syncs in order: Webex to my work calendar (only after I press Sync now), then the two members beside it.",
    why: "A meeting that lands in Webex should reach my work calendar, phone, watch and planner without me thinking about it.",
    clever:
      "Webex has no event ids, so a meeting is its link plus start time, and only events marked MIRRORED-FROM-WEBEX are ever changed. A partial or empty read writes nothing, because it would delete live mirrors. Reading Webex takes the keyboard for three minutes, so a dialog asks first.",
  },
  {
    id: "workcal",
    name: "work-calendar-to-personal-calendar",
    tag: "to my phone",
    kind: "calendar",
    col: 2,
    row: 5,
    folder: "work-calendar-to-personal-calendar",
    where: "The Mac (run by usher)",
    what: "Copies my work meetings, with their real details, into the Work calendar on my personal Google account, so my phone and watch can show them.",
    why: "Work sharing to outside addresses stops at free/busy.",
    clever:
      "Guests are never copied: Google adds an event to its guests' calendars even with sendUpdates none, so colleagues would see my copy. It only ever writes events it created, and a source that reads as empty changes nothing.",
  },
  {
    id: "gcal",
    name: "google-calendar-to-timeline-studio",
    tag: "into my planner",
    kind: "calendar",
    col: 3,
    row: 5,
    folder: "google-calendar-to-timeline-studio",
    where: "The Mac (run by usher)",
    what: "Puts my Google Calendar meetings into my Timeline Studio plan as planned tasks, so the scheduler works around them.",
    why: "A planner that doesn't know about meetings plans into them.",
    clever:
      "One-way and deterministic. A calendar note reading kelpie: <project> turns that slot into agent work, signed off by the marker itself, which goes straight to Kelpie's build queue.",
  },
  {
    id: "planner",
    name: "Timeline Studio",
    tag: "my task plan",
    kind: "device",
    col: 4,
    row: 5,
    ghost: true,
    where: "My planner",
    what: "The task plan that decides what I do next.",
    why: "It is where the work ends up, not a member.",
    clever:
      "Each sync rewrites its own line of the plan's notice, with a time or a warning, so an old time means the sync isn't running.",
  },
  {
    id: "gmail",
    name: "Gmail",
    tag: "the inbox",
    kind: "device",
    col: 5,
    row: 5,
    ghost: true,
    where: "Google",
    what: "The mailboxes steward watches.",
    why: "It is the source, not a member.",
    clever:
      "steward holds the only credentials, and a read-only token still runs everything except marking mail read.",
  },
  {
    id: "steward",
    name: "steward",
    tag: "decides",
    kind: "mail",
    col: 6,
    row: 5,
    folder: "mailroom",
    where: "The Mac (half of mailroom)",
    what: "Polls the inbox, hands each new message to a model, and gets back one of now, day, week or never. Every decision is recorded, including never.",
    why: "The sorting is a judgement call, so it is written down, reviewable, and expected to be wrong at first: wrong becomes fixable rather than annoying.",
    clever:
      "It owns the only Gmail credentials and the queue entry carries the whole original message byte for byte, because anything it doesn't carry across is gone for good (an early version flattened HTML to text and silently lost every link). The queue carries no judgement, so which model decided stays steward's own fact.",
  },
];

/** Kind of connection, for the line's style. */
export type Link = "data" | "call" | "ssh";

export interface Edge {
  id: string;
  from: string;
  to: string;
  link: Link;
  label?: string;
  /** Crosses much of the map: drawn quieter until a step lights it, with its label at the source. */
  far?: boolean;
  /** Label for the stub arriving at the far end. */
  dest?: string;
  /** Draw as an arc below the row instead of a straight line. */
  arc?: boolean;
}

export const edges: Edge[] = [
  { id: "watch-phone", from: "watch", to: "phone", link: "data" },
  { id: "phone-concierge", from: "phone", to: "concierge", link: "data", label: "public door" },
  { id: "phone-pantry", from: "phone", to: "pantry", link: "data", label: "tailnet" },
  {
    id: "concierge-switchboard",
    from: "concierge",
    to: "switchboard",
    link: "data",
    label: "tailnet",
  },
  { id: "switchboard-pcsess", from: "switchboard", to: "pcsess", link: "call" },
  { id: "switchboard-msess", from: "switchboard", to: "msess", link: "ssh", label: "ssh" },
  {
    id: "switchboard-caretaker",
    from: "switchboard",
    to: "caretaker",
    link: "call",
    label: "via the Operator",
  },
  { id: "caretaker-homelab", from: "caretaker", to: "homelab", link: "call" },
  { id: "pantry-homelab", from: "pantry", to: "homelab", link: "data", label: "Grocy API" },
  { id: "lookout-msess", from: "lookout", to: "msess", link: "call" },
  { id: "steno-recall", from: "steno", to: "recall", link: "data" },
  { id: "steno-porter", from: "steno", to: "porter", link: "call", label: "done with it" },
  { id: "gmail-steward", from: "gmail", to: "steward", link: "data" },
  { id: "steward-herald", from: "steward", to: "herald", link: "data", label: "queue/" },
  { id: "outrider-herald", from: "outrider", to: "herald", link: "data", label: "queue/" },
  {
    id: "herald-notify",
    from: "herald",
    to: "notify",
    link: "data",
    far: true,
    label: "to Discord",
  },
  { id: "usher-workcal", from: "usher", to: "workcal", link: "call" },
  { id: "usher-gcal", from: "usher", to: "gcal", link: "call", arc: true },
  { id: "workcal-gcal", from: "workcal", to: "gcal", link: "data" },
  {
    id: "workcal-calview",
    from: "workcal",
    to: "calview",
    link: "data",
    far: true,
    label: "to my phone",
  },
  { id: "gcal-planner", from: "gcal", to: "planner", link: "data" },
];

export const rules: { title: string; text: string; color: string }[] = [
  {
    title: "What counts as a member",
    color: "#f6bd60",
    text: "Something I built that works on my behalf, and that serves me, not my agents. An LLM inside a member is an implementation detail, the way a regex is: delete every agent from the machine and mediapause still pauses the music, steno still catalogs, mailroom still triages.",
  },
  {
    title: "One repo, not a monorepo",
    color: "#84dcc6",
    text: "A member merges in with git subtree add, history and all, and its own repo is deleted. Not submodules: they buy pinned reproducibility, which personal daemons don't need, and cost the feeling of one repo.",
  },
  {
    title: "Generated state is not a drawer",
    color: "#b28dff",
    text: "steno's catalog made 8,113 of its 8,909 commits and 1.8 GB of transcripts. Merging it whole would bury the hand-written commits and break a five-minute sync. The code came in with the records purged from history; the catalog stayed its own private repo.",
  },
  {
    title: "Powers are split on purpose",
    color: "#ff6b8b",
    text: "steward can read mail and cannot post; herald can post and cannot read mail. The caretaker alone talks to Home Assistant. Each member holds the least that does its job, and shares only through a file or a narrow call.",
  },
  {
    title: "shared/ is the one exception",
    color: "#70a1ff",
    text: "Code more than one member runs, imported by path. Today that is the long-lived Claude tab code used by switchboard, caretaker and lookout.",
  },
  {
    title: "Moving is free, rebuilding is not",
    color: "#c9d1e0",
    text: "macOS ties an Accessibility grant to a binary's code hash, not its path. A member can move without a re-grant, so members resolve their own paths from their binary; only a recompile costs one.",
  },
];
