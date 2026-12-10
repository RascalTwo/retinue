"""uv run --with numpy --with pytest pytest -q"""

import zlib

import numpy as np
import pytest

import recall


def fake_embed(texts, model=None):
    """Bag of words, so texts sharing words score close. No Ollama needed."""
    out = np.zeros((len(texts), 64), dtype=np.float32)
    for i, t in enumerate(texts):
        for w in t.lower().replace("|", " ").split()[4:]:  # past the prefix
            out[i, zlib.crc32(w.encode()) % 64] += 1
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


def test_put_search_replace_drop(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(recall, "embed", lambda t, m=None: calls.append(len(t)) or fake_embed(t))
    db = recall.connect(tmp_path / "r.sqlite")
    segs = [{"start": i * 10, "end": i * 10 + 10, "text": f"line {i}"} for i in range(9)]
    segs[7]["text"] = "the grafana dashboard for ticket 1187"
    assert recall.put(db, "steno", {"doc": "a", "segments": segs}, window=30) == (3, 3)
    recall.put(db, "steno", {"doc": "b", "chunks": [{"text": "lunch plans"}]})

    # chunks are 30 s windows; meaning and keyword both find the right one
    hit = recall.search(db, "grafana dashboard", n=1)[0]
    assert (hit["doc"], hit["chunk"]) == ("a", {"start": 60, "end": 90})
    assert recall.search(db, "1187", mode="keyword", n=1)[0]["doc"] == "a"
    assert recall.search(db, "lunch", stores=["other"]) == []

    # re-putting unchanged text embeds nothing; replacing drops the old chunks
    calls.clear()
    assert recall.put(db, "steno", {"doc": "a", "segments": segs}, window=30) == (3, 0)
    assert calls == []
    recall.put(db, "steno", {"doc": "a", "chunks": [{"text": "only this"}]})
    recall.gc(db)
    assert recall.search(db, "grafana", mode="keyword") == []
    assert db.execute("SELECT COUNT(*) FROM vecs").fetchone()[0] == 2

    recall.drop(db, "steno", ["a"])
    assert [h["doc"] for h in recall.search(db, "lunch only this")] == ["b"]
    recall.drop(db, "steno")
    assert db.execute("SELECT COUNT(*) FROM vecs").fetchone()[0] == 0


def test_overlap_takes_in_neighbours_but_keeps_its_own_span():
    segs = [{"start": i * 10, "end": i * 10 + 10, "text": str(i)} for i in range(6)]
    plain = recall.timed_chunks(segs, window=30, overlap=0)
    assert [c["text"] for c in plain] == ["0 1 2", "3 4 5"]
    wide = recall.timed_chunks(segs, window=30, overlap=10)
    assert [c["text"] for c in wide] == ["0 1 2 3", "2 3 4 5"]
    assert [c["meta"] for c in wide] == [c["meta"] for c in plain]


def test_turn_chunks_by_unit(monkeypatch):
    monkeypatch.setattr(recall, "WORDS", 3)
    turns = [{"role": "user", "text": "fix the test"}, {"role": "assistant", "text": "it fails at midnight"},
             {"role": "assistant", "text": "fixed"}, {"role": "user", "text": "thanks"}]
    texts = lambda unit: [(c["text"], c["meta"]["turn"]) for c in recall.turn_chunks(turns, unit)]  # noqa: E731
    assert texts("message") == [("fix the test", 0), ("it fails at", 1), ("midnight", 1), ("fixed", 2),
                                ("thanks", 3)]
    assert texts("exchange") == [("fix the test", 0), ("it fails at", 0), ("midnight fixed", 0), ("thanks", 3)]
    assert texts("window") == [("fix the test", 0), ("it fails at", 1), ("midnight fixed thanks", 1)]


def test_image_chunks_keep_their_store_model(tmp_path, monkeypatch):
    seen = []

    def fake(items, model=recall.MODEL):
        seen.append((model, len(items)))
        if model == recall.VISION_MODEL:  # an image "means" the word in its file; queries are text
            items = [f"x x x x {recall.base64.b64decode(i['image']).decode()}" if isinstance(i, dict) else i
                     for i in items]
        return fake_embed(items)

    monkeypatch.setattr(recall, "embed", fake)
    db = recall.connect(tmp_path / "r.sqlite")
    for name in ("grafana", "terminal"):
        (tmp_path / f"{name}.jpg").write_text(name)
    frames = {"doc": "rec.json", "chunks": [
        {"image": str(tmp_path / "grafana.jpg"), "text": "", "meta": {"start": 0, "end": 8}},
        {"image": str(tmp_path / "terminal.jpg"), "text": "ECONNREFUSED 192.0.2.7", "meta": {"start": 8, "end": 16}}]}
    assert recall.put(db, "frames", frames, model=recall.VISION_MODEL) == (2, 2)
    recall.put(db, "steno", {"doc": "rec.json", "chunks": [{"text": "lunch plans"}]})

    # each store's query is embedded with its own model; the image's meaning finds it
    seen.clear()
    hit = recall.search(db, "grafana", stores=["frames"], mode="vector", n=1)[0]
    assert (hit["chunk"], seen) == ({"start": 0, "end": 8}, [(recall.VISION_MODEL, 1)])
    seen.clear()
    recall.search(db, "lunch", mode="vector")
    assert sorted(m for m, _ in seen) == sorted([recall.MODEL, recall.VISION_MODEL])
    # OCR text is keyword-searchable and comes back whole with the hit
    hit = recall.search(db, "ECONNREFUSED", stores=["frames"], mode="keyword", n=1)[0]
    assert (hit["chunk"]["start"], hit["text"]) == (8, "ECONNREFUSED 192.0.2.7")
    # a later put keeps the store's model; switching models needs a drop first
    recall.put(db, "frames", frames)
    assert recall.model_of(db, "frames") == recall.VISION_MODEL
    with pytest.raises(SystemExit):
        recall.put(db, "frames", frames, model=recall.MODEL)
    recall.drop(db, "frames")
    assert recall.model_of(db, "frames") == recall.MODEL


def test_identical_image_vectors_are_refused(monkeypatch):
    class R:
        def __enter__(self): return self
        def read(self): return b'{"embeddings": [[1, 0], [1, 0]]}'
    monkeypatch.setattr(recall.urllib.request, "urlopen", lambda *a, **k: R())
    monkeypatch.setattr(recall.json, "load", lambda r: recall.json.loads(r.read()))
    with pytest.raises(SystemExit):
        recall.embed([{"image": "a"}, {"image": "b"}], recall.VISION_MODEL)
    assert recall.embed(["a", "b"]).shape == (2, 2)  # identical text vectors are allowed


def test_dedupe_keeps_one_chunk_per_thing_on_screen(tmp_path, monkeypatch):
    """GIVEN frames grafana, grafana again, terminal
    WHEN they're put with dedupe
    THEN the repeat is dropped and the first grafana chunk covers its time too"""
    monkeypatch.setattr(recall, "embed", lambda items, model=recall.MODEL: fake_embed(
        [f"x x x x {recall.base64.b64decode(i['image']).decode()}" if isinstance(i, dict) else i for i in items]))
    db = recall.connect(tmp_path / "r.sqlite")
    for name, word in (("a", "grafana"), ("b", "grafana"), ("c", "terminal")):
        (tmp_path / f"{name}.jpg").write_text(word)
    doc = {"doc": "rec.json", "chunks": [{"image": str(tmp_path / f"{n}.jpg"), "meta": {"start": s, "end": s + 8}}
                                         for n, s in (("a", 0), ("b", 8), ("c", 16))]}
    assert recall.put(db, "frames", doc, model=recall.VISION_MODEL, dedupe=0.97)[0] == 2
    spans = [recall.json.loads(m) for (m,) in db.execute("SELECT meta FROM chunks ORDER BY id")]
    assert spans == [{"start": 0, "end": 16}, {"start": 16, "end": 24}]


def test_trylock_lets_one_holder_in(tmp_path):
    with recall.trylock(tmp_path / "x.lock") as first:
        with recall.trylock(tmp_path / "x.lock") as second:
            assert (first, second) == (True, False)
    with recall.trylock(tmp_path / "x.lock") as again:
        assert again


def _two_machines(tmp_path, monkeypatch):
    monkeypatch.setattr(recall, "embed", lambda t, m=None: fake_embed(t))
    monkeypatch.setenv("RECALL_DIR", str(tmp_path))
    mac, pc = recall.connect(tmp_path / "recall-mac.sqlite"), recall.connect(tmp_path / "own/recall-pc.sqlite")
    return mac, pc


def _copy(src, dst, after=None, epoch=None):
    """What `recall pull` does over ssh: the owner's export into the copy."""
    import io
    out = io.StringIO()
    recall.export(src, out, int(after if after is not None else recall.info(dst, "seq", "0")),
                  epoch or recall.info(dst, "epoch"))
    return recall.receive(dst, iter(out.getvalue().splitlines(keepends=True)))


def test_a_peer_part_is_copied_by_its_changes_and_searched_with_ours(tmp_path, monkeypatch):
    """GIVEN the PC owns a transcript and the Mac its own
    WHEN the Mac copies the PC's part and searches
    THEN it finds both, each named by machine; the next copy brings only changes, drops included;
    no doc sits in both parts"""
    mac, pc = _two_machines(tmp_path, monkeypatch)
    recall.put(mac, "steno", {"doc": "mac/a.json", "chunks": [{"text": "lunch plans"}]})
    recall.put(pc, "steno", {"doc": "pc/b.json", "chunks": [{"text": "the grafana dashboard"}]})
    recall.put(pc, "steno", {"doc": "pc/c.json", "chunks": [{"text": "budget talk"}]})
    copy = recall.connect(tmp_path / "recall-pc.sqlite")
    assert _copy(pc, copy) == 2

    monkeypatch.setattr(recall, "MACHINE", "mac")
    hits = recall.search(recall.parts(), "grafana dashboard lunch", n=2)
    assert {(h["machine"], h["doc"]) for h in hits} == {("pc", "pc/b.json"), ("mac", "mac/a.json")}
    assert recall.search(recall.parts(), "ECONNREFUSED budget", mode="keyword")[0]["machine"] == "pc"

    recall.drop(pc, "steno", ["pc/c.json"])
    recall.put(pc, "steno", {"doc": "pc/b.json", "chunks": [{"text": "the grafana dashboard, again"}]})
    assert _copy(pc, copy) == 2  # one drop, one replace; nothing re-sent
    assert sorted(d for (d,) in copy.execute("SELECT doc FROM docs")) == ["pc/b.json"]
    assert _copy(pc, copy) == 0
    mine = {d for (d,) in mac.execute("SELECT doc FROM docs")}
    assert not mine & {d for (d,) in copy.execute("SELECT doc FROM docs")}


def test_a_rebuilt_peer_part_starts_the_copy_over(tmp_path, monkeypatch):
    mac, pc = _two_machines(tmp_path, monkeypatch)
    recall.put(pc, "steno", {"doc": "old", "chunks": [{"text": "x"}]})
    copy = recall.connect(tmp_path / "recall-pc.sqlite")
    _copy(pc, copy)
    fresh = recall.connect(tmp_path / "own/rebuilt.sqlite")  # the PC deleted its cache and re-put
    recall.put(fresh, "steno", {"doc": "new", "chunks": [{"text": "y"}]})
    assert _copy(fresh, copy) == 1
    assert [d for (d,) in copy.execute("SELECT doc FROM docs")] == ["new"]
    assert recall.info(copy, "epoch") == recall.info(fresh, "epoch")


def test_ocr_reads_only_the_frames_dedupe_kept(tmp_path, monkeypatch):
    """GIVEN three frames, two of the same screen, and an OCR command
    THEN only the two kept frames are read, and their text is keyword-searchable"""
    monkeypatch.setattr(recall, "embed", lambda items, model=recall.MODEL: fake_embed(
        [f"x x x x {recall.base64.b64decode(i['image']).decode()}" if isinstance(i, dict) else i for i in items]))
    db = recall.connect(tmp_path / "r.sqlite")
    for name, word in (("a", "grafana"), ("b", "grafana"), ("c", "terminal")):
        (tmp_path / f"{name}.jpg").write_text(word)
    ocr = tmp_path / "ocr.py"
    ocr.write_text("import json, sys\nopen(sys.argv[1], 'a').write(' '.join(sys.argv[2:]))\n"
                   "print(json.dumps({p: 'ECONNREFUSED ' + p[-5] for p in sys.argv[2:]}))\n")
    doc = {"doc": "rec.json", "chunks": [{"image": str(tmp_path / f"{n}.jpg"), "ocr": f"full/{n}.jpg",
                                          "meta": {"start": s, "end": s + 8}} for n, s in (("a", 0), ("b", 8), ("c", 16))]}
    recall.put(db, "frames", doc, model=recall.VISION_MODEL, dedupe=0.97,
               ocr=[recall.sys.executable, str(ocr), str(tmp_path / "read.txt")])
    assert (tmp_path / "read.txt").read_text() == "full/a.jpg full/c.jpg"
    assert recall.search(db, "ECONNREFUSED c", mode="keyword", n=1)[0]["text"] == "ECONNREFUSED c"


def test_adopt_copies_a_store_without_embedding(tmp_path, monkeypatch):
    monkeypatch.setattr(recall, "embed", lambda t, m=None: fake_embed(t))
    old = recall.connect(tmp_path / "recall.sqlite")
    recall.put(old, "frames", {"doc": "r", "chunks": [{"text": "grafana"}]}, model=recall.VISION_MODEL)
    recall.put(old, "steno", {"doc": "s", "chunks": [{"text": "lunch"}]})
    monkeypatch.setattr(recall, "embed", None)  # adopting must not embed
    new = recall.connect(tmp_path / "recall-mac.sqlite")
    assert recall.adopt(new, tmp_path / "recall.sqlite", "frames") == 1
    assert recall.model_of(new, "frames") == recall.VISION_MODEL
    assert [d for (d,) in new.execute("SELECT doc FROM changes")] == ["r"]  # peers will get it
    assert recall.search(new, "grafana", mode="keyword")[0]["doc"] == "r"


def test_ollama_host_is_read_as_ollama_reads_it():
    assert recall._ollama("0.0.0.0") == "http://127.0.0.1:11434"
    assert recall._ollama("http://pc:8080") == "http://pc:8080"
    assert recall._ollama("127.0.0.1") == "http://127.0.0.1:11434"


def _notes(tmp_path, monkeypatch, docs, store="sessions"):
    """A db of chunk docs: {doc: (meta, [(text, turn)])}."""
    monkeypatch.setattr(recall, "embed", lambda t, m=None: fake_embed(t))
    db = recall.connect(tmp_path / "r.sqlite")
    for doc, (meta, chunks) in docs.items():
        recall.put(db, store, {"doc": doc, "meta": meta,
                               "chunks": [{"text": t, "meta": {"turn": n}} for t, n in chunks]})
    return db


def test_keyword_search_takes_phrases_boolean_and_prefix(tmp_path, monkeypatch):
    """GIVEN four chunks about retention
    WHEN keyword search is given a phrase, AND, NOT and a prefix
    THEN each does what it says, and a plain query is still the OR of its words"""
    db = _notes(tmp_path, monkeypatch, {
        "a": ({}, [("keep logs for seven days", 0)]),
        "b": ({}, [("seven weeks of retention days", 0)]),
        "c": ({}, [("retention policy for seven days", 0)]),
        "d": ({}, [("retention is forever", 0)])})
    docs = lambda q: sorted(h["doc"] for h in recall.search(db, q, mode="keyword"))  # noqa: E731
    assert docs('"seven days"') == ["a", "c"]
    assert docs('"seven days" AND retention') == ["c"]
    assert docs("retention NOT forever") == ["b", "c"]
    assert docs("retent*") == ["b", "c", "d"]
    assert docs("seven days") == ["a", "b", "c"]
    assert docs("seven AND days OR forever") == ["a", "b", "c", "d"]  # AND binds tighter than OR
    assert docs("seven and not forever") == ["a", "b", "c", "d"]  # lowercase is plain words
    assert docs('"seven days" retention') == ["a", "b", "c", "d"]  # no operator between: OR, as plain


def test_a_stray_quote_or_operator_cannot_break_keyword_search(tmp_path, monkeypatch):
    """GIVEN malformed queries (unbalanced quote, dangling or doubled operators, FTS punctuation)
    WHEN they are searched
    THEN none raises, and the words in them still find the chunk"""
    import random
    db = _notes(tmp_path, monkeypatch, {"a": ({}, [("seven days of retention", 0)])})
    for q, found in [('"unclosed retention', True), ("NOT retention", True), ("retention AND", True),
                     ("seven AND NOT forever", True), ('"" AND retention', True), ("col:retention", True),
                     ("(retention", True), ("retention -days", True), ("seven OR OR days", True),
                     ('"seven days" OR', True), ("*", False), ('"', False), ("AND", False)]:
        assert bool(recall.search(db, q, mode="keyword")) is found, q
    rng = random.Random(7)
    parts = ['"', "AND", "OR", "NOT", "*", "seven", "days", "(", ")", ":", "-", "retention", '""', "^", "NEAR"]
    for _ in range(300):
        recall.search(db, " ".join(rng.choices(parts, k=rng.randint(1, 8))), mode="keyword")


def test_date_filters_cut_before_the_top_n(tmp_path, monkeypatch):
    """GIVEN five old chats that match "grafana" strongly, two newer that match it weakly, one with no date
    WHEN -n 2 searches since a date
    THEN the two newer come back (not an empty page after a cut), in every mode"""
    from datetime import datetime, timedelta, timezone
    ago = lambda d: (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # noqa: E731
    docs = {f"old{i}": ({"started": "2026-09-1%dT10:00:00.000Z" % i}, [("grafana grafana grafana", 0)])
            for i in range(5)}
    docs |= {"new1": ({"started": "2026-10-01T00:30:00.000Z"}, [("one grafana among many other words here", 0)]),
             "new2": ({"started": "2026-10-20T10:00:00.000Z"}, [("another grafana among many other words", 0)]),
             "undated": ({}, [("grafana grafana grafana", 0)]),
             "rec": ({"recorded": "2026-10-05T09:00:00"}, [("a recording about grafana and other words", 0)]),
             "recent": ({"started": ago(3)}, [("grafana yesterday and other words", 0)]),
             "month": ({"started": ago(30)}, [("grafana last month and other words", 0)])}
    db = _notes(tmp_path, monkeypatch, docs)
    for mode in ("keyword", "vector", "hybrid"):
        got = lambda **kw: {h["doc"] for h in recall.search(db, "grafana", n=2, mode=mode, **kw)}  # noqa: E731
        assert len(got()) == 2
        assert got(since="2026-10-01", until="2026-10-31") <= {"new1", "new2", "rec"}, mode
        assert len(got(since="2026-10-01", until="2026-10-31")) == 2, mode
        assert got(since="2026-10-02", until="2026-10-20") == {"new2", "rec"}, mode  # a date's whole day counts
        assert got(until="2026-09-12") <= {"old0", "old1", "old2"}, mode
        assert got(since="7d") == {"recent"}, mode
        assert got(since="2w") == {"recent"} and len(got(since="5w", until="2w")) == 1, mode
    assert recall.search(db, "grafana", n=20, since="1970-01-01") and "undated" not in {
        h["doc"] for h in recall.search(db, "grafana", n=20, since="1970-01-01")}
    with pytest.raises(SystemExit):
        recall.search(db, "grafana", since="last tuesday")


def test_machine_filter_names_a_part_by_alias_or_hostname(tmp_path, monkeypatch):
    """GIVEN a Mac part and a PC part that both match
    WHEN searching --machine pc, mac or a hostname
    THEN only that machine's docs come back, even with -n 1; an unknown machine is an error"""
    monkeypatch.setattr(recall, "embed", lambda t, m=None: fake_embed(t))
    monkeypatch.setattr(recall, "MACHINES", {"mac": "my-mac", "pc": "my-pc"})
    mac, pc = recall.connect(tmp_path / "m.sqlite"), recall.connect(tmp_path / "p.sqlite")
    recall.put(mac, "sessions", {"doc": "m", "chunks": [{"text": "grafana grafana grafana"}]})
    recall.put(pc, "sessions", {"doc": "p", "chunks": [{"text": "grafana and some other words"}]})
    dbs = [("my-mac", mac), ("my-pc", pc)]
    for mode in ("keyword", "vector"):
        docs = lambda machine: [h["doc"] for h in recall.search(dbs, "grafana", n=1, mode=mode, machine=machine)]  # noqa: E731
        assert docs(None) == ["m"]
        assert (docs("pc"), docs("my-pc"), docs("mac"), docs("my-mac")) == (
            ["p"], ["p"], ["m"], ["m"])
    with pytest.raises(SystemExit):
        recall.search(dbs, "grafana", machine="laptop")


def test_sessions_return_the_best_and_latest_passage_unless_told_otherwise(tmp_path, monkeypatch):
    """GIVEN one chat that proposed sqlite at turn 0, mentioned the cache at turn 5, and moved it to redis at turn 9
    WHEN searched with no --per-doc, then with 1 and 3; and the same chunks in another store
    THEN sessions give the best and the latest (turn 9, not the better-scoring turn 5); 1 is the best alone, 3 adds
    the rest; another store gives its best alone until asked for 2; -n still counts docs"""
    chat = {"chat": ({}, [("sqlite cache", 0), ("sqlite cache note and a few other words", 5),
                          ("reversed after the load test: the cache moves to redis instead of sqlite files", 9)]),
            "other": ({}, [("sqlite sqlite sqlite cache and an unrelated tail of words", 0)])}
    turns = lambda db, **kw: [h["chunk"]["turn"] for h in recall.search(  # noqa: E731
        db, "sqlite cache", mode="keyword", **kw) if h["doc"] == "chat"]
    db = _notes(tmp_path, monkeypatch, chat)
    assert turns(db) == [0, 9]
    assert turns(db, per_doc=1) == [0]
    assert turns(db, per_doc=3) == [0, 9, 5]
    assert len(recall.search(db, "sqlite cache", mode="keyword", n=1, per_doc=3)) == 3  # -n counts chats
    steno = _notes(tmp_path / "s", monkeypatch, chat, store="steno")
    assert turns(steno) == [0]
    assert turns(steno, per_doc=2) == [0, 9]


def test_the_search_command_takes_the_filters(tmp_path, monkeypatch, capsys):
    """GIVEN a Mac part holding two dated chats
    WHEN `recall search` runs with --since, --machine, --per-doc and --json, then without --json
    THEN the filters apply, hits are JSON with their turn, and a text line names the turn"""
    monkeypatch.setattr(recall, "embed", lambda t, m=None: fake_embed(t))
    monkeypatch.setattr(recall, "MACHINE", "my-mac")
    monkeypatch.setattr(recall, "MACHINES", {"mac": "my-mac", "pc": "my-pc"})
    monkeypatch.setenv("RECALL_DIR", str(tmp_path))
    monkeypatch.setenv("RECALL_STATE", str(tmp_path / "state"))
    db = recall.connect()
    for doc, started in (("old", "2026-09-01T00:00:00Z"), ("new", "2026-10-09T00:00:00Z")):
        recall.put(db, "sessions", {"doc": doc, "meta": {"started": started},
                                    "chunks": [{"text": "seven days retention", "meta": {"turn": 4}},
                                               {"text": "retention later", "meta": {"turn": 8}}]})
    run = lambda *a: (recall.main(["search", *a]), capsys.readouterr().out)[1]  # noqa: E731
    hits = recall.json.loads(run('"seven days" AND retention', "--mode", "keyword", "--since", "2026-10-01",
                                 "--machine", "mac", "--per-doc", "2", "--json"))
    assert [(h["doc"], h["chunk"]["turn"]) for h in hits] == [("new", 4)]  # the phrase is only in turn 4
    with pytest.raises(SystemExit):  # the PC's part was never pulled here
        run("retention", "--mode", "keyword", "--machine", "pc")
    assert " turn 4" in run('"seven days"', "--mode", "keyword", "--until", "2026-09-30")
    both = recall.json.loads(run("retention", "--mode", "keyword", "--since", "2026-10-01", "--json"))
    assert sorted(h["chunk"]["turn"] for h in both) == [4, 8]  # sessions give two passages with no --per-doc
    one = recall.json.loads(run("retention", "--mode", "keyword", "--since", "2026-10-01", "--per-doc", "1", "--json"))
    assert len(one) == 1
