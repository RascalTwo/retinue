# pantry

A picture-first phone app over my Grocy on the NAS. Grocy stays the database; pantry is a nicer way in than Grocy Android: big pictures, search on the home screen, and a view per place. You can browse, scan, add, use up, move and undo, and a barcode Grocy doesn't know fills itself in; a photo for things nobody knows comes next (the Pantry wayfinder map's build steps).

## Using it

Open pantry's tailnet address (`https://my-nas.my-tailnet.ts.net:8447`) on the phone, with Tailscale on (it is tailnet only). The first time, paste pantry's secret; the page keeps it in localStorage, and **Forget secret** at the bottom clears it.

- **Places:** a tile per place with pictures of what's in it, places with things first; empty places are small tiles. Tap one for a big-picture grid of its things.
- **Everything:** every thing in every place, with its place under the name.
- **Search:** the box on top searches every place by name.
- **How much is left** is on each picture: pieces are counted ("5 left"), anything else is about how much ("¾ left", "×2"). A single full package says nothing.
- **Tap a picture** or **Scan** a barcode, then:
  - **Add**: one package, or a pack's worth of pieces (6 Danish), to a place. The last place you used is first and marked.
  - **Use some**: for pieces, Ate 1, Ate 2 or All gone; for anything else, how much is left now (¾, ½, ¼ or Gone), offering only less than there is. Using some marks a sealed package opened by itself.
  - **Move**: all of it from one place to another.
  - **Undo** shows after every change.
- **The scanner** keeps the action you picked for the next scan, until you leave it with **Done scanning**.
- **A new thing** (a barcode Grocy doesn't know) is looked up and filled in on one card: its picture, name and size to check, pieces in a pack (1 means it's said by how much is left), and where it goes, with the place for that kind of thing (freezer, fridge, cupboard) that already holds the most first. Tapping a place makes it in Grocy, with its barcode and picture, and adds one; Undo takes back the add.
- **Read the label**, on a new thing the lookups didn't fully know: take a photo of the label with pantry's camera, and the PC reads it (about 10 s) and fills in the card; the photo becomes its picture. For Hy-Vee and Aldi own brands it also searches that store's site. With the PC off, the card says so and the name is typed.

Coming back to the app reloads what's in stock, so changes made in Grocy meanwhile show up.

## How it fits together

```
phone (tailnet) → tailscale serve :8447 on the NAS → door (Caddy, :8094) checks the secret → Hono app → Grocy (LAN, :8093)
```

- The door refuses every `/api/*` request without `Authorization: Bearer <PANTRY_SECRET>`; the page itself is open.
- `server/app.ts` holds pantry's own Grocy key and makes only fixed calls: reads (`/api/home`, `/api/products/<id>`, `/api/barcodes/<code>` matching every barcode form, `/api/pictures/<file>` resized by Grocy) and changes (`/api/products/<id>/add`, `/use`, `/move`, and `/api/undo`, newest first). Grocy keys have full rights, so it is never a passthrough.
- `server/rules.ts` is pantry's own arithmetic: how much is left in words, UPC-A/EAN-13/UPC-E forms, what "¾ left" asks of Grocy (use the difference, then open what stays), and a new thing's pieces per pack, kind and place.
- `server/lookup.ts` looks up a new barcode (`/api/lookup/<code>`, its picture at `/api/lookup/<code>/picture`; `/api/new` makes it): the local product copies on the NAS (`PRODUCTS_DB`, used once the file exists; its tables are in the ADR below), else live OpenFoodFacts, then UPCitemdb's free API, each filling only what's still blank.
- `/api/lookup/<code>/label` sends a label photo to switchboard's `/label` on the PC (`LABEL_URL`, required once `LABEL_SECRET` is set, which opens only that route), where a stripped `claude -p` reads it ([switchboard's README](../switchboard/README.md)); without `LABEL_SECRET`, labels aren't read.
- `copies/copies.py` builds and refreshes that local copy on the NAS host: `build` once from OFF's full JSONL export and USDA's branded foods zip in `/mnt/tank/apps/pantry/sources/`, then `refresh` daily as a TrueNAS cron job (OFF's daily deltas; a new USDA release, checked monthly). Each new copy is a block clone of the old one, checked, then renamed over it; a failure keeps the old copy and TrueNAS emails the error. Its log is `sources/copies.log`.
- Barcodes are read by the phone's own `BarcodeDetector`, else the `barcode-detector` ponyfill with its zxing-wasm file served by pantry itself.
- The page fetches pictures with the secret and shows them as blob URLs, since `<img>` can't send a header.

Decisions: run pantry on the NAS behind its own door, deploy it by hand like concierge, say how much is left by using the difference, then opening, fill in new things through a chain whose local copy turns on by itself, build and refresh the local product copies on the NAS host, read labels with a stripped claude -p on the PC.

## Developing

`npm ci`, then `npm run check` (format, lint, types, unit tests, build, Playwright journeys on a Pixel 7 screen against faked server answers, a stand-in barcode reader and Chromium's fake camera). Lookups are tested on OpenFoodFacts and UPCitemdb answers recorded in `server/recorded/`, never the live sites. The local copy's script has its own test: `copies/test_copies.py`. `npm run dev` serves the page alone; the server needs `GROCY_URL` and `GROCY_API_KEY` (`npm run build && npm start`).

## Deploy

From Git Bash on the PC, which has the NAS key (and `~/.config/pantry/env` with `PANTRY_NAS` and `HOMELAB`, as `deploy.env.example` shows), in a worktree of the branch (the PC's own checkouts are reset by scheduled syncs):

```sh
git -C /path/to/retinue fetch origin && git -C /path/to/retinue worktree add /path/to/retinue-wt/pantry <branch>   # once
git -C /path/to/retinue-wt/pantry pull
bash /path/to/retinue-wt/pantry/members/pantry/deploy.sh
```

It builds the page and the one-file server, copies them with the Caddyfile and `copies/copies.py` to `/mnt/tank/apps/pantry/`, makes the copies' daily cron job if it's missing, deploys homelab's `nas-apps/pantry/compose.yaml` and restarts the containers. The two secret files (`env` with `PANTRY_SECRET`, `app.env` with `GROCY_API_KEY` and `LABEL_SECRET`, the same value as the PC's `~\.config\switchboard\label-secret`) are put there by hand once and never pass through the deploy.
