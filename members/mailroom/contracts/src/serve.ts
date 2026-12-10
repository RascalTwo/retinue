import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

export interface Served {
  port: number;
  /** Closes the listener and drops open connections, so a test's teardown never waits on keep-alive. */
  stop: () => void;
}

/**
 * A fetch-style handler on `node:http`: a `Request` in, a `Response` out. What the fakes and the
 * consent page need from a server, and no more. Port 0 picks a free one; a handler that throws
 * answers 500 with the error's text.
 */
export async function serve(
  handle: (request: Request) => Response | Promise<Response>,
  port = 0,
): Promise<Served> {
  const server = createServer((req, res) => {
    void (async () => {
      try {
        const chunks: Buffer[] = [];
        for await (const chunk of req) chunks.push(chunk as Buffer);
        const headers = new Headers();
        for (let i = 0; i < req.rawHeaders.length; i += 2) {
          headers.append(req.rawHeaders[i] ?? "", req.rawHeaders[i + 1] ?? "");
        }
        const request = new Request(`http://${req.headers.host ?? "localhost"}${req.url ?? "/"}`, {
          method: req.method ?? "GET",
          headers,
          ...(chunks.length > 0 ? { body: Buffer.concat(chunks) } : {}),
        });
        const response = await handle(request);
        res.writeHead(response.status, Object.fromEntries(response.headers));
        res.end(Buffer.from(await response.arrayBuffer()));
      } catch (error) {
        res.writeHead(500).end(String(error));
      }
    })();
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, resolve);
  });
  return {
    port: (server.address() as AddressInfo).port,
    stop: () => {
      server.closeAllConnections();
      server.close();
    },
  };
}
