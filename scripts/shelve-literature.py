#!/usr/bin/env python3
"""取った論文の PDF を、 1 頁目を確かめてから文献の置き場 (と共有フォルダ) に名を付けて置き、 一覧の README を書く。--selftest 内蔵。

いつ使うか
----------
fetch-literature.py で取った PDF (番号だけの名) を、 安全の検査の後に置き場へ移すとき。 手で置くと、 次が抜ける:
検査していない file を置く / 取った後に中身が変わった file を置く / 別の論文を引いたノートの名を書く / 同じ名の写しを黙って上書きする。

使い方
------
  shelve-literature.py inspect DIR            1 頁目の字・版の押印・頁数・PDF の属性の題を 1 本ずつ出す
  shelve-literature.py place --from DIR --names names.tsv --scan-log scan.txt --refs <repo の置き場>
                             [--share <共有フォルダの中の dir> --title '<README の題>'] [--notes-root DIR] [--index <表の設定>] [--apply]

names.tsv = 1 行 1 本、 tab で区切る: 取ったときの番号 (2101.00001v2・hep-th/0001001v1)、 置く名 (拡張子なし)、 使ったノート (--notes-root からの path。 空でもよい)。
--apply が無ければ、 することを並べて終わる (何も置かない)。 置く前に全部を確かめ、 1 つでも合わなければ 1 本も置かない:
  - DIR/fetch-manifest.json の sha256 と file の sha256 が同じ
  - --scan-log (downloaded-file-scan.py の出力、 何本でも) に、 その sha256 の「判定 = 要確認なし」 の行がある
  - 置く先に同じ名があれば中身が同じ (違えば止まる。 同じなら置き直さない)
  - --notes-root を付けたら、 使ったノートがそこに在り、 その論文の番号 (版を除く) が書いてある
--index を付けると、 置いた後に論文の表を直す (literature-tables.py update) = 置いた物がその場で、 どの機械からも引ける (環境変数 LITERATURE_TABLES_CONFIG でも渡せる)。
共有フォルダの README.md は、 無ければ作り、 この道具が作った形 (表と「取り込みの検査の記録」 の節) なら行を足す。 別の形なら足さずに止まる。

⚠️ 確かめるのは人か agent = inspect の題と著者を、 頼んだ論文と照らす。 PDF の属性の題 (meta) は当てにしない: 原稿の雛形に残った
   別の論文の題が出ることがある (実測)。 版の押印は、 古い論文や雑誌の版面では無いことがある = 無くても誤りではない。
⚠️ 取得の許可は取らない = 取ってよいかは、 使う人の決まりに従う。 公開の repo に論文の PDF を置かない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

HEAD = "| file basename | 番号と版 | 頁数 | 使ったノート | 出典 | sha256 の頭 |\n|---|---|---|---|---|---|\n"
SCAN_HEAD = "\n## 取り込みの検査の記録\n"
CLEAN = "判定 = 要確認なし"


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def page_count(path):
    try:
        import fitz
    except ImportError:
        return None
    with fitz.open(path) as d:
        return len(d)


def bare_id(item):
    return re.sub(r"v\d+$", "", item)


def read_names(path):
    rows = []
    for n, line in enumerate(pathlib.Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if len(cells) < 2 or "/" in cells[1]:
            raise SystemExit(f"{path}:{n}: 「番号 <tab> 置く名 [<tab> ノート]」 の形でない (置く名に / は使えない)")
        rows.append((cells[0].strip(), cells[1].strip(), cells[2].strip() if len(cells) > 2 else ""))
    return rows


def plan(src, names, scan_text, refs, share=None, notes_root=None):
    """(置く本の一覧, 合わない所の一覧)。 file は読むだけ。"""
    src = pathlib.Path(src)
    man = {r["item"]: r for r in json.loads((src / "fetch-manifest.json").read_text(encoding="utf-8"))}
    lines = [re.sub(r"^\s*記録: ", "", ln) for ln in scan_text.splitlines() if "安全検査" in ln]
    jobs, bad = [], []
    for item, name, note in names:
        rec = man.get(item)
        if not rec or not rec.get("ok"):
            bad.append(f"{item}: fetch-manifest.json に、 取れた記録が無い")
            continue
        f = src / rec["name"]
        h = sha256(f) if f.exists() else None
        if h != rec["sha256"]:
            bad.append(f"{item}: {f.name} が取ったときの中身と違う (か、 無い)")
            continue
        scan = [ln for ln in lines if h[:12] in ln]
        if not any(CLEAN in ln for ln in scan):
            bad.append(f"{item}: 検査の記録に「{CLEAN}」 の行が無い")
            continue
        for d in [d for d in (refs, share) if d]:
            dst = pathlib.Path(d) / (name + ".pdf")
            if dst.exists() and sha256(dst) != h:
                bad.append(f"{item}: {dst} に中身の違う同じ名の file が在る")
        if notes_root and note:
            p = pathlib.Path(notes_root) / note
            if not p.is_file():
                bad.append(f"{item}: 使ったノート {note} が無い")
            elif bare_id(item) not in p.read_text(encoding="utf-8"):
                bad.append(f"{item}: {note} に番号 {bare_id(item)} が書いてない (別のノートの出典ではないか)")
        jobs.append({"item": item, "name": name, "note": note, "src": f, "sha": h, "scan": scan[-1]})
    return jobs, bad


def readme_text(old, title, jobs):
    """README の新しい全文。 old が別の形なら None。"""
    rows = "".join(f"| {j['name']} | arXiv {j['item']} | {j['pages'] or '?'} | {j['note']} | https://arxiv.org/abs/{j['item']} | {j['sha'][:12]} |\n"
                   for j in jobs)
    scans = "".join(j["scan"] + "\n" for j in jobs)
    if old is None:
        return (f"# {title}\n\nrepo の文献の置き場と同じ名・同じ中身 (sha256 を照らした)。\n\n" + HEAD + rows + SCAN_HEAD +
                "\n検査は取った時の名 (番号と版だけの名) で行った。 中身は上の sha256 の頭で対応する。\n\n```\n" + scans + "```\n")
    if old.count(SCAN_HEAD) != 1 or not old.endswith("```\n") or HEAD not in old:
        return None
    table, scan = old.split(SCAN_HEAD)
    return table.rstrip("\n") + "\n" + rows + SCAN_HEAD + scan[:-4] + scans + "```\n"


def place(jobs, refs, share=None, title="文献の写し"):
    done = {"refs": 0, "share": 0}
    fresh = []
    for j in jobs:
        for key, d in (("refs", refs), ("share", share)):
            if not d:
                continue
            dst = pathlib.Path(d) / (j["name"] + ".pdf")
            if dst.exists():
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(j["src"], dst)
            if sha256(dst) != j["sha"]:
                raise SystemExit(f"{dst}: 写した後の sha256 が違う")
            done[key] += 1
            if key == "share":
                fresh.append(j)
    if fresh:
        readme = pathlib.Path(share) / "README.md"
        readme.write_text(readme_text(readme.read_text(encoding="utf-8") if readme.exists() else None, title, fresh), encoding="utf-8")
    return done


# the arXiv stamp on page 1: "arXiv:2101.00001v2 [hep-th] 1 Jan 2021"; old-style numbers carry no class in brackets
STAMP = re.compile(r"arXiv:\S+\s*(?:\[[^\]]*\]\s*)?\d+ \w+ \d{4}")


def inspect(target):
    import fitz
    p = pathlib.Path(target)
    for f in sorted(p.glob("*.pdf")) if p.is_dir() else [p]:
        with fitz.open(f) as d:
            stamp = STAMP.search(d[0].get_text())
            lines = ["".join(s["text"] for s in ln["spans"]).strip() for b in d[0].get_text("dict")["blocks"] for ln in b.get("lines", [])]
            lines = [x for x in lines if x and not x.startswith("arXiv:")]
            print(f"## {f.name}  {len(d)} 頁 / 押印 {stamp.group(0) if stamp else 'なし'} / 属性の題 (当てにしない): {(d.metadata.get('title') or '')[:80]}")
            print("   " + " | ".join(lines[:9])[:330])


def reindex(config, engine=None):
    """Let the tables of papers take in what was just placed. A failure is told, never raised: the files are in place."""
    engine = engine or pathlib.Path(__file__).resolve().with_name("literature-tables.py")
    r = subprocess.run([sys.executable, str(engine), "--config", str(config), "update", "--cloud", "0"], capture_output=True, text=True)
    line = ((r.stdout if r.returncode == 0 else r.stderr).strip().splitlines() or ["(出力なし)"])[-1]
    ok = r.returncode == 0 and "another run" not in line
    print(("論文の表を直した: " if ok else "⚠️ 論文の表にまだ載っていない (次に直したときに載る): ") + line)
    return ok


def selftest():
    import tempfile
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("ok  " if cond else "NG  ") + name)

    with tempfile.TemporaryDirectory() as t:
        t = pathlib.Path(t)
        src, refs, share, notes = t / "dl", t / "refs", t / "share", t / "notes"
        for d in (src, refs, notes):
            d.mkdir()
        items = {"2101.00001v2": b"%PDF one", "hep-th/0001001v1": b"%PDF two", "2101.00003v1": b"%PDF three"}
        man, scan = [], ""
        for it, body in items.items():
            name = it.replace("/", "-") + ".pdf"
            (src / name).write_bytes(body)
            h = hashlib.sha256(body).hexdigest()
            man.append({"item": it, "name": name, "sha256": h, "ok": True})
            scan += f"  記録: 安全検査: {name} (sha256 {h[:12]}) / {CLEAN}\n"
        (src / "fetch-manifest.json").write_text(json.dumps(man))
        (notes / "a.md").write_text("see arXiv:2101.00001 and hep-th/0001001")
        two = [("2101.00001v2", "Doe-Topic_2101.00001v2", "a.md"), ("hep-th/0001001v1", "Roe-Topic_hep-th-0001001v1", "a.md")]
        jobs, bad = plan(src, two, scan, refs, share, notes)
        check("合っていれば、 合わない所は 0", not bad and len(jobs) == 2)
        for j in jobs:
            j["pages"] = 4
        check("2 か所に置く", place(jobs, refs, share, "題") == {"refs": 2, "share": 2})
        r = (share / "README.md").read_text()
        check("README に表と検査の記録", r.count("| arXiv ") == 2 and r.count("安全検査: ") == 2 and "abs/hep-th/0001001v1" in r)
        check("もう一度置いても増えない", place(jobs, refs, share, "題") == {"refs": 0, "share": 0} and (share / "README.md").read_text() == r)
        jobs3, bad3 = plan(src, [("2101.00003v1", "Poe-Topic_2101.00003v1", "")], scan, refs, share, notes)
        jobs3[0]["pages"] = None
        place(jobs3, refs, share, "題")
        r = (share / "README.md").read_text()
        check("後から足しても、 表と記録が 1 つずつ", not bad3 and r.count("| arXiv ") == 3 and r.count("安全検査: ") == 3 and r.count(HEAD) == 1 and r.count(SCAN_HEAD) == 1)
        # 歯: 1 つずつ壊すと、 それぞれ止まる
        check("番号の無いノートを使ったと書けば止まる", any("書いてない" in b for b in plan(src, [("2101.00003v1", "x", "a.md")], scan, refs, None, notes)[1]))
        check("検査の記録が無ければ止まる", any("検査の記録" in b for b in plan(src, two, "", refs)[1]))
        check("要確認の記録では止まる", any("検査の記録" in b for b in plan(src, two, scan.replace(CLEAN, "判定 = 要確認"), refs)[1]))
        (refs / "Doe-Topic_2101.00001v2.pdf").write_bytes(b"other")
        check("中身の違う同じ名が在れば止まる", any("中身の違う" in b for b in plan(src, two, scan, refs)[1]))
        (src / "2101.00001v2.pdf").write_bytes(b"%PDF changed")
        check("取った後に変わった file は止まる", any("中身と違う" in b for b in plan(src, two, scan, refs)[1]))
        check("記録に無い番号は止まる", any("記録が無い" in b for b in plan(src, [("2101.99999v1", "x", "")], scan, refs)[1]))
        check("別の形の README には足さない", readme_text("# 手で書いた一覧\n", "題", jobs) is None)
        (t / "engine.py").write_text("import sys; print(' '.join(sys.argv[1:])); sys.exit(sys.argv[2] == 'bad')", encoding="utf-8")
        check("置いた後に表を直し、 失敗しても落ちない", reindex("c.json", t / "engine.py") and not reindex("bad", t / "engine.py"))
    for text, want in (("x\narXiv:2101.00001v2  [hep-th]  1 Jan 2021\ny", True), ("arXiv:hep-th/0001001v4  1 May 1999", True),
                       ("see arXiv:2101.00001 and the 12 papers", False), ("arXiv:hep-th/0001001 (published 1999)", False)):
        check(f"版の押印を読む・本文の番号は押印と読まない: {text.strip()[:36]!r}", bool(STAMP.search(text)) == want)
    print("selftest: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    a1 = sub.add_parser("inspect")
    a1.add_argument("target")
    a2 = sub.add_parser("place")
    a2.add_argument("--from", dest="src", required=True)
    a2.add_argument("--names", required=True)
    a2.add_argument("--scan-log", nargs="+", required=True)
    a2.add_argument("--refs", required=True)
    a2.add_argument("--share")
    a2.add_argument("--title", default="文献の写し")
    a2.add_argument("--notes-root")
    a2.add_argument("--index", default=os.environ.get("LITERATURE_TABLES_CONFIG"))
    a2.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.cmd == "inspect":
        inspect(a.target)
        return 0
    if a.cmd != "place":
        ap.error("inspect か place を付ける")
    scan = "\n".join(pathlib.Path(p).read_text(encoding="utf-8") for p in a.scan_log)
    jobs, bad = plan(a.src, read_names(a.names), scan, a.refs, a.share, a.notes_root)
    for j in jobs:
        j["pages"] = page_count(j["src"])
    readme = pathlib.Path(a.share) / "README.md" if a.share else None
    if readme and readme.exists() and readme_text(readme.read_text(encoding="utf-8"), a.title, jobs) is None:
        bad.append(f"{readme}: この道具の作った形でない (表を手で足す)")
    for j in jobs:
        print(f"{j['item']:<20} → {j['name']}.pdf  ({j['pages'] or '?'} 頁、 {j['sha'][:12]})" + (f"  使った所 = {j['note']}" if j["note"] else ""))
    if bad:
        print("⚠️ 合わない所が在るので、 1 本も置かない:\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    if not a.apply:
        print(f"{len(jobs)} 本を置ける (--apply を付けると置く)")
        return 0
    done = place(jobs, a.refs, a.share, a.title)
    print(f"置いた: {a.refs} に {done['refs']} 本" + (f"、 {a.share} に {done['share']} 本" if a.share else "") + f" (もう在ったものは数えない、 全部で {len(jobs)} 本)")
    if a.index:
        reindex(a.index)
    return 0


if __name__ == "__main__":
    sys.exit(main())
