import { mkdtemp, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, expect, test } from "vitest";
import { REASON_MAX_LENGTH, systemPrompt } from "./classify.ts";

// Deliberately not in classify.live.test.ts. Nothing here needs a model, and the fast suite skips
// that file wholesale — a guard this important must not be one of the things that skipping loses.
test("Given the classifier's reason bound, When it is compared to Ollama's grammar limit, Then it stays under it", () => {
  // Ollama compiles the classifier schema into a grammar and rejects the request outright at 2000
  // per field, so this bound breaking does not degrade classification, it stops it entirely.
  expect(REASON_MAX_LENGTH).toBeLessThan(2000);
});

// Also deliberately not in the live file: which prompt a mailbox is judged by is decided by the
// filesystem, not the model, and getting it wrong is silent — work mail judged by the personal
// prompt still returns a confident verdict.
describe("choosing the prompt for a mailbox", () => {
  let dir: string;

  beforeEach(async () => {
    dir = await mkdtemp(join(tmpdir(), "r2-prompts-"));
    await writeFile(join(dir, "email.md"), "the default prompt", "utf8");
  });

  test("Given a mailbox with no prompt of its own, When it is classified, Then the default is used", async () => {
    expect(await systemPrompt(dir, "personal@example.com")).toBe("the default prompt");
  });

  test("Given a mailbox with its own prompt, When it is classified, Then that one replaces the default outright", async () => {
    await writeFile(join(dir, "work@example.com.md"), "the work prompt", "utf8");

    // Replaced, not appended. The rule a work inbox most needs changed is "bulk mail addressed to a
    // list is never" — an appended exception would leave the prompt arguing with itself.
    expect(await systemPrompt(dir, "work@example.com")).toBe("the work prompt");
    expect(await systemPrompt(dir, "personal@example.com")).toBe("the default prompt");
  });

  test("Given no prompt file at all, When a mailbox is classified, Then it fails loudly rather than judging with nothing", async () => {
    const empty = await mkdtemp(join(tmpdir(), "r2-prompts-empty-"));

    // Assigned in a catch rather than asserted with `.rejects`, which is not thenable here — and
    // left as "" so a call that wrongly *succeeds* fails this test instead of passing it silently.
    let raised = "";
    try {
      await systemPrompt(empty, "personal@example.com");
    } catch (error) {
      raised = (error as Error).message;
    }
    expect(raised).toMatch(/No classifier prompt/);
  });

  // The prompt that actually ships. A missing or renamed file would take every mailbox down, and it
  // is the one input to classification that no type checks.
  test("Given the repository's own prompt directory, When steward starts, Then the default prompt is there and is not empty", async () => {
    const shipped = await systemPrompt("services/steward/prompts", "nobody@example.com");
    expect(shipped.length).toBeGreaterThan(500);
    expect(shipped).toContain("never");
  });
});
