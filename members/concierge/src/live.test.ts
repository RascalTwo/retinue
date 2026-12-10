import { describe, expect, it } from "vitest";
import { median, whyClosed } from "./live.ts";
import { ticketFrom } from "./switchboard.ts";

describe("median", () => {
  it("is the middle of an odd count, and the mean of the two middles of an even one, whatever the order", () => {
    expect(median([9, 1, 5])).toBe(5);
    expect(median([4, 1, 3, 2])).toBe(2.5);
    expect(median([7])).toBe(7);
  });
});

describe("whyClosed", () => {
  it("names the reasons the PC and the network give", () => {
    expect(whyClosed({ code: 4001, reason: "x" })).toBe("replaced by a newer live session");
    expect(whyClosed({ code: 1006, reason: "" })).toBe("the connection dropped");
    expect(whyClosed({ code: 1009, reason: "" })).toBe("a message was too big");
    expect(whyClosed({ code: 4999, reason: "because" })).toBe("because");
    expect(whyClosed({ code: 4999, reason: "" })).toBe("code 4999");
  });
});

describe("ticketFrom", () => {
  it("reads the door's answers", () => {
    expect(ticketFrom(200, '{"t":"abc"}')).toEqual({ kind: "ok", t: "abc" });
    expect(ticketFrom(401, "Refused")).toEqual({ kind: "refused" });
    expect(ticketFrom(200, "PC offline, not sent")).toEqual({ kind: "offline" });
    expect(ticketFrom(200, "<html>be right back</html>")).toEqual({ kind: "offline" });
    expect(ticketFrom(200, '{"t":5}').kind).toBe("failed");
    expect(ticketFrom(200, "null").kind).toBe("failed");
    expect(ticketFrom(429, "Refused").kind).toBe("failed");
    expect(ticketFrom(0, "No connection, not sent")).toEqual({
      kind: "failed",
      why: "No connection, not sent",
    });
  });
});
