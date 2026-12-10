#!/usr/bin/env python3
"""Pantry's local product copies: OpenFoodFacts and USDA branded foods in one SQLite file, by barcode.

Runs on the NAS host (python3, standard library only), as the apps user:
  copies.py build     the whole file, from the downloads in sources/ (once, or to start over)
  copies.py refresh   OFF's new daily deltas, and a new USDA release when one is out (checked monthly)
Either way the new copy is made and checked beside the old one, then renamed over it; anything wrong
leaves the old copy, says why on stderr and exits 1, which TrueNAS's cron job turns into an email.

The file is what pantry's server/lookup.ts (`localCopy`) reads: `off(key, product)`, a line of OFF's JSONL
per row, unchanged; `usda(key, food)`, branded_food.csv's columns plus food.csv's description, as JSON.
`key` is the barcode's digits without leading zeros. `meta` holds how far the copy is.
"""

import csv
import fcntl
import gzip
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
import zipfile
from email.utils import parsedate_to_datetime
from pathlib import Path

SOURCES = Path(os.environ.get("PANTRY_SOURCES", "/mnt/tank/apps/pantry/sources"))
DB = SOURCES / "products.sqlite"
OFF_EXPORT = SOURCES / "openfoodfacts-products.jsonl.gz"
DELTAS = os.environ.get("OFF_DELTAS", "https://static.openfoodfacts.org/data/delta/")
USDA_PAGE = os.environ.get("USDA_PAGE", "https://fdc.nal.usda.gov/download-datasets/")
USDA_FILES = os.environ.get("USDA_FILES", "https://fdc.nal.usda.gov/fdc-datasets/")
USDA_ZIP = re.compile(r"FoodData_Central_branded_food_csv_(\d{4}-\d{2}-\d{2})\.zip")
USDA_EVERY = 28 * 86400
AGENT = "pantry/1.0 (private household app)"  # OFF asks every client to name itself
# Things in the house, measured in both copies (Pantry map, ticket 15): a copy without them is broken.
KNOWN = {"off": ["24100104437", "3431801", "34000003181"], "usda": ["75450071771", "24100104437"]}

csv.field_size_limit(1 << 30)  # USDA ingredient lists run long


def key(code: str) -> str | None:
    return code.lstrip("0") or None if code.isdigit() else None


def log(*said: object) -> None:
    print(time.strftime("%Y-%m-%dT%H:%M:%S"), *said, flush=True)


def get(url: str, to: Path | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"user-agent": AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        if to is None:
            return r.read()
        with open(to, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        return b""


def open_db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("pragma journal_mode=off")  # a half-made copy is thrown away, never repaired
    db.execute("pragma synchronous=off")
    db.execute("pragma cache_size=-262144")
    return db


def meta(db: sqlite3.Connection, name: str, default: str = "") -> str:
    row = db.execute("select value from meta where name = ?", (name,)).fetchone()
    return row[0] if row else default


def set_meta(db: sqlite3.Connection, **values: object) -> None:
    db.executemany("insert or replace into meta values (?, ?)", [(k, str(v)) for k, v in values.items()])


def add_off(db: sqlite3.Connection, lines) -> int:
    """Puts OFF products in, a newer line for the same key replacing the older; returns the newest change time."""
    newest = 0

    def rows():
        nonlocal newest
        for line in lines:
            p = json.loads(line)
            k = key(str(p.get("code", "")))
            if k:
                newest = max(newest, int(p.get("last_modified_t") or 0))
                yield k, line.rstrip("\n")

    db.execute("begin")
    db.executemany("insert or replace into off values (?, ?)", rows())
    db.execute("commit")
    return newest


def add_usda(db: sqlite3.Connection, zip_path: Path) -> None:
    """Replaces the usda table with a release; a barcode listed twice keeps its newest food (highest fdc_id)."""
    with zipfile.ZipFile(zip_path) as z:
        name = lambda end: next(n for n in z.namelist() if n.endswith(end))
        with z.open(name("/food.csv")) as f:
            described = {r["fdc_id"]: r["description"] for r in csv.DictReader(io.TextIOWrapper(f, "utf-8"))}
        db.execute("begin")
        db.execute("delete from usda")
        with z.open(name("/branded_food.csv")) as f:
            db.executemany(
                "insert into usda values (?, ?) on conflict(key) do update set food = excluded.food"
                " where json_extract(excluded.food, '$.fdc_id') + 0 > json_extract(usda.food, '$.fdc_id') + 0",
                (
                    (k, json.dumps({**r, "description": described.get(r["fdc_id"], "")}))
                    for r in csv.DictReader(io.TextIOWrapper(f, "utf-8"))
                    if (k := key(re.sub(r"\D", "", r["gtin_upc"])))
                ),
            )
        db.execute("commit")


def check_and_swap(new: Path, old_counts: dict[str, int]) -> None:
    db = sqlite3.connect(new)
    for table, keys in KNOWN.items():
        n = db.execute(f"select count(*) from {table}").fetchone()[0]
        # Deltas only add to off; a new USDA release may drop a little, never most of it.
        floor = old_counts.get(table, 0) * (1 if table == "off" else 0.9)
        if n == 0 or n < floor:
            raise SystemExit(f"copies: {table} has {n} rows (the old copy had {old_counts.get(table)}); kept the old copy")
        for k in keys:
            row = db.execute(f"select * from {table} where key = ?", (k,)).fetchone()
            if not row or not json.loads(row[1]):
                raise SystemExit(f"copies: {table} lost {k}, a product in the house; kept the old copy")
    db.close()
    new.chmod(0o644)
    os.replace(new, DB)  # pantry opens the file per lookup, so the next scan reads the new copy


def counts(path: Path) -> dict[str, int]:
    db = sqlite3.connect(path)
    try:
        return {t: db.execute(f"select count(*) from {t}").fetchone()[0] for t in KNOWN}
    finally:
        db.close()


def newest_usda_zip() -> Path:
    zips = sorted(SOURCES.glob("FoodData_Central_branded_food_csv_*.zip"))
    if not zips:
        raise SystemExit(f"copies: no USDA zip in {SOURCES}")
    return zips[-1]


def build() -> None:
    new = SOURCES / "products.sqlite.new"
    new.unlink(missing_ok=True)
    db = open_db(new)
    db.executescript(
        "create table off(key text primary key, product text);"
        "create table usda(key text primary key, food text);"
        "create table meta(name text primary key, value text);"
    )
    t0 = time.time()
    unzip = [shutil.which("pigz") or "gzip", "-dc", str(OFF_EXPORT)]
    with subprocess.Popen(unzip, stdout=subprocess.PIPE, text=True, encoding="utf-8") as p:
        assert p.stdout
        through = add_off(db, p.stdout)
    if p.returncode != 0:
        raise SystemExit(f"copies: {unzip[0]} exited {p.returncode} reading {OFF_EXPORT}")
    log("off", db.execute("select count(*) from off").fetchone()[0], "products in", round(time.time() - t0), "s")
    zip_path = newest_usda_zip()
    add_usda(db, zip_path)
    log("usda", db.execute("select count(*) from usda").fetchone()[0], "foods from", zip_path.name)
    set_meta(db, off_through=through, usda=zip_path.name, usda_checked=int(time.time()))
    db.close()
    check_and_swap(new, {})
    log("built", DB, round(time.time() - t0), "s")


def refresh() -> None:
    if not DB.exists():
        raise SystemExit(f"copies: no {DB} to refresh; run `copies.py build` first")
    db = sqlite3.connect(DB)
    through = int(meta(db, "off_through", "0"))
    usda_now, usda_checked = meta(db, "usda"), int(meta(db, "usda_checked", "0"))
    db.close()

    deltas = []
    for name in get(DELTAS + "index.txt").decode().split():
        m = re.fullmatch(r"openfoodfacts_products_(\d+)_(\d+)\.json\.gz", name)
        if m and int(m[2]) > through:
            deltas.append((int(m[1]), int(m[2]), name))
    deltas.sort()
    if deltas and deltas[0][0] > through:
        raise SystemExit(
            f"copies: OFF's deltas start at {deltas[0][0]}, after this copy ends ({through}): changes were missed."
            " Download a new full export and run `copies.py build`."
        )

    new_zip = None
    if time.time() - usda_checked > USDA_EVERY:
        page = get(USDA_PAGE).decode("utf-8", "replace")
        listed = sorted(set(USDA_ZIP.findall(page)))
        if not listed:
            raise SystemExit(f"copies: no USDA branded release listed on {USDA_PAGE}; has the page changed?")
        newest = f"FoodData_Central_branded_food_csv_{listed[-1]}.zip"
        if newest > usda_now:
            new_zip = SOURCES / newest
            get(USDA_FILES + newest, new_zip.with_suffix(".part"))
            if zipfile.ZipFile(new_zip.with_suffix(".part")).testzip() is not None:
                raise SystemExit(f"copies: the USDA download {newest} is damaged")
            new_zip.with_suffix(".part").rename(new_zip)

    if not deltas and new_zip is None and time.time() - usda_checked <= USDA_EVERY:
        log("nothing new")
        return

    old = counts(DB)
    new = SOURCES / "products.sqlite.new"
    new.unlink(missing_ok=True)
    # A block clone on ZFS: instant, and only the pages the refresh changes take new space.
    clone = ["cp", "--reflink=always"] if sys.platform == "linux" else ["cp", "-c"]  # -c: APFS, for the tests
    subprocess.run([*clone, str(DB), str(new)], check=True)
    db = open_db(new)
    for _, end, name in deltas:
        part = SOURCES / name
        get(DELTAS + name, part)
        with gzip.open(part, "rt", encoding="utf-8") as lines:
            add_off(db, lines)
        part.unlink()
        through = end
        log("applied", name)
    if new_zip:
        add_usda(db, new_zip)
        log("usda now", new_zip.name)
    set_meta(db, off_through=through, usda=new_zip.name if new_zip else usda_now)
    if time.time() - usda_checked > USDA_EVERY:
        set_meta(db, usda_checked=int(time.time()))
    db.close()
    check_and_swap(new, old)
    log("refreshed", counts(DB))


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what not in ("build", "refresh"):
        raise SystemExit("usage: copies.py build|refresh")
    with open(SOURCES / ".copies.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # a second run at once fails loudly instead of racing
        build() if what == "build" else refresh()
