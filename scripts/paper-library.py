#!/usr/bin/env python3
"""paper-library.py — Tables of the published papers and books that are on one's machines: what each is, which file is a copy of it, and where the files are. Every machine and repository asks the same tables. --selftest.

Why: an index inside one machine answers nothing elsewhere, and a list of files to keep out always has holes. Here a file
enters only if a mark of publication is in the file itself (arXiv's stamp; a printed DOI; journal, volume, page and year; an
ISBN) and the work that this mark names has the title and an author that page 1 shows. So the tables can sit in a repository.

    paper-library.py --config C judge FILE ...          what the tool sees in a file (nothing is written)
    paper-library.py --config C seed --list F ...       first filling from a list of files (path, tab, number to try)
    paper-library.py --config C search WORD ...         every word, any order; a year matches one year either side; --open, --path
    paper-library.py --config C verify                  the rules that hold before every commit

Tables (tab-separated, sorted by key, one line per fact; `-` is an empty field):
    works.tsv    key ids year authors title venue kind src     one line per work; key = arXiv:, doi:, isbn:, inspire:, else x:
    copies.tsv   fp work ver pages text marks how when         one line per content (fp = 16 digits of Dropbox's content_hash)
    places/<store>.tsv   path fp                               a store is a place that looks the same from every machine
    machines/<id>.tsv    a header, then path fp                places that only this machine has
    gone.tsv, missed.tsv, counts.tsv                           last copies lost; works once called missing; the balance
    search.py, 目録/<year>.md                                  written from the tables, for places without this tool
What is not a work is not named anywhere: only counted. Sent out: numbers, journal, volume, page. The word lists, the folders
and the owner's choices are in the configuration; the tables and this file hold none of them.

Judging a file, in this order: (1) the form of a letter, an application, slides or a figure: never entered by the machine,
even if it carries a mark (a report on a paper prints that paper's DOI); (2) the stamp; (3) a printed DOI; (4) journal, volume,
page and year on pages 1-2; (5) an ISBN. Then title and author must be on the pages. Anything else is undecided and waits for
somebody to look at the page.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import hashlib
import html
import json
import os
import re
import site
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.request

# >>> search (this part is also written out as search.py, beside the tables; standard library only)
DATALESS = 0x40000000


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").casefold()
    s = unicodedata.normalize("NFC", "".join(c for c in s if not unicodedata.combining(c)))
    return re.sub(r"[\s\-_‐-―,.;:'’“”\"()\[\]【】/+]+", " ", s).strip()


def table(path):
    """The rows of one table as dictionaries; lines that begin with '#' are skipped."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = [x for x in f.read().split("\n") if x and not x.startswith("#")]
    except OSError:
        return []
    names = lines[0].split("\t") if lines else []
    return [{k: "" if v == "-" else v for k, v in zip(names, x.split("\t"))} for x in lines[1:]]


def machine_id():
    """The same machine always gives the same id, and it is computed each time: a home folder copied to a new machine does not carry it."""
    if os.environ.get("PAPER_LIBRARY_MACHINE"):
        return os.environ["PAPER_LIBRARY_MACHINE"]
    try:
        t = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True, check=False).stdout
        t = re.search(r'"IOPlatformUUID" = "([^"]+)"', t).group(1)
    except (OSError, AttributeError):
        try:
            with open("/etc/machine-id", encoding="utf-8") as f:
                t = f.read().strip()
        except OSError:
            t = "unknown " + os.uname().nodename
    return "m-" + hashlib.sha256(t.encode()).hexdigest()[:8]


class Library:
    def __init__(self, folder, home=None):
        self.dir, self.home = folder, home or os.path.expanduser("~")
        self.works = {w["key"]: dict(w, copies=[]) for w in table(os.path.join(folder, "works.tsv"))}
        self.counts = table(os.path.join(folder, "counts.tsv"))
        here, at, self.seen = machine_id(), {}, ""
        beside = os.path.dirname(os.path.abspath(folder))
        try:
            with open(os.path.join(folder, "machines", here + ".tsv"), encoding="utf-8") as f:
                m = re.search(r"\trepos=([^\t\n]+)", f.readline())
            beside = os.path.join(self.home, m.group(1)) if m else beside
        except OSError:
            pass
        for p in sorted(glob.glob(os.path.join(folder, "places", "*.tsv"))):
            store = os.path.basename(p)[:-4]
            root = os.path.join(self.home, "Dropbox") if store == "dropbox" else os.path.join(beside, store.split(".", 1)[1])
            say = "Dropbox の " if store == "dropbox" else f"repo {store.split('.', 1)[1]} の "
            for r in table(p):
                at.setdefault(r["fp"], []).append((say + r["path"], os.path.join(root, r["path"])))
        for p in sorted(glob.glob(os.path.join(folder, "machines", "*.tsv"))):
            with open(p, encoding="utf-8") as f:
                h = dict(x.split("=", 1) for x in f.readline()[1:].rstrip("\n").strip().split("\t") if "=" in x)
            self.seen = max(self.seen, h.get("seen", ""))
            for r in table(p):
                mine = h.get("id") == here
                at.setdefault(r["fp"], []).append((f"{h.get('name', '?')} の {r['path']}" + ("" if mine else f" ({h.get('seen', '')[5:].replace('-', '/')} に見た)"), os.path.join(self.home, r["path"]) if mine else None))
        for c in table(os.path.join(folder, "copies.tsv")):
            if c["work"] in self.works:
                self.works[c["work"]]["copies"].append(dict(c, at=at.get(c["fp"], [])))
        for w in self.works.values():
            names = " ".join(os.path.basename(s) for c in w["copies"] for s, _ in c["at"])
            w["find"] = " " + fold(" ".join([w["title"], w["authors"], w["year"], w["venue"], w["ids"], names])) + " " + w["ids"].lower()

    def find(self, query):
        q = " ".join(query)
        number = re.search(r"\d{4}\.\d{4,5}|10\.\d{4}|[a-z-]+/\d{7}", q)
        words = [re.sub(r"^(arxiv|doi|isbn):", "", x.lower()) for x in q.split()] if number else fold(q).split()

        def ok(w, x):
            if x in w["find"]:
                return True
            return bool(re.fullmatch(r"(?:1[89]|20)\d\d", x)) and w["year"].isdigit() and abs(int(w["year"]) - int(x)) <= 1
        hit = [w for w in self.works.values() if words and all(ok(w, x) for x in words)]
        first = lambda w: fold(w["authors"].split(",")[0].split(";")[0])  # noqa: E731
        return sorted(hit, key=lambda w: (-(first(w) in words or first(w).split(" ")[-1] in words) - (w["year"] in words), -len(w["copies"]), w["key"]))


def on_disk(path):
    """'' if the file is not there, else 'disk' or 'cloud'."""
    try:
        return "cloud" if getattr(os.lstat(path), "st_flags", 0) & DATALESS else "disk"
    except (OSError, TypeError):
        return ""


def order(c, marked):
    v = re.search(r"v(\d+)", c["ver"])
    best = min((("disk", "cloud", "").index(on_disk(p)) for _, p in c["at"]), default=3)
    return (c["ver"].startswith("part"), 0 if c["ver"] == "published" else 1 if v else 2, -int(v.group(1)) if v else 0, c["text"] == "i", best, (int(c["marks"] or 0) > 0) != marked)


def show(w, out=print):
    who = [a.split(",")[0].strip() for a in w["authors"].split("; ") if a and a != "et al."]
    out(f"■ {'・'.join(who[:3])}{' ほか' if len(who) > 3 else ''} {w['year']}「{w['title'][:140]}」 {w['venue']}")
    out(f"   {w['ids'] or '番号なし'}" + ("" if w["copies"] else " / 写しは残っていない"))
    lead = "→ 開く "
    for c in sorted(w["copies"], key=lambda c: order(c, True)):
        what = {"published": "出版版", "?": "版は未判定", "part": "切れ端"}.get(c["ver"], c["ver"])
        for n, (say, path) in enumerate(c["at"][:4]):
            state = {"disk": "この機械に実体", "cloud": "この機械ではクラウドだけ", "": "この機械では同期待ちか、 取り込んでいない"}[on_disk(path)] if path else "この機械からは開けない"
            facts = "・".join(x for x in (f"{c['pages']} 頁" if c["pages"] and not n else "", "画像だけ" if c["text"] == "i" and not n else "", f"書き込み {c['marks']}" if c["marks"] not in ("", "0") and not n else "", state) if x)
            out(f"   {lead}{what if not n else '同じ中身'}: {say} [{facts}]")
            lead = "       "
        if len(c["at"]) > 4:
            out(f"       同じ中身がほかに {len(c['at']) - 4} か所")
        if not c["at"]:
            out(f"   {lead}{what}: 置き場が今は無い [{c['pages']} 頁]")
            lead = "       "


def answer(lib, query, n=6, opened=False, path=False, out=print):
    hit = lib.find(query)
    if path:
        found = [p for w in hit[:n] for c in sorted(w["copies"], key=lambda c: order(c, False))[:1] for _, p in c["at"] if on_disk(p)][:n]
        for p in found:
            out(p)
        return 0 if found else 1
    day = lib.seen[5:].replace("-", "/")
    if not hit:
        lit, shut = (sum(int(r.get(k) or 0) for r in lib.counts) for k in ("undecided-lit", "closed-by-name"))
        out(f"表では出ない ({' '.join(query)}、 表は {day})。 文献らしい所の未判定 {lit} 個・名で外した {shut} 個は見ていない = 「手元に無い」 とは言えない。 著者と年 / 題の語 2〜3 語 / 番号 で 1 回ずつ引く")
        return 1
    out(f"手元の論文 {len(hit)} 件 (表は {day})")
    for w in hit[:n]:
        show(w, out)
    if len(hit) > n:
        out(f"   ほか {len(hit) - n} 件 (-n で増やす)")
    if opened:
        for c in sorted(hit[0]["copies"], key=lambda c: order(c, True)):
            p = next((p for _, p in c["at"] if on_disk(p)), None)
            if p:
                subprocess.run(["open", p], check=False)
                break
    return 0


def search_main(argv, folder):
    ap = argparse.ArgumentParser(description="Search the tables of papers and books. Every word must match, in any order.")
    ap.add_argument("query", nargs="+")
    ap.add_argument("-n", type=int, default=6)
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--path", action="store_true")
    a = ap.parse_args(argv)
    return answer(Library(folder), a.query, a.n, a.open, a.path)
# <<< search


# ---------------------------------------------------------------- configuration

class Config:
    def __init__(self, d):
        self.d = d
        self.home = os.path.expanduser("~")
        p = lambda k, v="": os.path.expanduser(d.get(k) or v) or None  # noqa: E731
        self.library, self.mirror = p("library"), p("library_mirror")
        self.state = p("library_state", "~/.local/share/paper-library")
        rx = lambda v, f=re.I: re.compile(v, f) if v else None  # noqa: E731
        n = d.get("name_out", {})
        self.any, self.dirs, self.files, self.joined = rx(n.get("any")), rx(n.get("dirs")), rx(n.get("files")), rx(n.get("joined"), 0)
        self.page, self.letter = rx(d.get("page_out")), rx(d.get("letter_out"), re.M | re.I)
        self.lit = rx(d.get("literature_dirs"))
        self.skip = rx(d.get("skip_dirs"))
        self.roots = [os.path.expanduser(r) for r in d.get("roots", [])]
        self.numbered = [os.path.expanduser(r) for r in d.get("numbered_roots", [])]
        self.old_year = int(d.get("unmarked_before", 1995))
        self.name = d.get("machine_name") or re.sub(r"\.local$", "", os.uname().nodename)

    def out(self, path):
        """A word of the wall in the folders or the file name (path relative to its store)."""
        p = nfc(path)
        if self.joined and self.joined.search(p):
            return True
        q = p.replace("_", " ")
        d, b = os.path.dirname(q), os.path.basename(q)
        return bool((self.any and self.any.search(q)) or (self.dirs and self.dirs.search(d)) or (self.files and self.files.search(b)))


# ---------------------------------------------------------------- marks

OLD = r"(?:hep-(?:th|ph|ex|lat)|gr-qc|astro-ph|quant-ph|cond-mat|math-ph|math|nucl-(?:th|ex)|physics|nlin|q-alg|alg-geom|solv-int|patt-sol|chao-dyn|dg-ga|funct-an|cs|stat|q-bio|q-fin)"
STAMP = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}|" + OLD + r"(?:\.[A-Za-z]{2})?/\d{7})\s*(v\d+)", re.I)
DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>|,;]+", re.I)
PII = re.compile(r"(S?\d{4}-\d{3}[\dX]\(\d{2}\)\d{5}-[\dA-Z])(?![A-Za-z\d])", re.I)
ISBN = re.compile(r"ISBN(?:-1[03])?:?\s*((?:97[89][- ]?)?\d[\d\- ]{8,14}[\dX])", re.I)
ASTRO = re.compile(r"Astronomy\s*(?:&|and)\s*Astrophysics|A\s*&\s*A|will be inserted by hand later", re.I)
FULL = re.compile(r"arXiv:\s*\S+?\s*v\d+\s*\[[\w.\-]+\]\s*\d+\s+\w{3}\s+\d{4}")
NO_WORK = re.compile(r"(?:editorial board|(?:front|back) ?matter|(?:table of )?contents|(?:author|subject|cumulative|list of).{0,12}index|(?:front |back |inside )*cover|masthead|title page|announcements?|calendar|instructions .*|list of reviewers|publisher.s note)\W*", re.I)
ACCENT = re.compile(r"\\[`'^\"~=.uvHcdbkr]\s*\{?\\?([A-Za-z])\}?")


def flat(x):
    return " ".join(html.unescape(re.sub(r"</?[A-Za-z][^>]*>", "", str(x or ""))).split())


def squash(t):
    """Letters and digits only, without accents, TeX commands or blanks."""
    t = re.sub(r"\\[A-Za-z]+|[{}$\\^_~]", " ", ACCENT.sub(r"\1", t or ""))
    return re.sub(r"[^a-z0-9\u3040-\u9fff]", "", fold(t))


def surname(a):
    a = re.sub(r"\\[A-Za-z]+(?=\{)", "", str(a)).strip()
    return squash(a.split(",")[0] if "," in a else (a.split() or [""])[-1])


def on_page(title, text):
    """The share of the title's words that are printed in `text` (squashed)."""
    t = [re.sub(r"[^a-z0-9\u3040-\u9fff]", "", x) for x in fold(re.sub(r"\$[^$]*\$|\\[A-Za-z]+", " ", flat(title))).split()]
    t = [x for x in t if len(x) > 3 or re.search(r"[\u3040-\u9fff]", x)] or [x for x in t if x]
    return round(sum(x in text for x in t) / len(t), 2) if t else 0.0


def content_hash(b):
    """Dropbox's content_hash: the SHA-256 of the SHA-256s of the 4 MiB blocks."""
    n = 4 * 1024 * 1024
    return hashlib.sha256(b"".join(hashlib.sha256(b[i:i + n]).digest() for i in range(0, len(b), n))).hexdigest()


# ---------------------------------------------------------------- reading (child process: a crash or an endless file costs one file)

def read_facts(path, page, letter):
    import fitz
    with open(path, "rb") as f:
        b = f.read()
    r = {"path": path, "fp": content_hash(b)[:16]}
    if b"%PDF" not in b[:2048]:
        return dict(r, bad="not a PDF")
    d = fitz.open(stream=b, filetype="pdf")
    if d.needs_pass or not len(d):
        return dict(r, bad="locked or empty")
    raw = [d[i].get_text() for i in range(min(3, len(d)))]
    r["raw"] = raw + [d[len(d) - 1].get_text() if len(d) > 3 else "", " ".join(d[i].get_text() for i in range(3, min(8, len(d)))) if len(d) > 60 else ""]
    box = [d[i].rect for i in range(len(d))]
    r.update(pages=len(d), text="t" if len("".join("".join(raw).split())) > 30 else "i", tall=round(max(x.height for x in box)))
    r["marks"] = sum(1 for i in range(min(len(d), 400)) for a in (d[i].annots() or []) if a.type[1] not in ("Link", "Widget", "Popup"))
    r["wide"] = all(x.width > x.height * 1.05 for x in box)
    r["thin"] = sum(len(d[i].get_text()) for i in range(min(len(d), 12))) / min(len(d), 12) < 1500
    return derive(r, page, letter)


def derive(r, page, letter):
    """What the text of pages 1-3, of the last page and of the front matter says."""
    raw, end, front = [x + "\n" + y for x, y in zip(r["raw"][:-2], (r.get("ocr") or []) + [""] * 3)], r["raw"][-2] + "\n" + (r.get("ocr_end") or ""), r["raw"][-1]
    one, two = " ".join(raw[0].split()), " ".join(raw[:2])
    form, m = "", STAMP.search(one)
    if letter and letter.search(nfc(raw[0])):
        form = "private"
    elif page:
        for x in page.finditer(nfc(one[:300])):
            if re.fullmatch(r"manuscript (?:number|id|no\.)", x.group(0), re.I) and (ASTRO.search(one[:600]) or m):
                continue   # printed by an astronomy journal's and by Springer's styles; without a stamp it can be a copy sent to a referee
            form = "private"
            break
    read = r["text"] == "t" or len("".join("".join(raw).split())) > 200
    if not form and r["wide"] and r["thin"] and read:
        form = "slide"
    if not form and r["pages"] == 1 and read and sum(1 for x in raw[0].split("\n") if len(re.findall(r"[A-Za-z]{2,}", x)) >= 5) < 3 and not re.search(r"[\u3040-\u9fff]{20}", one):
        form = "fig"
    nums, run = [int(x) for x in re.findall(r"(?m)^\s*(\d{1,3})\s*$", raw[0])], 0
    for x in nums:   # 1, 2, 3 ... down the margin (a table of contents counts from the paper's own first page)
        run += x == run + 1
    clean = lambda x: x.rstrip(").]}'’”*").lower()  # noqa: E731
    dois = [clean(x) for x in DOI.findall(" ".join(two.split()))] + ["10.1016/" + x.lower() for x in PII.findall(two)]
    r.update(form=form, stamp=(m.group(1).lower(), m.group(2).lower()) if m else None, full=bool(FULL.search(one)), dois=list(dict.fromkeys(dois))[:6],
             isbns=list(dict.fromkeys(re.sub(r"[^\dX]", "", x.upper()) for x in ISBN.findall(" ".join(raw) + " " + front + " " + end)))[:4],
             squash=squash(" ".join(raw))[:30000], digits=sorted({x.lstrip("0") for x in re.findall(r"\d+", two)})[:4000], lines=run >= 25,
             under_review=bool(re.search(r"under (?:peer )?review\b|for peer review|submitted for review|uncorrected proof", one[:600], re.I) or re.search(r"(?m)^\s*for (?:peer )?review\s*$", raw[0], re.I)))
    return r


# ---------------------------------------------------------------- recognising text (macOS Vision, on this machine; nothing is sent)

OCR = r"""
import Foundation
import Vision
import CoreGraphics
while let line = readLine() {
    let p = line.components(separatedBy: "\t")
    var text = ""
    if p.count == 2, let n = Int(p[1]), let d = CGPDFDocument(URL(fileURLWithPath: p[0]) as CFURL), let g = d.page(at: n) {
        let b = g.getBoxRect(.cropBox), turn = abs(g.rotationAngle) % 180 == 90
        let w0 = turn ? b.height : b.width, h0 = turn ? b.width : b.height
        let k = min(2600 / max(w0, h0), 4)
        let w = Int(w0 * k), h = Int(h0 * k)
        if w > 0, h > 0, let c = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue) {
            c.setFillColor(gray: 1, alpha: 1); c.fill(CGRect(x: 0, y: 0, width: w, height: h))
            c.scaleBy(x: k, y: k)
            c.concatenate(g.getDrawingTransform(.cropBox, rect: CGRect(x: 0, y: 0, width: w0, height: h0), rotate: 0, preserveAspectRatio: true))
            c.drawPDFPage(g)
            if let i = c.makeImage() {
                let q = VNRecognizeTextRequest()
                q.recognitionLevel = .accurate; q.usesLanguageCorrection = false; q.minimumTextHeight = 0
                q.recognitionLanguages = ["en-US", "ja-JP", "de-DE", "fr-FR"]
                try? VNImageRequestHandler(cgImage: i, options: [:]).perform([q])
                text = (q.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
            }
        }
    }
    let o = try! JSONSerialization.data(withJSONObject: ["path": p[0], "page": p.count == 2 ? p[1] : "", "text": text])
    print(String(data: o, encoding: .utf8)!); fflush(stdout)
}
"""


def recogniser(cfg):
    """The compiled helper, built once per version; None where there is no macOS or no compiler."""
    if sys.platform != "darwin":
        return None
    exe = os.path.join(cfg.state, "page-ocr-" + hashlib.sha256(OCR.encode()).hexdigest()[:8])
    if not os.path.exists(exe):
        os.makedirs(cfg.state, mode=0o700, exist_ok=True)
        with open(exe + ".swift", "w", encoding="utf-8") as f:
            f.write(OCR)
        subprocess.run(["swiftc", "-O", exe + ".swift", "-o", exe], capture_output=True, check=False)
    return exe if os.path.exists(exe) else None


def recognise(cfg, facts, say=lambda *_: None):
    """Read pages 1, 2 and the last of these files as images, and derive the facts anew from both texts."""
    exe = recogniser(cfg)
    if not exe or not facts:
        return facts
    t0, by = time.time(), {f["path"]: f for f in facts}
    paths = sorted(by)
    jobs = [subprocess.Popen(["nice", "-n", "15", exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for _ in range(min(3, len(paths)))]
    import threading
    got = []

    def feed(k):
        q = "".join(f"{p}\t{n}\n" for p in paths[k::len(jobs)] for n in dict.fromkeys([1, min(2, by[p]["pages"]), by[p]["pages"]]))
        got.append(jobs[k].communicate(q)[0])
    ts = [threading.Thread(target=feed, args=(k,)) for k in range(len(jobs))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    for l in "".join(got).split("\n"):
        if l:
            r = json.loads(l)
            f, n = by[r["path"]], int(r["page"])
            f.setdefault("ocr", ["", "", ""])
            if n <= 2:
                f["ocr"][n - 1] = r["text"]
            if n == f["pages"]:
                f["ocr_end"] = r["text"]
    say(f"{len(paths)} files read as images, {time.time() - t0:.0f} s")
    return [derive(f, cfg.page, cfg.letter) for f in facts]


def child(listfile, outfile, pagere, letterre):
    sys.path.append(site.getusersitepackages())
    import fitz
    fitz.TOOLS.mupdf_display_errors(False)
    try:
        fitz.TOOLS.mupdf_display_warnings(False)
    except AttributeError:
        pass
    page, letter = re.compile(pagere, re.I) if pagere else None, re.compile(letterre, re.M | re.I) if letterre else None
    with open(outfile, "a", encoding="utf-8") as o:
        for line in open(listfile, encoding="utf-8"):
            p = line.rstrip("\n")
            o.write(json.dumps({"start": p}, ensure_ascii=False) + "\n")
            o.flush()
            try:
                r = read_facts(p, page, letter)
            except Exception as e:
                r = {"path": p, "bad": type(e).__name__}
            o.write(json.dumps(r, ensure_ascii=False) + "\n")
            o.flush()
    return 0


def read_all(cfg, paths, workers=3, seconds=60, say=lambda *_: None):
    """The facts of many files. What a file says is held in memory and in a private temporary folder only."""
    out, queue, live, n, t0 = [], [paths[i:i + 40] for i in range(0, len(paths), 40)], [], 0, time.time()
    busy = os.getloadavg()[0] > 3 * (os.cpu_count() or 4)
    with tempfile.TemporaryDirectory() as tmp:
        while queue or live:
            while queue and len(live) < (1 if busy else workers):
                part = queue.pop(0)
                n += 1
                lf, of = os.path.join(tmp, f"{n}.l"), os.path.join(tmp, f"{n}.o")
                with open(lf, "w", encoding="utf-8") as f:
                    f.write("\n".join(part) + "\n")
                open(of, "w").close()
                q = subprocess.Popen(["nice", "-n", "15", sys.executable, "-I", os.path.abspath(__file__), "--child", lf, of, cfg.page.pattern if cfg.page else "", cfg.letter.pattern if cfg.letter else ""], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                live.append([q, part, of, time.time(), 0])
            time.sleep(0.1)
            for job in list(live):
                q, part, of, last, size = job
                now = os.path.getsize(of)
                if now != size:
                    job[3], job[4] = time.time(), now
                if q.poll() is None and time.time() - job[3] > seconds:
                    q.kill()
                    q.wait()
                if q.poll() is None:
                    continue
                live.remove(job)
                done, cur = set(), None
                for l in open(of, encoding="utf-8", errors="replace"):
                    try:
                        r = json.loads(l)
                    except ValueError:
                        continue
                    if "start" in r:
                        cur = r["start"]
                    else:
                        out.append(r)
                        done.add(r["path"])
                        cur = None
                rest = [p for p in part if p not in done]
                if rest and (cur or not done):
                    out.append({"path": cur or rest[0], "bad": "crash or timeout"})
                    rest.remove(cur or rest[0])
                if rest:
                    queue.insert(0, rest)
                if len(out) % 2000 < 40:
                    say(f"read {len(out)} of {len(paths)}, {time.time() - t0:.0f} s")
    return out


# ---------------------------------------------------------------- bibliographies (numbers, journal, volume and page are sent; nothing else)

FIELDS = "titles.title,arxiv_eprints.value,publication_info,authors.full_name,author_count,dois.value,isbns.value,document_type,earliest_date,number_of_pages,control_number"
KIND = {"book": "book", "thesis": "thesis", "proceedings": "proceedings", "notes": "notes", "monograph": "book", "edited-book": "book", "reference-book": "book", "dissertation": "thesis"}


def fetch(url):
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "paper-library"}), timeout=60) as r:
                b = r.read().decode("utf-8", "replace")
                return b if b.lstrip().startswith("<") else json.loads(b)
        except Exception:
            time.sleep(3 * (k + 1))
    return None


def of_arxiv(xml):
    """The records in an answer of arXiv's API."""
    for e in re.findall(r"<entry>(.*?)</entry>", xml, re.S):
        g = lambda t: [flat(x) for x in re.findall(rf"<{t}(?: [^>]*)?>(.*?)</{t}>", e, re.S)]  # noqa: E731,B023
        m = re.search(r"arxiv\.org/abs/(.+?)(?:v\d+)?$", (g("id") or [""])[0])
        if m and g("title"):
            au = [", ".join(reversed(x.rsplit(" ", 1))) for x in g("name")]
            j = (g("arxiv:journal_ref") or [""])[0]
            yield {"inspire": "", "titles": g("title")[:1], "authors": au[:12], "more": len(au) > 12, "pubs": [{"j": j, "v": "", "p": "", "e": "", "y": ""}] if j else [], "year": (g("published") or [""])[0][:4], "arxiv": [m.group(1).lower()],
                   "doi": [x.lower() for x in g("arxiv:doi")[:1]], "isbn": [], "pages": 0, "kind": "article", "src": "arxiv"}


def of_inspire(m):
    pubs = [{"j": p.get("journal_title") or "", "v": str(p.get("journal_volume") or ""), "p": str(p.get("page_start") or p.get("artid") or ""), "e": str(p.get("page_end") or ""), "y": str(p.get("year") or "")}
            for p in m.get("publication_info") or [] if p.get("journal_title") and p.get("material") not in ("erratum", "addendum", "reprint", "translation")]
    au = [a["full_name"] for a in m.get("authors") or []]
    return {"inspire": str(m.get("control_number") or ""), "titles": [flat(t.get("title")) for t in m.get("titles") or []] or [""], "authors": au[:12], "more": len(au) > 12, "pubs": pubs,
            "year": next((p["y"] for p in pubs if p["y"]), "") or (m.get("earliest_date") or "")[:4], "arxiv": [a["value"].lower() for a in m.get("arxiv_eprints") or []],
            "doi": sorted({d["value"].lower() for d in m.get("dois") or []}), "isbn": sorted({i["value"] for i in m.get("isbns") or []}), "pages": m.get("number_of_pages") or 0,
            "kind": next((KIND[t] for t in m.get("document_type") or [] if t in KIND), "article"), "src": "inspire"}


def of_crossref(w):
    a, _, e = (w.get("page") or "").partition("-")
    y = str(((w.get("issued") or {}).get("date-parts") or [[""]])[0][0] or "")
    au = [", ".join(x for x in (z.get("family") or z.get("name"), z.get("given")) if x) for z in w.get("author") or w.get("editor") or []]
    j = flat((w.get("container-title") or [""])[0])
    return {"inspire": "", "titles": [flat(" ".join(w.get("title") or [""]))], "authors": au[:12], "more": len(au) > 12, "pubs": [{"j": j, "v": str(w.get("volume") or ""), "p": a, "e": e, "y": y}] if j else [], "publisher": w.get("publisher") or "",
            "year": y, "arxiv": [], "doi": [w["DOI"].lower()], "isbn": [re.sub(r"[^\dX]", "", i.split("/")[-1]) for i in w.get("ISBN") or []], "pages": 0, "kind": KIND.get(w.get("type"), "article"), "src": "crossref"}


def ask(numbers, bib, get=fetch):
    """Fill bib {number: record or None} for arXiv numbers and DOIs not asked before. Returns the numbers that got no answer (asked again next time)."""
    todo, failed = [i for i in dict.fromkeys(numbers) if i not in bib], set()
    for kind, step in (("arxiv", 40), ("doi", 25)):
        L = [i for i in todo if i.startswith("10.") == (kind == "doi") and '"' not in i]
        for a in range(0, len(L), step):
            part = L[a:a + step]
            q = " or ".join(f"arxiv:{i}" if kind == "arxiv" else f'doi:"{i}"' for i in part)
            r = get("https://inspirehep.net/api/literature?" + urllib.parse.urlencode({"q": q, "fields": FIELDS, "size": len(part) + 40}))
            if r is None:
                failed |= set(part)
                continue
            for h in r["hits"]["hits"]:
                b = of_inspire(h["metadata"])
                for k in b["arxiv"] + b["doi"]:
                    if k in part:
                        bib[k] = b
    L = [i for i in todo if not i.startswith("10.") and i not in bib and i not in failed]
    for a in range(0, len(L), 50):
        part = L[a:a + 50]
        r = get("https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"id_list": ",".join(part), "max_results": len(part)}))
        if not isinstance(r, str):
            failed |= set(part)
            continue
        for b in of_arxiv(r):
            if b["arxiv"][0] in part:
                bib[b["arxiv"][0]] = b
        time.sleep(3 if get is fetch else 0)   # the service asks for a pause between calls
    L = [i for i in todo if i.startswith("10.") and i not in bib and i not in failed and "," not in i]
    for a in range(0, len(L), 20):
        part = L[a:a + 20]
        r = get("https://api.crossref.org/works?" + urllib.parse.urlencode({"filter": ",".join("doi:" + i for i in part), "rows": len(part), "select": "DOI,title,author,editor,issued,container-title,volume,page,type,ISBN,publisher"}))
        if r is None:
            failed |= set(part)
            continue
        for w in r["message"]["items"]:
            bib[w["DOI"].lower()] = of_crossref(w)
    for i in todo:
        if i not in failed:
            bib.setdefault(i, None)
    return failed


def of_ledger(cfg):
    """{number: record} of the reading ledger, for works that the bibliographies do not know or know without a title."""
    p = os.path.expanduser(cfg.d.get("ledger") or "")
    if not os.path.isfile(p):
        return {}
    sys.path.append(site.getusersitepackages())
    import yaml
    with open(p, encoding="utf-8") as f:
        ledger = yaml.load(f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or []
    out = {}
    for e in ledger:
        g = lambda k: str(e.get(k) or "")  # noqa: E731,B023
        a, _, z = g("pages").replace("–", "-").partition("-")
        au = [flat(x) if "," in str(x) else ", ".join(reversed(flat(x).rsplit(" ", 1))) for x in e.get("authors") or []]
        r = {"inspire": "", "titles": [flat(e.get("title"))], "authors": au[:12], "more": len(au) > 12, "pubs": [{"j": g("journal"), "v": g("volume"), "p": a, "e": z, "y": g("year")}] if e.get("journal") else [],
             "publisher": g("publisher"), "year": g("year"), "arxiv": [g("arxiv_id").lower()] if e.get("arxiv_id") else [], "doi": [g("doi").lower()] if e.get("doi") else [],
             "isbn": [re.sub(r"[^\dX]", "", g("isbn"))] if e.get("isbn") else [], "pages": 0, "kind": KIND.get(e.get("type"), "article"), "src": "ledger"}
        for k in r["arxiv"] + r["doi"]:
            out[k] = r
    return out


# ---------------------------------------------------------------- judging

def matches(f, b, strong=False):
    """The title and one author of the record are on the pages; a long title that is there whole can do without the author (names that
    the text layer garbles, names in another script, collaborations)."""
    who = [a for a in (surname(x) for x in b["authors"]) if len(a) > 2]
    t = max((on_page(t, f["squash"]), len(squash(t)) >= 20) for t in b["titles"])
    if NO_WORK.fullmatch(b["titles"][0]):
        return False
    if strong:   # the file's own stamp or header: titles change between versions, and symbols are lost in the text layer
        return t[0] >= 0.5 or any(a in f["squash"] for a in who)
    return t[0] >= 0.75 and (not who or any(a in f["squash"] for a in who)) or t[0] >= 0.9 and t[1]


def length(b):
    """(pages of the printed work or 0, whether that is certain)."""
    for p in b["pubs"]:
        if p["p"].isdigit() and p["e"].isdigit() and 0 <= int(p["e"]) - int(p["p"]) < 3000:
            return int(p["e"]) - int(p["p"]) + 1, True
    return b["pages"], False


def short_of(f, b, stamp=False):
    """Only a piece of the work. A database often counts the pages of another version, so without a printed range the bar is low."""
    n, sure = length(b)
    return bool(n) and (f["pages"] * 2 < n if sure and not stamp else f["pages"] * 8 < n or f["pages"] == 1 and n > 2)


def nearly(f, b):
    """Half of the title and every author: enough beside a printed volume, page and year (symbols and old type are lost in the text)."""
    who = [a for a in (surname(x) for x in b["authors"]) if len(a) > 2]
    return bool(who) and all(a in f["squash"] for a in who) and any(len(squash(t)) >= 20 and on_page(t, f["squash"]) >= 0.5 for t in b["titles"]) and not NO_WORK.fullmatch(b["titles"][0])


def printed(p, b, digits):
    """Volume, page and year stand on pages 1-2. The number of page 2 will do for that of page 1; the year may be one off."""
    v, n, y = re.sub(r"\D", "", p["v"]).lstrip("0"), re.sub(r"\D", "", p["p"]).lstrip("0"), p["y"] or b["year"]
    garbled = p["j"].endswith("B") and "8" + v in digits   # "B249" read as "8249"
    return bool(v and n and y.isdigit()) and (v in digits or garbled) and (n in digits or p["p"].isdigit() and str(int(n) + 1) in digits) and any(str(int(y) + k) in digits for k in (0, -1, 1))


def judge(f, bib, hints=()):
    """("work", record, version, how) | ("not", kind) | ("eye", why) | ("undecided", why)."""
    if f.get("bad"):
        return "undecided", f["bad"]
    got = None
    if f["stamp"]:
        b = bib.get(f["stamp"][0])
        if b and matches(f, b, f["full"]):
            got = ("work", b, "part" if short_of(f, b, True) else "arXiv " + f["stamp"][1], "stamp")
    if not got:
        for i in f["dois"]:
            b = bib.get(i)
            if b and matches(f, b, any(printed(p, b, set(f["digits"])) for p in b["pubs"])):
                if f["pages"] <= 2 and not length(b)[0] or f["tall"] > 1300:
                    return "eye", "a DOI on one or two pages, or a poster"
                got = ("work", b, "part" if short_of(f, b) else "published", "doi")
                break
    if not got:
        d = set(f["digits"])
        for i in hints:
            b = bib.get(i)
            if b and (matches(f, b) or nearly(f, b)) and any(printed(p, b, d) for p in b["pubs"]):
                got = ("work", b, "part" if short_of(f, b) else "published", "jref")
                break
    if not got:
        for i in hints:
            b = bib.get(i)
            if b and matches(f, b) and set(b["isbn"]) & set(f["isbns"]):
                got = ("work", b, "published", "isbn")
                break
    if f["form"]:
        return ("eye", "the form of a letter, slides or a figure, with a mark") if got else ("not", f["form"])
    if got and got[3] != "stamp" and (f["under_review"] or f["lines"]):
        return "eye", "a printed mark, but the pages of a manuscript under review"
    if got:
        return got
    return "undecided", "no mark on the pages" if f["text"] == "t" else "no text layer"


# ---------------------------------------------------------------- tables

COLUMNS = {"works": ["key", "ids", "year", "authors", "title", "venue", "kind", "src"], "copies": ["fp", "work", "ver", "pages", "text", "marks", "how", "when"], "places": ["path", "fp"],
           "gone": ["work", "fp", "place", "when"], "missed": ["work", "noticed", "box"], "counts": ["store", "listed", "bound", "not-paper", "undecided-lit", "undecided-other", "closed-by-name"]}
RANK = {"owner": 3, "eye": 2, "stamp": 1, "doi": 1, "jref": 1, "isbn": 1, "path": 0}


def ids_of(b):
    return [f"arXiv:{x}" for x in b["arxiv"]] + [f"doi:{x}" for x in b["doi"]] + [f"isbn:{x}" for x in b["isbn"]] + ([f"inspire:{b['inspire']}"] if b["inspire"] else [])


def work_row(b):
    i = ids_of(b)
    p = b["pubs"][0] if b["pubs"] else None
    venue = " ".join(x for x in (p["j"], p["v"], p["p"]) if x) if p else b.get("publisher", "") if b["kind"] == "book" else ""
    key = i[0] if i else f"x:{b['year']}-{surname(b['authors'][0]) if b['authors'] else ''}-{hashlib.sha256(squash(b['titles'][0]).encode()).hexdigest()[:6]}"
    return {"key": key, "ids": " ".join(i), "year": b["year"], "authors": "; ".join([flat(a) for a in b["authors"]] + (["et al."] if b["more"] else [])), "title": b["titles"][0], "venue": venue, "kind": b["kind"], "src": b["src"]}


def field(x):
    return " ".join(str(x).replace("\t", " ").split()) or "-"


def text_of(kind, rows):
    c = COLUMNS[kind]
    return "\t".join(c) + "\n" + "".join("\t".join(field(r.get(k, "")) for k in c) + "\n" for r in rows)


def put(path, text):
    """Write only what changed."""
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(path + ".new", path)
    return True


class Tables:
    """All tables in memory: works by key, copies by (fp, work), places by store and path, machines by id."""

    def __init__(self, folder):
        self.dir = folder
        t = lambda n: table(os.path.join(folder, n + ".tsv"))  # noqa: E731
        self.works, self.copies = {r["key"]: r for r in t("works")}, {(r["fp"], r["work"]): r for r in t("copies")}
        self.gone, self.missed, self.counts = {r["work"]: r for r in t("gone")}, {r["work"]: r for r in t("missed")}, {r["store"]: r for r in t("counts")}
        self.places = {os.path.basename(p)[:-4]: {r["path"]: r["fp"] for r in table(p)} for p in glob.glob(os.path.join(folder, "places", "*.tsv"))}
        self.machines = {}
        for p in glob.glob(os.path.join(folder, "machines", "*.tsv")):
            with open(p, encoding="utf-8") as f:
                head = f.readline().rstrip("\n")
            self.machines[os.path.basename(p)[:-4]] = [head, {r["path"]: r["fp"] for r in table(p)}]

    def add(self, b, f, ver, how, day):
        """One judged copy. The work is found by any of its numbers, so two ways to the same work meet in one line."""
        w = work_row(b)
        mine = set(w["ids"].split())
        if not hasattr(self, "by"):
            self.by = {i: k for k, r in self.works.items() for i in r["ids"].split()}
        key = next((self.by[i] for i in w["ids"].split() if i in self.by), w["key"] if w["key"] in self.works else None)
        if key is None:
            key = w["key"]
            self.works[key] = w
        else:
            r = self.works[key]
            have = r["ids"].split()
            r["ids"] = " ".join(sorted(set(have) | mine, key=lambda i: (["arXiv", "doi", "isbn", "inspire"].index(i.split(":")[0]), i)))
        for i in self.works[key]["ids"].split():
            self.by[i] = key
        old = self.copies.get((f["fp"], key))
        if not old or RANK[how] > RANK[old["how"]]:
            self.copies[(f["fp"], key)] = {"fp": f["fp"], "work": key, "ver": ver, "pages": f["pages"], "text": f["text"], "marks": f["marks"] or "", "how": how, "when": day}
        return key

    def write(self, github=lambda store: None):
        ch = [put(os.path.join(self.dir, "works.tsv"), text_of("works", [self.works[k] for k in sorted(self.works)])), put(os.path.join(self.dir, "copies.tsv"), text_of("copies", [self.copies[k] for k in sorted(self.copies)]))]
        for s, m in self.places.items():
            ch.append(put(os.path.join(self.dir, "places", s + ".tsv"), text_of("places", [{"path": p, "fp": m[p]} for p in sorted(m, key=lambda x: (fold(x), x))])))
        for i, (head, m) in self.machines.items():
            ch.append(put(os.path.join(self.dir, "machines", i + ".tsv"), head + "\n" + text_of("places", [{"path": p, "fp": m[p]} for p in sorted(m, key=lambda x: (fold(x), x))])))
        for n in ("gone", "missed", "counts"):
            m = getattr(self, n)
            ch.append(put(os.path.join(self.dir, n + ".tsv"), text_of(n, [m[k] for k in sorted(m)])))
        ch.append(put(os.path.join(self.dir, "search.py"), search_script()))
        years = catalogue(Library(self.dir), github)
        for name, text in years.items():
            ch.append(put(os.path.join(self.dir, "目録", name), text))
        for p in glob.glob(os.path.join(self.dir, "目録", "*.md")):
            if nfc(os.path.basename(p)) not in years:
                os.unlink(p)
                ch.append(True)
        return sum(ch)


def search_script():
    with open(os.path.abspath(__file__), encoding="utf-8") as f:
        t = f.read()
    a, b = t.index("# >>> search"), t.index("# <<< search")
    return ('#!/usr/bin/env python3\n"""Search the tables beside this file: python3 search.py WORD ... (every word, any order; --open, --path, -n N). Written by paper-library.py; do not edit."""\n'
            "import argparse\nimport glob\nimport hashlib\nimport os\nimport re\nimport subprocess\nimport sys\nimport unicodedata\n\n" + t[a:b] + '\n\nif __name__ == "__main__":\n    raise SystemExit(search_main(sys.argv[1:], os.path.dirname(os.path.abspath(__file__))))\n')


def catalogue(lib, github):
    """{file name: text}: one line per work for people, by year, with links that open."""
    by = collections.defaultdict(list)
    for w in lib.works.values():
        by[w["year"] or "年なし"].append(w)
    out = {}
    esc = lambda x: re.sub(r"([\[\]*_`<>|])", r"\\\1", x)  # noqa: E731
    for y, ws in by.items():
        lines = []
        for w in sorted(ws, key=lambda w: (fold(w["authors"]), w["key"])):
            who = [a.split(",")[0] for a in w["authors"].split("; ") if a != "et al."]
            links = []
            for i in w["ids"].split():
                k, _, v = i.partition(":")
                if k in ("arXiv", "doi"):
                    links.append(f"[{i}](https://arxiv.org/abs/{v})" if k == "arXiv" else f"[doi](https://doi.org/{urllib.parse.quote(v)})")
            for c in sorted(w["copies"], key=lambda c: order(dict(c, at=[]), True)):
                for say, path in c["at"][:2]:
                    name = {"published": "出版版", "?": "版は未判定"}.get(c["ver"], c["ver"])
                    if say.startswith("Dropbox の "):
                        d, _, b = say[len("Dropbox の "):].rpartition("/")
                        links.append(f"[{name}](https://www.dropbox.com/home/{urllib.parse.quote(d)}?preview={urllib.parse.quote(b)})")
                    elif say.startswith("repo "):
                        repo, _, p = say[5:].partition(" の ")
                        if github(repo):
                            links.append(f"[{name}]({github(repo)}/{urllib.parse.quote(p)})")
            lines.append(f"- {esc('・'.join(who[:4]))}{' ほか' if len(who) > 4 else ''} **{esc(w['title'])}** {esc(w['venue'])} " + " ".join(links) + "\n")
        parts, size = [[]], 0
        for l in lines:
            if size + len(l.encode()) > 300_000:
                parts.append([])
                size = 0
            parts[-1].append(l)
            size += len(l.encode())
        for n, p in enumerate(parts):
            out[f"{y}{'' if len(parts) == 1 else '-' + str(n + 1)}.md"] = f"# {y}\n\n" + "".join(p)
    return out


def problems(t, cfg, before=None):
    """What must hold before a commit; [] if all is well."""
    bad = []
    for (fp, w), r in t.copies.items():
        if w not in t.works:
            bad.append("a copy of an unknown work")
        if not re.fullmatch(r"[0-9a-f]{16}", fp):
            bad.append("a fingerprint of the wrong form")
    many = collections.Counter(fp for fp, _ in t.copies)
    if any(n > 1 and any(not r["ver"].startswith("part") for (f, _), r in t.copies.items() if f == fp) for fp, n in many.items() if n > 1):
        bad.append("one content is called two different works")
    used = {w for _, w in t.copies} | set(t.gone)
    bad += ["a work with no copy that is not in gone.tsv"] * len(set(t.works) - used)
    seen = collections.Counter(i for r in t.works.values() for i in r["ids"].split())
    bad += ["a number that belongs to two works"] * sum(1 for n in seen.values() if n > 1)
    known = {fp for fp, _ in t.copies}
    for s, m in [*t.places.items(), *((i, x[1]) for i, x in t.machines.items())]:
        bad += [f"{s}: a place of an unknown content"] * sum(1 for fp in m.values() if fp not in known)
        bad += [f"{s}: a path with a word of the wall"] * sum(1 for p in m if cfg.out(p))
    bad += ["gone.tsv: a path with a word of the wall"] * sum(1 for r in t.gone.values() if cfg.out(r["place"]))
    for r in t.counts.values():
        n = [int(r[k] or 0) for k in COLUMNS["counts"][1:]]
        if n[0] != sum(n[1:]):
            bad.append(f"{r['store']}: the counts do not balance ({n[0]} listed, {sum(n[1:])} accounted for)")
    if before:
        for name in ("works", "copies"):
            a, b = len(getattr(before, name)), len(getattr(t, name))
            if b < a * 0.98:
                bad.append(f"{name}.tsv would lose more than 2% of its lines ({a} to {b})")
    return [f"{k} ({n})" if n > 1 else k for k, n in collections.Counter(bad).items()]


# ---------------------------------------------------------------- places

def git(folder, *a):
    r = subprocess.run(["git", "-C", folder, *a], capture_output=True, text=True, check=False)
    return r.stdout if r.returncode == 0 else ""


def is_paper_file(name):
    return name.lower().endswith((".pdf", ".djvu"))


def repos(cfg):
    """{name: folder} of the repositories beside the library."""
    top = os.path.dirname(os.path.abspath(cfg.library))
    return {n: os.path.join(top, n) for n in sorted(os.listdir(top)) if os.path.exists(os.path.join(top, n, ".git")) and n != os.path.basename(cfg.library)}


def tracked(folder):
    """The PDFs that the default branch of origin holds (independent of the state of the working tree)."""
    head = git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main"
    return [p for p in git(folder, "ls-tree", "-r", "-z", "--name-only", head).split("\0") if is_paper_file(p)]


def github_of(cfg):
    memo = {}

    def link(repo):
        if repo not in memo:
            f = repos(cfg).get(repo, "")
            m = re.search(r"github\.com[:/]([^/]+/[^/\s]+?)(?:\.git)?\s*$", git(f, "remote", "get-url", "origin")) if f else None
            b = (git(f, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main").split("/", 1)[1] if f else ""
            memo[repo] = f"https://github.com/{m.group(1)}/blob/{b}" if m else None
        return memo[repo]
    return link


class Prints:
    """Fingerprints of local files, remembered by a hash of the path, size and date (no name is kept)."""

    def __init__(self, cfg):
        self.file = os.path.join(cfg.state, "prints.json")
        try:
            with open(self.file, encoding="utf-8") as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            self.d = {}

    def of(self, path):
        s = os.stat(path)
        k = hashlib.sha256(nfc(path).encode()).hexdigest()[:24]
        if self.d.get(k, [None])[:2] != [s.st_size, int(s.st_mtime)]:
            with open(path, "rb") as f:
                self.d[k] = [s.st_size, int(s.st_mtime), content_hash(f.read())[:16]]
        return self.d[k][2]

    def save(self):
        os.makedirs(os.path.dirname(self.file), mode=0o700, exist_ok=True)
        with open(self.file + ".new", "w", encoding="utf-8") as f:
            json.dump(self.d, f)
        os.chmod(self.file + ".new", 0o600)
        os.replace(self.file + ".new", self.file)


def lay(t, cfg, listing, own, prints, day):
    """Put every place of a known content into the tables, and count the rest. listing = [{"p": "/path", "h": content_hash}] of the Dropbox folders; own = files only this machine has."""
    known = {fp for fp, _ in t.copies}

    def store(name, rows):
        n, m = collections.Counter(), {}
        for p, fp in rows:
            n["listed"] += 1
            if cfg.out(p):
                n["closed-by-name"] += 1
            elif fp in known:
                n["bound"] += 1
                m[nfc(p)] = fp
            else:
                n["undecided-lit" if cfg.lit and cfg.lit.search(os.path.dirname(p)) else "undecided-other"] += 1
        t.places[name] = m
        t.counts[name] = dict({k: n[k] for k in COLUMNS["counts"][1:]}, store=name)
    store("dropbox", [(r["p"].lstrip("/"), r["h"][:16]) for r in listing])
    for name, folder in repos(cfg).items():
        rows = [(p, prints.of(os.path.join(folder, p))) for p in tracked(folder) if cfg.lit and cfg.lit.search(os.path.dirname(p)) and os.path.isfile(os.path.join(folder, p))]
        if any(fp in known for _, fp in rows):
            store("repo." + name, rows)
    m = {}
    for p in own:
        q = nfc(os.path.relpath(p, cfg.home))
        if not cfg.out(q) and prints.of(p) in known:
            m[q] = prints.of(p)
    sees = ",".join(["dropbox"] * os.path.isdir(os.path.join(cfg.home, "Dropbox")) + sorted(s for s in t.places if s.startswith("repo.")))
    t.machines[machine_id()] = [f"# id={machine_id()}\tname={cfg.name}\trepos={os.path.relpath(os.path.dirname(os.path.abspath(cfg.library)), cfg.home)}\tsees={sees}\tseen={day}", m]


# ---------------------------------------------------------------- the first filling

def seed(cfg, listfile, listing, bibfile, day, say=print, get=fetch):
    """listfile: path, tab, a number to try. Files that no mark confirms go to the head of the queue, not into the tables."""
    hints, cloud = collections.defaultdict(list), []
    print_of = {nfc(os.path.join(cfg.home, "Dropbox") + r["p"]).lower(): r["h"][:16] for r in listing}
    by = {}
    with open(listfile, encoding="utf-8") as f:
        for l in f:
            p, _, n = l.rstrip("\n").partition("\t")
            p = os.path.expanduser(p)
            where = on_disk(p)
            if where == "cloud":
                cloud.append((print_of.get(nfc(p).lower()), n))
            elif where and not cfg.out(os.path.relpath(p, cfg.home)):
                k = print_of.get(nfc(p).lower(), p)
                by.setdefault(k, p)
                if n and n not in hints[k]:
                    hints[k].append(n)
    say(f"{len(by)} contents to read, {len(cloud)} only in the cloud")
    facts = read_all(cfg, sorted(by.values()), say=say)
    key_of = {p: k for k, p in by.items()}
    try:
        with open(bibfile, encoding="utf-8") as f:
            bib = json.load(f)
    except (OSError, ValueError):
        bib = {}
    want = [i for f in facts if not f.get("bad") for i in ([f["stamp"][0]] if f["stamp"] else []) + f["dois"] + hints[key_of[f["path"]]]] + [n for _, n in cloud if n]
    say(f"{len({i for i in want if i not in bib})} numbers to ask")
    lost = ask(want, bib, get)
    with open(bibfile, "w", encoding="utf-8") as f:
        json.dump(bib, f, ensure_ascii=False)
    for k, r in of_ledger(cfg).items():
        if not (bib.get(k) and bib[k]["titles"][0]):
            bib[k] = r
    again = [f for f in facts if not f.get("bad") and judge(f, bib, hints[key_of[f["path"]]])[0] == "undecided"]
    done = {f["path"]: f for f in recognise(cfg, again, say)}
    facts = [done.get(f["path"], f) for f in facts]
    lost |= ask([i for f in done.values() for i in ([f["stamp"][0]] if f["stamp"] else []) + f["dois"]], bib, get)
    with open(bibfile, "w", encoding="utf-8") as f:
        json.dump(bib, f, ensure_ascii=False)
    t, tally, queue = Tables(cfg.library), collections.Counter(), []
    for f in facts:
        k = hints[key_of[f["path"]]]
        v = judge(f, bib, k)
        tally[(v[0], v[3] if v[0] == "work" else v[1])] += 1
        if v[0] == "work":
            t.add(v[1], f, v[2], v[3], day)
        else:
            queue.append([f.get("fp", ""), v[1], k])
    held = {i.split(":", 1)[1] for w in t.works.values() for i in w["ids"].split()}
    queue += [[fp or "", "only in the cloud", [n]] for fp, n in cloud]
    rows = sorted({(1 if not any(n in held for n in k) else 2, why, fp) for fp, why, k in queue if fp and not any(c == fp for c, _ in t.copies)})
    say("\n".join(f"  {a}: {b}: {n}" for (a, b), n in sorted(tally.items())))
    unseen = {n for _, _, k in queue for n in k if n not in held}
    say(f"{len(t.works)} works, {len(t.copies)} contents; {len(rows)} contents wait, {sum(1 for r in rows if r[0] == 1)} of them for {len(unseen)} works that have no confirmed copy; {len(lost)} numbers without an answer")
    return t, rows


TABLE_FILES = ("works.tsv", "copies.tsv", "gone.tsv", "missed.tsv", "counts.tsv", "search.py", "places/*.tsv", "machines/*.tsv", "目録/*.md")


def mirror(cfg, queue=None):
    """The same files in the Dropbox folder, one way. Beside them the queue of this machine: fingerprints and reasons, no names."""
    if not cfg.mirror or not os.path.isdir(os.path.dirname(cfg.mirror)):
        return 0
    want = {os.path.relpath(p, cfg.library): p for g in TABLE_FILES for p in glob.glob(os.path.join(cfg.library, g))}
    n = 0
    for r, p in want.items():
        with open(p, encoding="utf-8") as f:
            n += put(os.path.join(cfg.mirror, r), f.read())
    for g in TABLE_FILES:
        for p in glob.glob(os.path.join(cfg.mirror, g)):
            if nfc(os.path.relpath(p, cfg.mirror)) not in {nfc(r) for r in want}:
                os.unlink(p)
                n += 1
    if queue is not None:
        n += put(os.path.join(cfg.mirror, "控え", f"順番.{machine_id()}.tsv"), "first\twhy\tfp\n" + "".join("\t".join(map(str, q)) + "\n" for q in queue))
    return n


def same_as_mirror(cfg):
    """How many table files differ between the repository and the copy in Dropbox."""
    r = lambda d: {nfc(os.path.relpath(p, d)): hashlib.sha256(open(p, "rb").read()).hexdigest() for g in TABLE_FILES for p in glob.glob(os.path.join(d, g))}  # noqa: E731,SIM115
    a, b = r(cfg.library), r(cfg.mirror)
    return sum(1 for k in set(a) | set(b) if a.get(k) != b.get(k)), len(a)


def verify(cfg, before=None):
    t = Tables(cfg.library)
    bad = problems(t, cfg, before)
    if cfg.mirror and os.path.isdir(cfg.mirror):
        d, n = same_as_mirror(cfg)
        print(f"the copy in Dropbox: {n} files, {d} differ")
        bad += ["the copy in Dropbox differs"] * bool(d)
    print(f"{len(t.works)} works, {len(t.copies)} contents, {sum(len(m) for m in t.places.values())} places in {len(t.places)} stores, {len(t.machines)} machines: " + ("; ".join(bad) if bad else "ok"))
    return 1 if bad else 0


# ---------------------------------------------------------------- selftest

def selftest():
    sys.path.append(site.getusersitepackages())
    import contextlib
    import io
    import fitz
    bad = []

    def ok(name, cond):
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            bad.append(name)
    ok("Dropbox's content_hash", content_hash(b"x") == hashlib.sha256(hashlib.sha256(b"x").digest()).hexdigest() and content_hash(b"a" * (4 * 1024 * 1024 + 1)) == hashlib.sha256(hashlib.sha256(b"a" * (4 * 1024 * 1024)).digest() + hashlib.sha256(b"a").digest()).hexdigest())
    with tempfile.TemporaryDirectory() as t:
        t = os.path.realpath(t)
        L = os.path.join(t, "Dropbox", "lib")
        os.makedirs(L)

        def pdf(name, lines, pages=6, wide=False, dense=True):
            d = fitz.open()
            for n in range(pages):
                g = d.new_page(width=842, height=595) if wide else d.new_page()
                for k, (size, s) in enumerate(lines if n == 0 else []):
                    g.insert_text((40, 50 + 22 * k), s, fontsize=size)
                if dense:
                    for k in range(12):
                        g.insert_text((40, 330 + 18 * k), f"line {k} of page {n + 1}, which has the running words of a text about nothing", fontsize=9)
            p = os.path.join(L, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            d.save(p)
            return p
        T1, T2, T3 = "Quantum walks on a curved lattice", "Spin waves in a thin magnetic film", "Heat in a rod of finite length"
        names = [f"Author{c}, X." for c in "ABCDEFGHIJKLMN"]
        A = {"control_number": 1, "titles": [{"title": T1}], "authors": [{"full_name": n} for n in names], "arxiv_eprints": [{"value": "2101.00001"}], "dois": [{"value": "10.1000/walks.1"}], "publication_info": [{"journal_title": "J.Walks", "journal_volume": "3", "page_start": "14", "page_end": "19", "year": 2022}], "number_of_pages": 20}
        B = {"control_number": 2, "titles": [{"title": T2}], "authors": [{"full_name": "Person, Dan"}], "dois": [{"value": "10.1000/film.2"}], "publication_info": [{"journal_title": "J.Films", "journal_volume": "12", "page_start": "345", "page_end": "350", "year": 1961}]}
        C = {"control_number": 3, "titles": [{"title": T3}], "authors": [{"full_name": "Rod, Ivo"}], "dois": [{"value": "10.1000/rods.7"}], "publication_info": [{"journal_title": "J.Rods", "journal_volume": "7", "page_start": "88", "page_end": "93", "year": 1955}]}
        E = {"control_number": 5, "titles": [{"title": "Editorial Board"}], "dois": [{"value": "10.1000/board.1"}], "publication_info": [{"journal_title": "J.Films", "journal_volume": "239", "page_start": "3", "year": 1990}]}
        sent = []

        def fake(url):
            sent.append(urllib.parse.unquote_plus(url))
            if "export.arxiv.org" in url:
                return "<feed><entry><id>http://arxiv.org/abs/2202.00002v1</id><published>2022-02-05</published><title>Means of many things</title><author><name>Ann Stat</name></author></entry></feed>" if "2202.00002" in sent[-1] else "<feed></feed>"
            return {"hits": {"hits": [{"metadata": m} for m in (A, B, C, E) if any(x["value"] in sent[-1] for x in m.get("arxiv_eprints", []) + m["dois"])]}} if "inspire" in url else {"message": {"items": []}}
        files = {
            "stamp": pdf("a/2101.00001v2.pdf", [(16, T1), (10, "X. AuthorA and others"), (10, "arXiv:2101.00001v2 [quant-ph] 3 Feb 2021")], 20),
            "doi": pdf("a/walks.pdf", [(16, T1), (10, "X. AuthorA"), (9, "doi: 10.1000/walks.1")]),
            "jref": pdf("a/person1961.pdf", [(9, "J. FILMS  VOLUME 12, NUMBER 3  MARCH 1961"), (16, T2), (10, "Dan Person"), (9, "345")]),
            "part": pdf("a/first page.pdf", [(16, T1), (10, "X. AuthorA"), (9, "doi: 10.1000/walks.1, one page of the six")], 2),
            "letter": pdf("a/one.pdf", [(9, "THE JOURNAL OF WALKS, EDITORIAL OFFICE, a long letterhead with an address")] * 6 + [(10, "Dear Dr. Quill,"), (10, T1), (10, "X. AuthorA, 10.1000/walks.1")]),
            "slides": pdf("a/talk.pdf", [(24, T1), (12, "X. AuthorA, 10.1000/walks.1")], 20, wide=True, dense=False),
            "draft": pdf("a/draft.pdf", [(16, T3), (10, "Ivo Rod")]),
            "astro": pdf("a/astro.pdf", [(9, "Astronomy & Astrophysics manuscript no. walks"), (16, T1), (10, "X. AuthorA"), (10, "arXiv:2101.00001v1 [astro-ph] 1 Jan 2021")], 20),
            "review": pdf("a/ms.pdf", [(9, "Manuscript No. 1234, for review"), (16, T3), (10, "Ivo Rod")]),
            "contents": pdf("a/review with contents.pdf", [(9, "J. RODS  VOLUME 7  1955, 88"), (16, T3), (10, "Ivo Rod")] + [(7, str(n)) for n in range(88, 100)]),
            "numbered": pdf("a/lines.pdf", [(9, "doi: 10.1000/rods.7"), (11, T3), (9, "Ivo Rod")] + [(7, str(n)) for n in range(1, 31)], dense=False),
            "half title": pdf("a/half.pdf", [(9, "J. RODS 7, 88 (1955)"), (16, T3.replace("length", "#@")), (10, "Ivo Rod")], 3),
            "half title, no page": pdf("a/half2.pdf", [(9, "J. RODS 1955"), (16, T3.replace("length", "#@")), (10, "Ivo Rod")], 3),
            "board": pdf("a/board.pdf", [(9, "J. FILMS 239 1990 3, 10.1000/board.1"), (16, "Editorial Board")]),
            "elsewhere": pdf("a/stat.pdf", [(16, "Means of many things"), (10, "Ann Stat"), (10, "arXiv:2202.00002v1 [stat.ME] 5 Feb 2022")]),
            "old title": pdf("a/first title.pdf", [(16, "Walking about"), (10, "X. AuthorB"), (10, "arXiv:2101.00001v4 [quant-ph] 3 Jan 2021")], 20),
            "figure": pdf("a/plot.pdf", [(9, "0.0 0.5 1.0 1.5 2.0 energy [GeV]"), (9, "cross section [pb]")], 1, dense=False),
            "second page": pdf("a/no first number.pdf", [(9, "J. RODS  VOLUME 7, NUMBER 3  MARCH 1955"), (16, T3), (10, "Iv0 R0d, whose name the scan garbles"), (9, "page 89 follows; for review, see the other text")]),
            "springer": pdf("a/template.pdf", [(9, "Noname manuscript No."), (16, T1), (10, "X. AuthorA"), (10, "arXiv:2101.00001v3 [quant-ph] 4 Mar 2021")], 20),
            "mention": pdf("a/other.pdf", [(16, "Something else entirely"), (10, "Eve Other, after arXiv:2101.00001v2 [quant-ph] 3 Feb 2021")]),
        }
        cfg = Config({"library": os.path.join(t, "Claude", "lib-tables"), "library_state": os.path.join(t, "state"), "library_mirror": os.path.join(t, "Dropbox", "copy of tables"), "machine_name": "First", "literature_dirs": "lib|refs", "page_out": r"curriculum\s*vitae|manuscript (?:number|id|no\.)", "letter_out": r"^\s*dear\s+\S", "name_out": {"any": "応募"}})
        cfg.home = t
        os.makedirs(cfg.library)
        F = {os.path.basename(f["path"]): f for f in read_all(cfg, sorted(files.values()))}
        bib = {}
        ask([i for f in F.values() for i in ([f["stamp"][0]] if f["stamp"] else []) + f["dois"]] + ["10.1000/film.2", "10.1000/rods.7"], bib, fake)
        J = {k: judge(F[os.path.basename(p)], bib, ["10.1000/film.2", "10.1000/rods.7"]) for k, p in files.items()}
        brief = {k: (v[0], *v[2:]) if v[0] == "work" else v[:2] for k, v in J.items()}
        ok("the stamp, a printed DOI, and journal + volume + page + year each let a file in", brief["stamp"] == ("work", "arXiv v2", "stamp") and brief["doi"] == ("work", "published", "doi") and brief["jref"] == ("work", "published", "jref"))
        ok("a piece of a paper is called a piece", brief["part"] == ("work", "part", "doi"))
        ok("a letter and slides that carry the paper's DOI are left to an eye", brief["letter"][0] == brief["slides"][0] == "eye")
        ok("a manuscript without a mark is undecided, one sent for review is not a work", brief["draft"][0] == "undecided" and brief["review"] == ("not", "private"))
        ok("a word that an astronomy journal prints does not count there", brief["astro"] == ("work", "arXiv v1", "stamp"))
        ok("the number of page 2 will do, and a long title without a readable author", brief["second page"] == ("work", "published", "jref"))
        ok("a style's word does not count beside the stamp", brief["springer"] == ("work", "arXiv v3", "stamp"))
        ok("the private folder of this machine is in the home folder, not in a folder named ~", Config({}).state.startswith(os.path.expanduser("~") + os.sep) and Config({}).library is None)
        ok("a table of contents is not a margin of line numbers; the margin is left to an eye", brief["contents"] == ("work", "published", "jref") and brief["numbered"][0] == "eye")
        ok("a title half lost needs the printed volume and page", brief["half title"] == ("work", "published", "jref") and brief["half title, no page"][0] == "undecided")
        ok("an editorial board is not a work", brief["board"][0] == "undecided")
        ok("a field that INSPIRE does not hold is answered by arXiv, and a title that changed later does not hide the stamp", brief["elsewhere"] == ("work", "arXiv v1", "stamp") and brief["old title"] == ("work", "arXiv v4", "stamp"))
        if recogniser(cfg):
            d = fitz.open(files["jref"])
            g = fitz.open()
            for n in range(2):
                g.new_page().insert_image(g[n].rect, pixmap=d[n].get_pixmap(dpi=200))
            g.save(os.path.join(t, "scan.pdf"))
            f = read_all(cfg, [os.path.join(t, "scan.pdf")])
            ok("a scan without a text layer is read as an image", judge(f[0], bib, ["10.1000/film.2"])[0] == "undecided" and judge(recognise(cfg, f)[0], bib, ["10.1000/film.2"])[0] == "work")
        ok("a figure is a figure, and a file that only cites a number is not that paper", brief["figure"] == ("not", "fig") and brief["mention"][0] == "undecided")
        ok("only numbers were sent out", sent and not re.search("Walks|Person|Rod,|lattice|film(?!\\.2)", " ".join(re.sub(r"10\.1000/\S+", "", s) for s in sent)))
        os.makedirs(os.path.join(t, "down"))
        import shutil
        own = shutil.copy(files["jref"], os.path.join(t, "down", "x.pdf"))
        shutil.copy(files["doi"], os.path.join(L, "応募 walks.pdf"))
        listing = [{"p": nfc(os.path.join(dp, f)[len(t) + len("/Dropbox"):]), "h": content_hash(open(os.path.join(dp, f), "rb").read())} for dp, _, fn in os.walk(L) for f in fn]
        lst = os.path.join(t, "list")
        with open(lst, "w", encoding="utf-8") as f:
            f.write("".join(p + "\t" + {"jref": "10.1000/film.2", "draft": "10.1000/rods.7", "second page": "10.1000/rods.7", "contents": "10.1000/rods.7", "half title": "10.1000/rods.7", "half title, no page": "10.1000/rods.7"}.get(k, "") + "\n" for k, p in files.items()))
        quiet = lambda *_: None  # noqa: E731
        tb, queue = seed(cfg, lst, listing, os.path.join(t, "bib.json"), "2026-01-01", quiet, fake)
        pr = Prints(cfg)
        lay(tb, cfg, listing, [own], pr, "2026-01-01")
        pr.save()
        n = tb.write()
        ok("the tables pass their own rules", n > 5 and problems(Tables(cfg.library), cfg) == [])
        ok("one line for one work, whatever number led to it", [r["key"] for r in table(os.path.join(cfg.library, "works.tsv"))] == ["arXiv:2101.00001", "arXiv:2202.00002", "doi:10.1000/film.2", "doi:10.1000/rods.7"])
        ok("the counts say how many wait, and what the name closed", [int(tb.counts["dropbox"][k]) for k in COLUMNS["counts"][1:]] == [21, 11, 0, 9, 0, 1])
        ok("what waits stands in the queue without a name, those without any copy first", [q[0] for q in queue] == sorted(q[0] for q in queue) and len(queue) == 9 and all(re.fullmatch("[0-9a-f]{16}", q[2]) for q in queue))
        every = "".join(open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(cfg.library, "**", "*"), recursive=True) if os.path.isfile(p) and not p.endswith("search.py"))
        ok("nothing that is not a work is named in the tables", not re.search("draft|one.pdf|talk|plot|other.pdf|ms.pdf|応募|Quill|Something else", every))
        again = Tables(cfg.library)
        seed_again, _ = seed(cfg, lst, listing, os.path.join(t, "bib.json"), "2026-01-02", quiet, fake)
        lay(seed_again, cfg, listing, [own], pr, "2026-01-01")
        ok("doing it twice changes nothing", again.write() == 0 and seed_again.write() == 0)

        def asked(*q, script=False):
            if script:
                r = subprocess.run([sys.executable, "-I", os.path.join(cfg.library, "search.py"), *q], capture_output=True, text=True, check=False, env={"HOME": t, "PATH": os.environ["PATH"]})
                return r.stdout + r.stderr
            o = io.StringIO()
            with contextlib.redirect_stdout(o):
                answer(Library(cfg.library, t), list(q))
            return o.getvalue()
        a = asked("AuthorL", "2021")
        ok("found by the twelfth author and a year one off, the published copy first", "手元の論文 1 件" in a and a.index("出版版") < a.index("arXiv v2") and "この機械に実体" in a)
        ok("found by number and by words of the title", "J.Films 12 345" in asked("10.1000/film.2") and "J.Films 12 345" in asked("magnetic", "film"))
        ok("a place that only one machine has is named with the machine", "First の down/x.pdf" in asked("Person", "1961"))
        ok("nothing found is not 'not here'", "とは言えない" in asked("Koopman", "1931") and "未判定 9 個" in asked("Koopman", "1931"))
        ok("search.py answers alone, with the standard library", asked("magnetic", "film", script=True) == asked("magnetic", "film"))
        first = mirror(cfg, queue)
        ok("the copy in Dropbox has the same files and answers the same", first > 5 and same_as_mirror(cfg)[0] == 0 and mirror(cfg, queue) == 0 and subprocess.run([sys.executable, "-I", os.path.join(cfg.mirror, "search.py"), "magnetic", "film"], capture_output=True, text=True, check=False, env={"HOME": t, "PATH": os.environ["PATH"]}).stdout == asked("magnetic", "film"))
        with open(os.path.join(cfg.mirror, "works.tsv"), "a", encoding="utf-8") as f:
            f.write("changed by hand\n")
        ok("a copy that somebody changed is noticed, and put right one way", same_as_mirror(cfg)[0] == 1 and mirror(cfg) == 1 and same_as_mirror(cfg)[0] == 0)
        os.environ["PAPER_LIBRARY_MACHINE"] = "m-other"
        ok("another machine sees that the file is on the first one", "(01/01 に見た)" in asked("Person", "1961") and "この機械からは開けない" in asked("Person", "1961"))
        del os.environ["PAPER_LIBRARY_MACHINE"]
        ok("the catalogue has a link that opens each copy", "?preview=walks.pdf" in open(os.path.join(cfg.library, "目録", "2022.md"), encoding="utf-8").read())
        x = Tables(cfg.library)
        x.places["dropbox"]["lib/応募/z.pdf"] = next(iter(x.copies))[0]
        x.works["doi:10.1/x"] = dict(next(iter(x.works.values())), key="doi:10.1/x")
        ok("the rules catch a word of the wall, a work without a copy, a number used twice", all(any(k in b for b in problems(x, cfg)) for k in ("wall", "no copy", "two works", "balance") if k != "balance"))
        ok("and a table that shrinks", any("2%" in b for b in problems(type("E", (), {"works": {}, "copies": {}, "gone": {}, "places": {}, "machines": {}, "counts": {}})(), cfg, again)))
    print("selftest:", f"FAIL {len(bad)}" if bad else "ALL PASS")
    return 1 if bad else 0


def main(argv):
    if argv[:1] == ["--selftest"]:
        return selftest()
    if argv[:1] == ["--child"]:
        return child(*argv[1:5])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="see the head of this file")
    ap.add_argument("--config", default=os.environ.get("PAPER_LIBRARY_CONFIG"), required=not os.environ.get("PAPER_LIBRARY_CONFIG"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s = sub.add_parser("judge")
    s.add_argument("files", nargs="+")
    s = sub.add_parser("seed")
    for k in ("--list", "--listing", "--bib"):
        s.add_argument(k, required=True)
    sub.add_parser("verify")
    a = ap.parse_args(argv)
    with open(os.path.expanduser(a.config), encoding="utf-8") as f:
        cfg = Config(json.load(f))
    if a.cmd == "search":
        return search_main(a.rest, cfg.library)
    if a.cmd == "verify":
        return verify(cfg)
    day = dt.date.today().isoformat()
    if a.cmd == "judge":
        facts, bib = read_all(cfg, [os.path.abspath(p) for p in a.files]), {}
        ask([i for f in facts if not f.get("bad") for i in ([f["stamp"][0]] if f["stamp"] else []) + f["dois"]], bib)
        for f in facts:
            v = judge(f, bib)
            print(f"{f.get('fp', '')} {f.get('pages', '')} pages: " + (f"{work_row(v[1])['key']} {v[2]} ({v[3]})" if v[0] == "work" else f"{v[0]}: {v[1]}"))
        return 0
    with open(a.listing, encoding="utf-8") as f:
        listing = json.load(f)
    t, queue = seed(cfg, a.list, listing, a.bib, day)
    own = []
    with open(a.list, encoding="utf-8") as f:
        paths = [os.path.expanduser(l.split("\t")[0].rstrip("\n")) for l in f]
    top = os.path.dirname(os.path.abspath(cfg.library))
    known = {n: set(tracked(d)) for n, d in repos(cfg).items()}
    for p in paths:
        r = os.path.relpath(p, top).split(os.sep, 1)
        if on_disk(p) and not p.startswith(os.path.join(cfg.home, "Dropbox") + os.sep) and not (r[0] in known and len(r) > 1 and nfc(r[1]) in {nfc(x) for x in known[r[0]]}):
            own.append(p)
    prints = Prints(cfg)
    lay(t, cfg, listing, own, prints, day)
    prints.save()
    n = t.write(github_of(cfg))
    print(f"{n} files written, {mirror(cfg, queue)} in Dropbox")
    return verify(cfg)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
