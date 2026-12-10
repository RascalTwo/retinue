#!/usr/bin/env python3
"""copies.py on tiny made-up downloads, no network (deltas and the USDA page are file:// URLs). Run: ./test_copies.py"""
import csv, gzip, io, json, os, sqlite3, subprocess, sys, tempfile, zipfile
from pathlib import Path

here = Path(__file__).resolve().parent
root = Path(tempfile.mkdtemp(prefix="copies-"))
src, web = root / "sources", root / "web"
src.mkdir(), web.mkdir()
env = {**os.environ, "PANTRY_SOURCES": str(src), "OFF_DELTAS": f"file://{web}/", "USDA_PAGE": f"file://{web}/page.html", "USDA_FILES": f"file://{web}/"}


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(here / "copies.py"), *args], env=env, capture_output=True, text=True)


def off(code: str, name: str, t: int) -> str:
    return json.dumps({"code": code, "product_name": name, "last_modified_t": t, "nested": {"code": "x"}})


def usda_zip(path: Path, rows: list[tuple[str, str, str]]) -> None:
    """rows: (fdc_id, gtin_upc, description)."""
    def table(head, body):
        out = io.StringIO()
        w = csv.writer(out, quoting=csv.QUOTE_ALL)
        w.writerow(head), w.writerows(body)
        return out.getvalue()
    d = path.stem
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{d}/food.csv", table(["fdc_id", "data_type", "description"], [(f, "branded_food", desc) for f, _, desc in rows]))
        z.writestr(f"{d}/sample_food.csv", table(["fdc_id", "description"], [("1", "NOT THIS ONE")]))
        z.writestr(f"{d}/branded_food.csv", table(["fdc_id", "brand_owner", "gtin_upc", "package_weight"], [(f, "Hy-Vee, Inc.", g, "12 oz/340 g") for f, g, _ in rows]))


def db() -> sqlite3.Connection:
    return sqlite3.connect(src / "products.sqlite")


lines = [
    off("0024100104437", "Cheez-It", 100), off("03431801", "Strawberry syrup", 200), off("0034000003181", "Syrup", 150),
    off("not-a-code", "junk", 900), off("", "no code", 900), off("0000000000000", "zeros", 900),
]
with gzip.open(src / "openfoodfacts-products.jsonl.gz", "wt") as f:
    f.write("\n".join(lines) + "\n")
usda_zip(src / "FoodData_Central_branded_food_csv_2026-10-29.zip", [
    ("10", "075450071771", "HONEY GRAHAM CRUNCH"), ("12", "00075450071771", "HONEY GRAHAM CRUNCH CEREAL"),  # same barcode, newer food
    ("11", "024100104437", "CHEEZ-IT"), ("13", "n/a", "NO BARCODE"),
])

# build: every form meets on stripped digits, the line kept unchanged, the newest USDA food per barcode.
r = run("build")
assert r.returncode == 0, r.stderr
with db() as c:
    assert c.execute("select product from off where key = '3431801'").fetchone()[0] == lines[1]
    assert sorted(k for k, in c.execute("select key from off")) == ["24100104437", "34000003181", "3431801"]
    food = json.loads(c.execute("select food from usda where key = '75450071771'").fetchone()[0])
    assert (food["description"], food["package_weight"]) == ("HONEY GRAHAM CRUNCH CEREAL", "12 oz/340 g"), food
    assert c.execute("select count(*) from usda").fetchone()[0] == 2
    assert dict(c.execute("select * from meta"))["off_through"] == "200"  # junk rows don't count
assert oct((src / "products.sqlite").stat().st_mode)[-3:] == "644"

# refresh: deltas ending after the copy are applied in order; one already in it is skipped.
def delta(start: int, end: int, products: list[str]) -> str:
    name = f"openfoodfacts_products_{start}_{end}.json.gz"
    with gzip.open(web / name, "wt") as f:
        f.write("\n".join(products) + "\n")
    return name

names = [delta(300, 400, [off("0024100104437", "Cheez-It Extra Toasty", 350), off("0850069209605", "Cotton candy", 390)]),
         delta(180, 300, [off("0034000003181", "Hershey's Syrup", 250)]), delta(50, 150, [off("0024100104437", "OLD", 60)])]
(web / "index.txt").write_text("\n".join(names) + "\n")
(web / "page.html").write_text('<a href="/fdc-datasets/FoodData_Central_branded_food_csv_2026-10-29.zip">x</a>')
r = run("refresh")
assert r.returncode == 0, r.stderr
with db() as c:
    names_now = {k: json.loads(p)["product_name"] for k, p in c.execute("select key, product from off")}
    assert names_now == {"24100104437": "Cheez-It Extra Toasty", "3431801": "Strawberry syrup", "34000003181": "Hershey's Syrup", "850069209605": "Cotton candy"}, names_now
    assert dict(c.execute("select * from meta"))["off_through"] == "400"
assert not list(src.glob("openfoodfacts_products_*")) and not (src / "products.sqlite.new").exists()
assert "nothing new" in run("refresh").stdout

# A new USDA release, once a month: downloaded, swapped in whole.
with db() as c:
    c.execute("update meta set value = '0' where name = 'usda_checked'")
usda_zip(web / "FoodData_Central_branded_food_csv_2027-04-29.zip", [("20", "075450071771", "HONEY GRAHAM CRUNCH 2027"), ("21", "024100104437", "CHEEZ-IT")])
(web / "page.html").write_text("FoodData_Central_branded_food_csv_2026-10-29.zip FoodData_Central_branded_food_csv_2027-04-29.zip")
r = run("refresh")
assert r.returncode == 0, r.stderr
with db() as c:
    assert json.loads(c.execute("select food from usda where key = '75450071771'").fetchone()[0])["description"] == "HONEY GRAHAM CRUNCH 2027"
    assert dict(c.execute("select * from meta"))["usda"] == "FoodData_Central_branded_food_csv_2027-04-29.zip"

# Failures say why on stderr, exit 1 and leave the old copy.
before = (src / "products.sqlite").read_bytes()
(web / "index.txt").write_text(delta(500, 600, [off("1", "x", 550)]) + "\n")  # 400..500 is gone: missed changes
r = run("refresh")
assert r.returncode == 1 and "missed" in r.stderr, r
with db() as c:
    c.execute("update meta set value = '0' where name = 'usda_checked'")
before = (src / "products.sqlite").read_bytes()
(web / "index.txt").write_text("")
usda_zip(web / "FoodData_Central_branded_food_csv_2027-10-29.zip", [("30", "075450071771", "HONEY"), ("31", "011111111111", "OTHER")])  # Cheez-It lost
(web / "page.html").write_text("FoodData_Central_branded_food_csv_2027-10-29.zip")
r = run("refresh")
assert r.returncode == 1 and "lost 24100104437" in r.stderr, r
assert (src / "products.sqlite").read_bytes() == before
(web / "page.html").write_text("a redesigned page")
r = run("refresh")
assert r.returncode == 1 and "page changed" in r.stderr, r
assert run("nonsense").returncode == 1

print("ok copies")
