/**
 * The two calls a review-by-talking session is made of.
 *
 *     node deployment/phoenix/review.ts list
 *     node deployment/phoenix/review.ts annotate <spanId> <label> <explanation…>
 *
 * `list` hands back every span still waiting on a verdict, oldest first, with enough context to
 * judge it. `annotate` writes one verdict back. Between the two sits a person talking and an agent
 * listening — which is the whole of `docs/NEXT.md` **G**: the deciding is the only part that needs a
 * human, and clicking through Phoenix to record a decision already made is the part that does not.
 *
 * Phoenix stays the store, so [ADR 0002](../../docs/adr/0002-phoenix-over-a-bespoke-review-ui.md)
 * still holds — this is not the bespoke review UI it argued against. Nothing here renders anything;
 * it moves judgements in and out of Phoenix's own API, and the Phoenix UI shows them identically
 * afterwards. That is the point, and it is the done-test.
 *
 * Deliberately not a service and not on a schedule. It is run by hand, during a session, by an
 * agent with a person on the other end.
 */
export {};

const PHOENIX = process.env.PHOENIX_URL ?? "http://localhost:6784";

/**
 * Which question each project is being asked.
 *
 * Annotation configs attach to a project and nothing finer, which is why there are two projects at
 * all — a single one would offer `wording` on every classification and `correct bucket` on every
 * composition, a control that is wrong half the time. See ADR 0002.
 */
const ASKS: Record<string, string> = {
  steward: "correct bucket",
  herald: "wording",
};

interface Half {
  spanId: string;
  project: string;
  asks: string;
  at: string;
  from: string | null;
  subject: string | null;
  /** The message itself, as the model was given it. */
  body: string | null;
  modelSaid: string | null;
}

/**
 * The mail out of the prompt it was wrapped in.
 *
 * The prompt is `From:`, `Subject:`, `Received:`, a blank line, then the message — so everything
 * after the first blank line is the part the headers do not already say.
 */
function bodyOf(prompt: string | null): string | null {
  if (prompt === null) return null;
  const split = prompt.indexOf("\n\n");
  const body = (split === -1 ? prompt : prompt.slice(split + 2)).trim();
  return body === "" ? null : body;
}

/**
 * A span attribute as text, or nothing.
 *
 * Narrowed once here rather than coerced at each use: every one of these arrives as `unknown` from
 * Phoenix, and `String()` on an object that is not a string yields "[object Object]" — which would
 * print as a subject, read as a subject, and be nothing of the kind.
 */
function textOf(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

interface SpanNode {
  spanId: string;
  name: string;
  startTime: string;
  statusCode: string;
  attributes: unknown;
  spanAnnotations: { name: string }[];
}

function attributesOf(raw: unknown): Record<string, unknown> {
  const parsed: unknown = typeof raw === "string" ? JSON.parse(raw) : raw;
  const flat: Record<string, unknown> = {};
  const walk = (value: unknown, prefix: string): void => {
    if (typeof value !== "object" || value === null) return;
    for (const [key, inner] of Object.entries(value)) {
      if (typeof inner === "object" && inner !== null && !Array.isArray(inner)) {
        walk(inner, `${prefix}${key}.`);
      } else {
        flat[`${prefix}${key}`] = inner;
      }
    }
  };
  walk(parsed, "");
  return flat;
}

async function graphql<T>(query: string): Promise<T> {
  const response = await fetch(`${PHOENIX}/graphql`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ query }),
  });
  const body = (await response.json()) as { data?: T; errors?: unknown };
  if (body.errors !== undefined || body.data === undefined) {
    throw new Error(`Phoenix rejected the query: ${JSON.stringify(body.errors)}`);
  }
  return body.data;
}

/**
 * Every span still waiting on a verdict, **grouped by the message it is about**, oldest first.
 *
 * Grouping rather than listing is the whole difference between this and reading Phoenix. A message
 * produces up to two judgements — was that the right bucket, and was that the right wording — and
 * they are separate spans in separate projects, so a flat list splits them apart and asks about the
 * wording of something whose bucket you decided four items ago. Found by running a real session:
 * the first thing the owner asked was where the other half had gone.
 *
 * `session.id` is what puts them back together. Both services set it to the Gmail message id
 * precisely so that a session spans two projects a trace never could — see ADR 0002. A digest
 * covers many messages and so belongs to no single session; those arrive ungrouped, which is
 * correct, because there is no single message to pair them with.
 */
async function list(): Promise<void> {
  const data = await graphql<{
    projects: { edges: { node: { name: string; spans: { edges: { node: SpanNode }[] } } }[] };
  }>(
    `{ projects(first: 20) { edges { node { name
         spans(first: 1000) { edges { node {
           spanId name startTime statusCode attributes spanAnnotations { name }
         } } } } } } }`,
  );

  const groups = new Map<string, { about: string | null; at: string; halves: Half[] }>();

  for (const { node: project } of data.projects.edges) {
    const asks = ASKS[project.name];
    if (asks === undefined) continue;

    for (const { node: span } of project.spans.edges) {
      // Judged already if it carries *this project's* annotation. Any other annotation on the span
      // is a different question, and answering one does not answer the other.
      if (span.spanAnnotations.some((annotation) => annotation.name === asks)) continue;

      // A call that failed produced no verdict, so there is no verdict to judge — asking whether a
      // model chose the right bucket when it never answered is not a question. Found in the first
      // real session: testing task H left four failed classifications of one message behind, and
      // they sat in the queue looking exactly like work.
      if (span.statusCode === "ERROR") continue;

      const attributes = attributesOf(span.attributes);
      const half: Half = {
        spanId: span.spanId,
        project: project.name,
        asks,
        at: span.startTime,
        from: textOf(attributes["mail.from"]),
        subject: textOf(attributes["mail.subject"]) ?? textOf(attributes["mail.subjects"]),
        // What the model decided, which is the thing being judged. The prompt it saw is deliberately
        // not included: it is long, identical every time, and never what the verdict turns on.
        // The message, which is what the verdict is actually about. Left out of the first version
        // as "long and identical every time" — that was the *system* prompt. This is the mail, and
        // without it the reviewer is judging a subject line: "the review tool didn't show me the
        // body" is a real sentence from the first session, recorded in a real annotation.
        body: bodyOf(textOf(attributes["input.value"])),
        modelSaid: textOf(attributes["output.value"]),
      };

      // No session means a digest, which belongs to no one message — keyed by its own span so it
      // stands alone rather than being lumped in with something it merely arrived near.
      //
      // Checked for being a string rather than coerced: an attribute that arrived as anything else
      // would stringify to "[object Object]", and every such span would then group together as one
      // imaginary message.
      const session = attributes["session.id"];
      const key = typeof session === "string" ? session : `unsessioned:${span.spanId}`;
      const group = groups.get(key);
      if (group === undefined) {
        groups.set(key, { about: half.subject, at: half.at, halves: [half] });
      } else {
        group.halves.push(half);
        if (half.at < group.at) group.at = half.at;
        group.about ??= half.subject;
      }
    }
  }

  const waiting = [...groups.entries()]
    .map(([key, group]) => ({
      message: key,
      subject: group.about,
      at: group.at,
      // Classification before wording: the bucket is the decision the wording then serves, and
      // judging them the other way round means judging a sentence before knowing whether it should
      // have been written at all.
      halves: group.halves.sort((a, b) => a.project.localeCompare(b.project)).reverse(),
    }))
    .sort((a, b) => a.at.localeCompare(b.at));

  if (process.argv.includes("--json")) {
    console.log(JSON.stringify(waiting, null, 2));
    return;
  }
  render(waiting);
}

/** What each project's answer may be, shown so nobody has to remember. */
const CHOICES: Record<string, string> = {
  "correct bucket": "now / day / week / never",
  wording: "good / poor",
};

/**
 * Prints the queue as something a person can read.
 *
 * **Plain text, no colour.** This output is read twice: once by whoever runs it in a terminal, and
 * once by an agent that will paste it into a conversation. ANSI escapes survive neither. The first
 * version printed raw JSON, which meant the agent hand-formatted it differently on every run and
 * the person reviewing never saw the same thing twice — one rendering for both audiences is the
 * whole point.
 */
function render(waiting: { subject: string | null; at: string; halves: Half[] }[]): void {
  const spans = waiting.reduce((total, group) => total + group.halves.length, 0);
  if (spans === 0) {
    console.log("Nothing waiting. Every span has been judged.");
    return;
  }

  console.log(`${String(spans)} waiting, across ${String(waiting.length)} messages. Oldest first.`);

  waiting.forEach((group, index) => {
    const when = group.at.slice(0, 16).replace("T", " ");
    const from = group.halves.find((half) => half.from !== null)?.from;
    console.log(`\n${"-".repeat(78)}`);
    console.log(`${String(index + 1)}. ${group.subject ?? "(no subject)"}`);
    console.log(`   ${from === undefined || from === null ? "" : `from ${from}   `}${when}`);

    const body = group.halves.find((half) => half.body !== null)?.body;
    if (body !== undefined && body !== null) {
      console.log("");
      console.log(wrap(excerpt(body), "     | "));
    }

    // Every span is listed, including two runs of the same message that said the same thing. They
    // are real spans and each needs its own annotation; that they exist because mail was replayed
    // during testing is a consequence of testing, not a fault to paper over. Collapsing them here
    // would hide how the data came to look the way it does.
    for (const half of group.halves) {
      console.log("");
      if (half.asks === "correct bucket") {
        const said = verdictOf(half.modelSaid);
        console.log(`   BUCKET?   the model said ${said.bucket.toUpperCase()}`);
        console.log(wrap(said.reason, "             "));
      } else {
        console.log("   WORDING?  herald wrote:");
        console.log(wrap(half.modelSaid ?? "", "             "));
      }
      console.log(`      -> ${CHOICES[half.asks] ?? "?"}     ${half.spanId}`);
    }
  });

  console.log(`\n${"-".repeat(78)}`);
  console.log("To record one:");
  console.log(
    "  node deployment/phoenix/review.ts annotate <id[,id]> <answer> <why, in your words>",
  );
}

/** The classifier's answer, or something honest when it cannot be read. */
function verdictOf(raw: string | null): { bucket: string; reason: string } {
  try {
    const parsed = JSON.parse(raw ?? "") as { bucket?: string; reason?: string };
    return { bucket: parsed.bucket ?? "?", reason: parsed.reason ?? "" };
  } catch {
    // The classifier's answer is JSON by contract, so this is version skew rather than noise —
    // show whatever it actually said instead of hiding it behind a parse error.
    return { bucket: "?", reason: raw ?? "" };
  }
}

/**
 * As much of the message as is worth reading before deciding.
 *
 * Bounded because a marketing email is thousands of characters of footer, and the judgement is
 * almost always made in the first few lines — the same reason the classifier truncates at 4000.
 */
function excerpt(body: string): string {
  const collapsed = body.replace(/\s+/g, " ").trim();
  return collapsed.length <= 600 ? collapsed : `${collapsed.slice(0, 600)}…`;
}

/** Wraps prose to a readable column, because a 600-character line is not a sentence to a reader. */
function wrap(text: string, indent: string): string {
  const width = 78 - indent.length;
  const lines: string[] = [];
  let line = "";
  for (const word of text.split(/\s+/)) {
    if (line.length + word.length + 1 > width) {
      lines.push(line);
      line = word;
    } else {
      line = line === "" ? word : `${line} ${word}`;
    }
  }
  if (line !== "") lines.push(line);
  return lines.map((one) => `${indent}${one}`).join("\n");
}

/** Writes one verdict back, as a human's. */
async function annotate(spanIds: string[], label: string, explanation: string): Promise<void> {
  const configs = (await (
    await fetch(`${PHOENIX}/v1/annotation_configs`).then((r) => r)
  ).json()) as {
    data: { name: string; values?: { label: string }[] }[];
  };

  // Which question this span is being asked is decided by its project, and the caller passes only a
  // span id — so the label is checked against every config that offers it. A typo would otherwise
  // create a real annotation carrying a label no config knows, which reads as a judgement and is
  // not one.
  const allowed = new Set(
    configs.data.flatMap((config) => (config.values ?? []).map((value) => value.label)),
  );
  if (!allowed.has(label)) {
    console.error(`"${label}" is not a label any config offers: ${[...allowed].join(", ")}`);
    process.exit(1);
  }

  const response = await fetch(`${PHOENIX}/v1/span_annotations?sync=true`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      // Several ids at once, because the same message classified twice is one judgement wearing two
      // span ids and asking for it to be typed twice is how a reviewer stops reviewing.
      data: await Promise.all(
        spanIds.map(async (spanId) => ({
          span_id: spanId,
          name: await nameFor(spanId),
          // HUMAN, because it is one: a person said this out loud and an agent typed it. Recording
          // it as anything else would make the review set a mixture of judgements and guesses, and
          // the whole value of the set is that a human stood behind every row.
          annotator_kind: "HUMAN",
          result: { label, score: null, explanation },
        })),
      ),
    }),
  });

  if (!response.ok) {
    console.error(`Phoenix refused it (${String(response.status)}): ${await response.text()}`);
    process.exit(1);
  }
  for (const spanId of spanIds) console.log(`${spanId}  = ${label}`);
}

/** Which question a span is being asked, from the project it lives in. */
async function nameFor(spanId: string): Promise<string> {
  const data = await graphql<{
    projects: {
      edges: { node: { name: string; spans: { edges: { node: { spanId: string } }[] } } }[];
    };
  }>(
    `{ projects(first: 20) { edges { node { name
         spans(first: 1000) { edges { node { spanId } } } } } } }`,
  );

  for (const { node: project } of data.projects.edges) {
    if (!project.spans.edges.some(({ node }) => node.spanId === spanId)) continue;
    const asks = ASKS[project.name];
    if (asks === undefined) break;
    return asks;
  }
  console.error(`No project this tool knows about holds span ${spanId}.`);
  process.exit(1);
}

const [command, ...rest] = process.argv.slice(2);

if (command === "list") {
  await list();
} else if (command === "annotate") {
  const [ids, label, ...words] = rest;
  const explanation = words.join(" ");
  if (ids === undefined || label === undefined || explanation === "") {
    console.error("usage: review.ts annotate <spanId[,spanId…]> <label> <explanation…>");
    process.exit(1);
  }
  await annotate(ids.split(","), label, explanation);
} else {
  console.error("usage: review.ts list | review.ts annotate <spanId> <label> <explanation…>");
  process.exit(1);
}
