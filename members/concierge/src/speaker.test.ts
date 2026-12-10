import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { makeSpeaker, type Player, type Wav } from "./speaker.ts";

const wav = (n: number): Wav => new Uint8Array([n]);

function rig() {
  const said: string[] = [];
  const speaking: boolean[] = [];
  const finish: (() => void)[] = [];
  const player: Player = {
    wav: (d) =>
      new Promise((done) => {
        said.push(`harper ${d[0]}`);
        finish.push(done);
      }),
    phone: (t) =>
      new Promise((done) => {
        said.push(`phone ${t}`);
        finish.push(done);
      }),
    stop: () => {
      said.push("stopped");
    },
  };
  return {
    said,
    speaking,
    finish,
    speaker: makeSpeaker(
      player,
      (on) => {
        speaking.push(on);
      },
      1000,
    ),
  };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("the speaker", () => {
  it("GIVEN two answers, WHEN the second voice arrives first, THEN they are still said in order, one at a time", async () => {
    const r = rig();
    r.speaker.expect(1, "one");
    r.speaker.expect(2, "two");
    r.speaker.audio(2, wav(2));
    await vi.advanceTimersByTimeAsync(0);
    expect(r.said).toEqual([]); // the first isn't ready
    r.speaker.audio(1, wav(1));
    await vi.advanceTimersByTimeAsync(0);
    expect(r.said).toEqual(["harper 1"]);
    r.finish[0]?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(r.said).toEqual(["harper 1", "harper 2"]);
    r.finish[1]?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(r.speaking).toEqual([true, false, true, false]);
  });

  it("WHEN the PC says it has no voice, THEN the phone says it", async () => {
    const r = rig();
    r.speaker.expect(1, "hello");
    r.speaker.phoneVoice(1);
    await vi.advanceTimersByTimeAsync(0);
    expect(r.said).toEqual(["phone hello"]);
  });

  it("WHEN the PC says nothing for too long, THEN the phone says it", async () => {
    const r = rig();
    r.speaker.expect(1, "hello");
    await vi.advanceTimersByTimeAsync(999);
    expect(r.said).toEqual([]);
    await vi.advanceTimersByTimeAsync(2);
    expect(r.said).toEqual(["phone hello"]);
  });

  it("WHEN they start talking, THEN what is playing stops and what was waiting is dropped, even if its voice comes after", async () => {
    const r = rig();
    r.speaker.expect(1, "one");
    r.speaker.expect(2, "two");
    r.speaker.audio(1, wav(1));
    await vi.advanceTimersByTimeAsync(0);
    r.speaker.hush();
    r.finish[0]?.();
    r.speaker.audio(2, wav(2));
    await vi.advanceTimersByTimeAsync(2000);
    expect(r.said).toEqual(["harper 1", "stopped"]);
    expect(r.speaking.at(-1)).toBe(false);
    r.speaker.expect(3, "three"); // and the next answer is said
    r.speaker.audio(3, wav(3));
    await vi.advanceTimersByTimeAsync(0);
    expect(r.said.at(-1)).toBe("harper 3");
  });
});
