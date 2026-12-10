import { serve } from "@r2/contracts/serve";
/**
 * A stand-in for Ollama's `/api/chat`, over real HTTP.
 *
 * Rung 2 of the fidelity ladder, and `node:http` rather than Microcks or MSW for the same reason
 * `fake-gmail.ts` gives: the thing under test is the composer's own client doing real requests and
 * parsing real newline-delimited JSON, and one file beside the code it tests is less machinery than
 * a spec pipeline for a two-endpoint API.
 *
 * What it has to get right is the *streaming* shape, because that is what the composer reads:
 * `stream: true` makes Ollama emit one JSON object per line, each carrying a fragment of the answer,
 * ending with `done: true`. A fake that returned one whole JSON body would pass while the real
 * client hung.
 */
export interface FakeOllamaScript {
  /** One answer per call, in order. The last is repeated if the composer asks again. */
  answers: string[];
}

export interface FakeOllama {
  url: string;
  /** Whether each call carried a `format` schema — the whole point of the fallback. */
  constrained: boolean[];
  stop(): void;
}

export async function startFakeOllama(script: FakeOllamaScript): Promise<FakeOllama> {
  const constrained: boolean[] = [];

  const server = await serve(async (request) => {
    const body = (await request.json()) as { format?: unknown };
    const index = constrained.length;
    constrained.push(body.format !== undefined);
    const answer = script.answers[index] ?? script.answers[script.answers.length - 1] ?? "";

    // Ollama chunks the answer as it generates it. Splitting into several lines here is not
    // decoration: it is what proves the composer concatenates rather than reading the first chunk.
    // Sliced by a fixed width rather than per character, so a multi-byte character in a subject
    // line is not torn in half by the fake in a way the real server never would.
    const chunks = answer.match(/[\s\S]{1,8}/g) ?? [];
    const lines = [
      ...chunks.map((content) => JSON.stringify({ message: { content }, done: false })),
      JSON.stringify({ message: { content: "" }, done: true }),
    ];
    return new Response(`${lines.join("\n")}\n`, {
      headers: { "content-type": "application/x-ndjson" },
    });
  });

  return {
    url: `http://127.0.0.1:${String(server.port)}`,
    constrained,
    stop: (): void => {
      server.stop();
    },
  };
}
