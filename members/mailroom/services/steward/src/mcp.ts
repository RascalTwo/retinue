import { spawn } from "node:child_process";

/**
 * A minimal MCP client, for driving a browser that is already signed in.
 *
 * MCP is JSON-RPC 2.0 over newline-delimited stdio, and a *client* is an ordinary program — there is
 * no model involved here. That distinction is the whole reason this approach is viable: it gets the
 * browser session an extension has, at the cost and determinism of a script.
 */
export interface McpClient {
  /** Calls a tool and returns its text content. Throws if the tool reports an error. */
  call(tool: string, args: Record<string, unknown>): Promise<string>;
  close(): void;
}

export interface McpOptions {
  command: string;
  args: string[];
  /** How long any single call may take. A browser that has gone away must not hang the cycle. */
  timeoutMs?: number;
}

/**
 * Which of two very different problems a browser source just had.
 *
 * The distinction decides whether the owner is told, and it is close to a rule about which file
 * threw: everything in this one is `unreachable`, everything in `owa.ts` is `broken`.
 *
 * - `unreachable` — the server ran and the browser was not there. Chrome is closed, the laptop is
 *   shut. A state the owner created and already knows about, so it is logged and retried on the next
 *   beat and nothing is said. Announcing it would mean a DM every evening and another every morning,
 *   which is how a channel that has to work when it matters gets muted.
 * - `broken` — this machine cannot do the job until a human changes something. The mailbox answered
 *   wrong (signed out, session expired, selectors moved), or the command would not launch at all.
 *   Nobody knows but this machine, and the mailbox goes unread until someone looks, so it is
 *   announced once and its recovery announced too.
 *
 * The hole this leaves: Chrome running with the extension *uninstalled* reads as `unreachable` and
 * stays quiet indefinitely, because the server starts fine and simply finds no browser. The cycle
 * report counts it so the log still shows it.
 * ponytail: no consecutive-failure counter — add one, and an `outage` column to survive a restart,
 * if a source is ever silently unreachable for long enough to matter.
 */
export type McpFault = "unreachable" | "broken";

/** Raised for anything that means "this browser is not usable right now". */
export class McpError extends Error {
  readonly fault: McpFault;

  constructor(
    message: string,
    /** Defaults to the transport's own failure, which is everything this file raises. */
    fault: McpFault = "unreachable",
  ) {
    super(message);
    this.fault = fault;
    this.name = "McpError";
  }
}

interface Message {
  id?: number;
  result?: { content?: { text?: string }[]; isError?: boolean };
  error?: { message?: string };
}

/**
 * Connects, performs the MCP handshake, and hands back a client.
 *
 * Connect-per-cycle rather than a long-lived connection: at a poll interval measured in tens of
 * minutes the few seconds of startup are free, and it means no accumulated browser state to go
 * stale and nothing to reconnect. A closed Chrome simply fails this cycle, which the caller reports
 * as a source being down rather than a crash.
 */
export async function connectMcp(options: McpOptions): Promise<McpClient> {
  const timeoutMs = options.timeoutMs ?? 90_000;
  const child = spawn(options.command, options.args, { stdio: ["pipe", "pipe", "pipe"] });

  const pending = new Map<number, { resolve: (m: Message) => void; reject: (e: Error) => void }>();
  let nextId = 1;
  let buffer = "";
  let died: Error | null = null;

  child.stdout.on("data", (chunk: Buffer) => {
    buffer += chunk.toString("utf8");
    let cut: number;
    while ((cut = buffer.indexOf("\n")) !== -1) {
      const line = buffer.slice(0, cut).trim();
      buffer = buffer.slice(cut + 1);
      if (line === "") continue;
      try {
        const message = JSON.parse(line) as Message;
        if (typeof message.id === "number") {
          pending.get(message.id)?.resolve(message);
          pending.delete(message.id);
        }
      } catch {
        // The server logs to stdout occasionally. Not every line is JSON-RPC, and a stray one is
        // not a reason to fail a poll.
      }
    }
  });

  const onDead = (reason: string, fault: McpFault = "unreachable"): void => {
    died = new McpError(reason, fault);
    for (const { reject } of pending.values()) reject(died);
    pending.clear();
  };
  // Failing to *launch* the command is not a shut laptop — it is a machine that will never be able
  // to run this source until a human changes something, so it is `broken` and gets said out loud.
  // Learned the first time this ran under `launchd`, which has a PATH of `/usr/bin:/bin:/usr/sbin:
  // /sbin` and therefore no `npx`: the source reported itself down, correctly and silently, and
  // would have stayed down forever without a word. Exiting *after* it started is the other case —
  // the server ran and could not reach a browser — and that is an ordinary closed Chrome.
  child.on("error", (error) => {
    onDead(`could not start ${options.command}: ${error.message}`, "broken");
  });
  child.on("exit", (code) => {
    onDead(`${options.command} exited (${String(code)}) — is Chrome running with the extension?`);
  });

  function request(method: string, params?: unknown): Promise<Message> {
    if (died !== null) return Promise.reject(died);
    const id = nextId++;
    return new Promise<Message>((resolve, reject) => {
      pending.set(id, { resolve, reject });
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new McpError(`${method} timed out after ${String(timeoutMs)}ms`));
      }, timeoutMs);
      // Clearing on settle rather than leaving it: an unref'd timer per call would keep the loop
      // alive for a minute and a half after the cycle is done.
      const settle = (fn: () => void): void => {
        clearTimeout(timer);
        fn();
      };
      pending.set(id, {
        resolve: (m) => {
          settle(() => {
            resolve(m);
          });
        },
        reject: (e) => {
          settle(() => {
            reject(e);
          });
        },
      });
      child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", id, method, params })}\n`);
    });
  }

  await request("initialize", {
    protocolVersion: "2024-11-05",
    capabilities: {},
    clientInfo: { name: "steward", version: "1" },
  });
  child.stdin.write(`${JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" })}\n`);

  return {
    async call(tool, args) {
      const message = await request("tools/call", { name: tool, arguments: args });
      if (message.error !== undefined) {
        throw new McpError(`${tool}: ${message.error.message ?? "unknown error"}`);
      }
      const text = (message.result?.content ?? []).map((c) => c.text ?? "").join("\n");
      // The server reports tool failures in-band rather than as JSON-RPC errors, so an unchecked
      // call would read an error string as if it were page content.
      if (message.result?.isError === true) throw new McpError(`${tool}: ${text.slice(0, 300)}`);
      return text;
    },
    close() {
      child.kill();
    },
  };
}
