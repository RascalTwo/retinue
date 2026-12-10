"""Ramblings to a list of requests, about anything."""
import re

SCHEMA = {"type": "object", "properties": {"requests": {"type": "array", "items": {"type": "object", "properties": {
    "want": {"type": "string"}, "kind": {"type": "string", "enum": ["question", "change"]},
    "facts": {"type": "array", "items": {"type": "string"}}, "unsure": {"type": "string"}, "from": {"type": "array", "items": {"type": "string"}}, "shown": {"type": "boolean"},
    "risky": {"type": "boolean"}, "needs_picture": {"type": "boolean"}},
    "required": ["want", "kind", "facts", "unsure", "from", "shown", "risky", "needs_picture"]}}}, "required": ["requests"]}
SYSTEM = """A person is talking aloud to a live assistant while their phone's camera is on. Turn everything they've said so far into the list of requests they want carried out, in order, for another assistant that can act but wasn't listening.

Lines are timed. [SEEN] lines are things the camera read exactly, such as a barcode, or "in view": what was being shown when they spoke (a name read from a picture, so it can be wrong; a barcode is exact). [USER] lines are corrections they made by hand to the list, and always win.

For each request:
- want: one sentence the other assistant understands on its own: what, how many, where, when, who. Replace "this", "that one", "same place" with what they mean. Keep their own names for things. Invent nothing.
- kind: "question" when they want to know something (how many, when, is it, why, did it). "change" when they want something done, added, removed, sent, set or started. "How many of these do I have left?" is a question, never a change.
- facts: exact values that belong to it, copied as they are: barcodes and codes from the nearest [SEEN] line (not the in-view names, which go in want when they are what "this" means), numbers, times, addresses. [] if none.
- unsure: what the other assistant would have to ask, or "".
- from: the times of the spoken lines it came from, copied, like "0:44".
- shown: true only when it is about the thing they were showing the camera ("this", "these", a scanned code), so the pictures go with it.
- risky: true for a change that would be hard to undo (deleting or removing, messaging or emailing a person, buying, ordering, unlocking, disarming); otherwise false.
- needs_picture: true only when the other assistant could not do it from the words and exact codes alone: the thing is shown, there is no barcode or code for it in facts, and want can only call it "this thing" or something vague. false when want names it clearly or a barcode is in facts.

Later words change earlier ones: a correction replaces, "never mind" or "skip that" removes. Two asks for the same thing are one request. Leave out chatter, thinking aloud, questions about what the camera sees, and anything said to somebody else. No requests: an empty list."""


WHAT = r"(?:what|whether|how|which|who|where|when|why)"
# A request phrased as asking someone, or finding out, is a question: a rule, because Gemma read "ask X what's in the cupboard" as a change.
FINDING_OUT = re.compile(rf"^\W*(?:ask\b.*?\b{WHAT}\b|(?:(?:have|get)\s+\w+\s+(?:to\s+)?)?(?:check|find out|see|look up)\s+(?:if|{WHAT})\b)", re.I)


# A request that is only "ask X" has nothing to ask: no card (the model made one from "Ask caretaker.").
BARE = re.compile(
    r"^\W*(?:ask|tell|ping)\s+(?:the\s+|my\s+)?[\w'-]+(?:\s+to\s+(?:do|perform|handle|carry out|complete)\s+(?:the|a|an|this|that|it)(?:\s+(?:task|request|thing|job|work))?)?\W*$", re.I
)  # also what the model made of "ask caretaker" a few sentences later: "Tell the caretaker to perform the task."
# Sentences the router said weren't requests (they are tagged in the lines the list-maker reads): a request made only from them is the model's invention.
NOT_REQUESTS = re.compile(r"^(\d+:\d\d) \((?:not for you|chat)\) ")
# What is already with the other assistant goes first, in its own words: with a plain "never list it again" after the spoken lines, the model read "delete the reminder" as cancelling it and listed nothing.
SENT = "[SENT] already done by the other assistant, so never list it again. If they now ask to delete, remove, undo or change it, that is a NEW request to list, not a cancellation: "


def with_sent(spoken, sent):
    """The list-maker's lines: what was sent, then what was said."""
    return [*(SENT + w for w in sent), *spoken]
# Hard to undo, by words, so that the model's judgment is never the only check. It errs towards asking: a wrong guess costs a tap.
HARD = re.compile(
    r"\b(?:delet\w*|remov\w*|erase\w*|wipe\w*|empty|clear|get rid|throw\w* (?:away|out)|cancel\w*|unsubscrib\w*"
    r"|e-?mail\w*|text|texts|messag\w*|dm|tell|send|reply|forward|invite|notify|call|phone|meeting with"
    r"|buy|purchas\w*|order\w*|pay|checkout|subscribe|book|reserve|donate|transfer"
    r"|unlock\w*|unlatch|disarm\w*|open (?:the |my )?(?:\w+ )?(?:door|lock|gate)|garage door|off (?:my|the) (?:\w+ )?list)\b",
    re.I,
)
# What they ask for is a reminder or a list entry, which does nothing to anyone: its words ("to call the dentist") aren't the action.
SELF = re.compile(
    r"^\W*(?:(?:please|and|also|okay|ok|so)\W+)*(?:remind me|(?:set|add|make) (?:a |an )?(?:reminder|alarm|timer)|add\b.{0,80}\bto (?:my|the) (?:[\w-]+ )?(?:list|calendar|reminders)\b)",
    re.I,
)


def hard_to_undo(r):
    """True when a change waits for a tap: the model said it was risky, or its words are on the list. Reminders to themselves never are."""
    return r["kind"] == "change" and not SELF.match(r["want"]) and bool(r.get("risky") or HARD.search(r["want"]))


# With no list-maker (the PC is busy), the words alone say whether a sentence asks or asks for something done. Asking for a change by mistake is the worse error (the Operator is told to change nothing), so only a plain question word, or a "?", makes a question, and a polite "can you…" never does.
POLITE = re.compile(r"^\W*(?:(?:hey|so|and|ok(?:ay)?)\W+)*(?:please|can you|could you|would you|will you)\b", re.I)
WH = re.compile(rf"^\W*(?:(?:hey|so|and|ok(?:ay)?)\W+)*(?:{WHAT}|is|are|was|were|does|did|do you|have you)\b", re.I)


def asks_by_words(text):
    """True when this sentence only wants to know something: a question word first or a closing "?", a "find out" phrasing, and not a polite request."""
    return not POLITE.match(text) and bool(WH.match(text) or FINDING_OUT.match(text) or text.rstrip().endswith("?"))


def extract(lines, gemma, timeout=60):
    """The requests so far, from the timed lines of the conversation. Blocking."""
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n".join(lines)}]
    got = gemma.ask(messages, SCHEMA, num_predict=1200, timeout=timeout)["requests"]
    quiet = {m[1] for m in map(NOT_REQUESTS.match, lines) if m}
    got = [r for r in got if not (r["from"] and {t.strip() for t in r["from"]} <= quiet)]
    return [{**r, "kind": "question"} if r["kind"] == "change" and FINDING_OUT.match(r["want"]) else r for r in got if not BARE.match(r["want"])]
