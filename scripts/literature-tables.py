#!/usr/bin/env python3
"""literature-tables.py — Tables of the published papers and books that are on one's machines: what each is, which file is a copy of it, and where the files are. Every machine and repository asks the same tables. --selftest.

Why: an index inside one machine answers nothing elsewhere, and a list of files to keep out always has holes. Here a file
enters only if a mark of publication is in the file itself (arXiv's stamp; a printed DOI; journal, volume, page and year; an
ISBN) and the work that this mark names has the title and an author that page 1 shows. So the tables can sit in a repository.

    literature-tables.py --config C judge FILE ...          what the tool sees in a file (nothing is written)
    literature-tables.py --config C update [--daily]        look at Dropbox, the repositories and this machine, read what is new, push
    literature-tables.py --config C look; settle FILE   pages that wait for an eye; what the eye or the owner decided
    literature-tables.py --config C seed --list F ...       first filling from a list of files (path, tab, number to try)
    literature-tables.py --config C search WORD ...         every word, any order; a year matches one year either side; --open, --path
    literature-tables.py --config C verify [--pages]        the rules that hold before every commit; every record laid beside its pages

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
import fcntl
import glob
import hashlib
import html
import importlib.util
import json
import os
import random
import re
import shutil
import site
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.error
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
    if os.environ.get("LITERATURE_TABLES_MACHINE"):
        return os.environ["LITERATURE_TABLES_MACHINE"]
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


def behind(state=None, now=None):
    """(what is wrong with the daily mending on this machine, or ''; what somebody should know who did not find a paper, or ''). The
    day that the tables print moves only when something changes, so a mending that has stopped has to be told by itself."""
    state, now = state or os.environ.get("LITERATURE_TABLES_STATE") or os.path.expanduser("~/.local/share/literature-tables"), now or dt.datetime.now()

    def read(name):
        try:
            with open(os.path.join(state, name), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    last, bad = read("last.json"), read("trouble.json")
    try:
        since = dt.date.fromisoformat(last.get("all") or last.get("daily"))
        days, md = (now.date() - since).days, f"{since.month}/{since.day}"
        if days <= 2:
            return "", ""
        if not last.get("daily"):   # nothing mends by itself here
            return "", f"この機械で表を直したのは {md} が最後。 その後に置いた file は、 literature-tables.py の update を打つと載る"
        tried, first = dt.datetime.fromisoformat(last["tried"]), dt.datetime.fromisoformat(last.get("first") or last["tried"])
    except (TypeError, ValueError, KeyError):
        return "", ""
    why = (bad.get("lines") or [""])[0] if str(bad.get("day", "")) > since.isoformat() else ""
    if not why and now - first < dt.timedelta(hours=2):   # the first start after days without a window: at work just now. Counted from the last start, a run that hangs would never be told where windows open every hour
        return "", ""
    why = why or (f"{tried.month}/{tried.day} から始まっていない" if (now.date() - tried.date()).days > 2 else "残っていない")
    return f"⚠️ この機械の毎日の直しが {days} 日止まっている (" + (f"最後に直せた日 = {md}" if last.get("all") else "まだ 1 度も直せていない") + f"、 わけ = {why})。 その間に置いた file は載っていないことがある", ""


def answer(lib, query, n=6, opened=False, path=False, out=print, state=None):
    hit = lib.find(query)
    if path:
        found = [p for w in hit[:n] for c in sorted(w["copies"], key=lambda c: order(c, False))[:1] for _, p in c["at"] if on_disk(p)][:n]
        for p in found:
            out(p)
        return 0 if found else 1
    day, (stopped, old) = lib.seen[5:].replace("-", "/"), behind(state)
    if not hit:
        lit, shut = (sum(int(r.get(k) or 0) for r in lib.counts) for k in ("undecided-lit", "closed-by-name"))
        out(f"表では出ない ({' '.join(query)}、 表は {day})。 文献らしい所の未判定 {lit} 個・名で外した {shut} 個は見ていない = 「手元に無い」 とは言えない。 著者と年 / 題の語 2〜3 語 / 番号 で 1 回ずつ引く")
        if stopped or old:
            out(stopped or old)
        return 1
    out(f"手元の論文 {len(hit)} 件 (表は {day})")
    if stopped:
        out(stopped)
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


def search_main(argv, folder, state=None):
    ap = argparse.ArgumentParser(description="Search the tables of papers and books. Every word must match, in any order.")
    ap.add_argument("query", nargs="+")
    ap.add_argument("-n", type=int, default=6)
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--path", action="store_true")
    a = ap.parse_args(argv)
    return answer(Library(folder), a.query, a.n, a.open, a.path, state=state)
# <<< search


# ---------------------------------------------------------------- configuration

class Config:
    def __init__(self, d):
        self.d = d
        self.home = os.path.expanduser("~")
        p = lambda k, v="": os.path.expanduser(d.get(k) or v) or None  # noqa: E731
        self.library, self.mirror = p("library"), p("library_mirror")
        self.state = p("library_state", "~/.local/share/literature-tables")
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

OLD = r"(?:hep-(?:th|ph|ex|lat)|gr-qc|astro-ph|quant-ph|cond-mat|math-ph|math|nucl-(?:th|ex)|physics|nlin|q-alg|alg-geom|solv-int|patt-sol|chao-dyn|dg-ga|funct-an|cs|stat|q-bio|q-fin|acc-phys|adap-org|ao-sci|atom-ph|bayes-an|chem-ph|cmp-lg|comp-gas|mtrl-th|plasm-ph|supr-con)"
STAMP = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}|" + OLD + r"(?:\.[A-Za-z]{2})?/\d{7})\s*(v\d+)", re.I)
DATED = re.compile(STAMP.pattern + r"\s*(?:\[[^\]]{2,20}\]\s*)?\d{1,2}\s+[A-Z][a-z]{2}\s+\d{4}", re.I)
FIRST = re.compile(r"(?<![\w/])(" + OLD + r"/\d{7})()\s+\d{1,2}\s+[A-Z][a-z]{2}\s+(?:19)?9\d(?!\d)")   # the stamp of the first years, up the margin: no "arXiv:", no version
DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>|,;]+", re.I)
PII = re.compile(r"(S?\d{4}-\d{3}[\dX]\(\d{2}\)\d{5}-[\dA-Z])(?![A-Za-z\d])", re.I)
ISBN = re.compile(r"ISBN(?:[-\u2010-\u2015]1[03])?\s*(?:\([\w .-]{3,20}\))?:?\s*((?:97[89][-\u2010-\u2015 ]?)?\d[\d\-\u2010-\u2015 ]{8,14}[\dX])", re.I)
ASTRO = re.compile(r"Astronomy\s*(?:&|and)\s*Astrophysics|A\s*&\s*A|will be inserted by hand later", re.I)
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

def djvu_tool(name):
    return shutil.which(name, path=os.pathsep.join([os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"]))


def djvu(path, pages=None):
    """Pages of a DjVu file (left out: the first twelve and the last): their pictures as the bytes of a PDF, the number of pages of the
    file, and the text that lies under the pictures, by page. None where DjVuLibre is not installed or cannot read the file."""
    ask = lambda *a: subprocess.run(a, capture_output=True, check=False, timeout=50).stdout  # noqa: E731
    if not all(map(djvu_tool, ("ddjvu", "djvused", "djvutxt"))):
        return None
    n = int((ask(djvu_tool("djvused"), "-e", "n", path).split() or [b"0"])[0])
    want = sorted({k for k in (pages or [*range(1, 13), n]) if 1 <= k <= n})
    with tempfile.TemporaryDirectory() as tmp:
        o = os.path.join(tmp, "o.pdf")
        if want:
            ask(djvu_tool("ddjvu"), "-format=pdf", "-quality=75", "-page=" + ",".join(map(str, want)), path, o)
        if not os.path.exists(o):
            return None
        with open(o, "rb") as f:
            return f.read(), n, {k: ask(djvu_tool("djvutxt"), f"--page={k}", path).decode("utf-8", "replace") for k in want}


def read_facts(path, page, letter):
    import fitz
    with open(path, "rb") as f:
        b = f.read()
    r, scan = {"path": path, "fp": content_hash(b)[:16]}, None
    if b[:8] == b"AT&TFORM":
        scan = djvu(path)
        if not scan:
            return dict(r, bad="DjVu, and nothing here reads it")
        b = scan[0]
    if b"%PDF" not in b[:2048]:
        return dict(r, bad="not a PDF")
    d = fitz.open(stream=b, filetype="pdf")
    if d.needs_pass or not len(d):
        return dict(r, bad="locked or empty")
    if scan:   # its text lies beside the pictures
        said, n = scan[2], scan[1]
    else:
        n = len(d)
        said = {i + 1: d[i].get_text() for i in {*range(min(n, 12 if n > 60 else 5)), n - 1}}
    r["five"] = " ".join(said.get(k) or "" for k in range(1, 6))[:60000]
    raw = [said[k] for k in range(1, min(3, n) + 1)]
    r["raw"] = raw + [said[n] if n > 3 else "", " ".join(said[k] for k in range(4, 13)) if n > 60 else ""]
    box = [d[i].rect for i in range(len(d))]
    r["size"] = os.path.getsize(path)
    r.update(pages=n, text="t" if len("".join("".join(raw).split())) > 30 else "i", tall=round(max(x.height for x in box)))
    r["marks"] = sum(1 for i in range(min(len(d), 400)) for a in (d[i].annots() or []) if a.type[1] not in ("Link", "Widget", "Popup"))
    r["wide"] = all(x.width > x.height * 1.05 for x in box)
    r["thin"] = sum(len(d[i].get_text()) for i in range(min(len(d), 12))) / min(len(d), 12) < 1500
    some = range(min(len(d), 12))   # slides printed on upright pages: hardly any words on them, and no page-wide image as in a scan
    r["sparse"] = len(d) >= 4 and sum(len("".join(d[i].get_text().split())) for i in some) < 800 * len(some) and 2 * sum(any((x["bbox"][2] - x["bbox"][0]) * (x["bbox"][3] - x["bbox"][1]) > 0.6 * d[i].rect.width * d[i].rect.height for x in d[i].get_image_info()) for i in some) < len(some)
    r["margin"] = " ".join("".join(x["text"] for x in l["spans"]) for b in d[0].get_text("dict")["blocks"] for l in b.get("lines", []) if abs(l["dir"][1]) > 0.9) if re.search(r"arxiv|" + OLD + r"/\d{7}", raw[0].lower().replace(" ", "")) else ""
    spans = [(round(x["size"], 1), x["text"]) for i in range(min(2, len(d))) for b in d[i].get_text("dict")["blocks"] for l in b.get("lines", []) for x in l["spans"] if x["text"].strip()]
    n, half, body = sum(len(t) for _, t in spans), 0, 0
    for size, t in sorted(spans):
        half += len(t)
        if half * 2 >= n:
            body = size
            break
    r["big"] = " ".join(t for size, t in spans if size > 1.1 * body)[:4000]
    r["edge"] = " ".join(w[4] for i in range(min(2, len(d))) for w in d[i].get_text("words") if not d[i].rect.height * 0.09 < (w[1] + w[3]) / 2 - d[i].rect.y0 < d[i].rect.height * 0.92)
    return derive(r, page, letter)


def derive(r, page, letter):
    """What the text of pages 1-3, of the last page and of the front matter says."""
    raw, end, front = [x + "\n" + y for x, y in zip(r["raw"][:-2], (r.get("ocr") or []) + [""] * 3)], r["raw"][-2] + "\n" + (r.get("ocr_end") or ""), r["raw"][-1]
    one, two = " ".join(raw[0].split()), " ".join(raw[:2])
    form, m = "", STAMP.search(r.get("margin", "")) or FIRST.search(r.get("margin", "")) or DATED.search(one)   # a number without a date in the running text is a citation
    if letter and letter.search(nfc(raw[0])):
        form = "private"
    elif page:
        for x in page.finditer(nfc(one[:300])):
            if re.fullmatch(r"manuscript (?:number|id|no\.)", x.group(0), re.I) and (ASTRO.search(one[:600]) or m):
                continue   # printed by an astronomy journal's and by Springer's styles; without a stamp it can be a copy sent to a referee
            form = "private"
            break
    read = r["text"] == "t" or len("".join("".join(raw).split())) > 200
    if not form and r["wide"]:   # a book copied two pages at a time is wide as well: an eye tells them apart
        form = "slide" if r["thin"] and r["text"] == "t" else "wide"   # of a scan the layer says nothing about how much is written on it
    if not form and r["pages"] == 1 and r["text"] == "t" and sum(1 for x in raw[0].split("\n") if len(re.findall(r"[A-Za-z]{2,}", x)) >= 5) < 3 and not re.search(r"[\u3040-\u9fff]{20}", one):
        form = "fig"
    nums, run = [int(x) for x in re.findall(r"(?m)^\s*(\d{1,3})\s*$", raw[0])], 0
    for x in nums:   # 1, 2, 3 ... down the margin (a table of contents counts from the paper's own first page)
        run += x == run + 1
    clean = lambda x: x.rstrip(").]}'’”*").lower()  # noqa: E731
    dois = [clean(x) for x in DOI.findall(" ".join(two.split()))] + ["10.1016/" + x.lower() for x in PII.findall(two)]
    r.update(form=form, stamp=(m.group(1).lower(), m.group(2).lower()) if m else None, dois=list(dict.fromkeys(dois))[:6],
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
    var text = "", edge = "", big = ""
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
                for tongues in [["en-US", "ja-JP", "de-DE", "fr-FR"], ["ja-JP", "en-US"]] {   // only the first language decides which letters are looked for: Japanese comes out as noise unless it stands first
                    let q = VNRecognizeTextRequest()
                    q.recognitionLevel = .accurate; q.usesLanguageCorrection = false; q.minimumTextHeight = 0
                    q.recognitionLanguages = tongues
                    try? VNImageRequestHandler(cgImage: i, options: [:]).perform([q])
                    let r = q.results ?? []
                    let said = { (x: [VNRecognizedTextObservation], by: String) in x.compactMap { $0.topCandidates(1).first?.string }.joined(separator: by) }
                    let all = said(r, "\n")
                    if tongues[0] == "ja-JP" {
                        let n = all.unicodeScalars.filter { (0x3040...0x9fff).contains($0.value) }.count
                        if n < 8 || n * 10 < all.unicodeScalars.count { break }   // a page in Latin letters: the first reading stands alone
                    }
                    text += (text.isEmpty ? "" : "\n") + all
                    edge += " " + said(r.filter { $0.boundingBox.midY > 0.91 || $0.boundingBox.midY < 0.08 }, " ")
                    let tall = r.map { $0.boundingBox.height }.sorted()
                    if !tall.isEmpty { big += " " + said(r.filter { $0.boundingBox.height > 1.2 * tall[tall.count / 2] }, " ") }
                }
            }
        }
    }
    let o = try! JSONSerialization.data(withJSONObject: ["path": p[0], "page": p.count == 2 ? p[1] : "", "text": text, "edge": edge, "big": big])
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


def _recognise(exe, by, got):
    """Run the helper, three at a time, over {file: (facts, pages)}; its lines are added to `got`."""
    import threading
    paths = sorted(by)
    jobs = [subprocess.Popen(["nice", "-n", "15", exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for _ in range(min(3, len(paths)))]
    ts = [threading.Thread(target=lambda k=k: got.append(jobs[k].communicate("".join(f"{p}\t{n}\n" for p in paths[k::len(jobs)] for n in by[p][1]))[0])) for k in range(len(jobs))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()


def recognise(cfg, facts, say=lambda *_: None):
    """Read pages 1, 2 and the last of these files as images, and derive the facts anew from both texts."""
    exe = recogniser(cfg)
    t0, by, real, got = time.time(), {}, {}, []
    if not exe or not facts:
        return facts
    with tempfile.TemporaryDirectory() as tmp:
        for f in facts:
            n = f["pages"]
            want, where = sorted({1, min(2, n), n}), f["path"]
            if where.lower().endswith(".djvu"):   # the helper opens PDFs only: these pages are put into one
                try:
                    d, where = djvu(where, want), os.path.join(tmp, f"{len(by)}.pdf")
                except subprocess.TimeoutExpired:
                    d = None
                if not d:
                    continue
                with open(where, "wb") as o:
                    o.write(d[0])
                real[where] = {k + 1: x for k, x in enumerate(want)}
            by[where] = (f, [k + 1 for k in range(len(want))] if where in real else want)
        _recognise(exe, by, got)
    for l in "".join(got).split("\n"):
        if l:
            r = json.loads(l)
            f, n = by[r["path"]][0], int(r["page"])
            n = real.get(r["path"], {}).get(n, n)
            f.setdefault("ocr", ["", "", ""])
            if n <= 2:
                f["ocr"][n - 1] = r["text"]
                f["ocr_edge"] = f.get("ocr_edge", "") + " " + r["edge"]
                f["ocr_big"] = f.get("ocr_big", "") + " " + r["big"]
            if n == f["pages"]:
                f["ocr_end"] = r["text"]
    say(f"{len(by)} files read as images, {time.time() - t0:.0f} s")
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

FIELDS = "titles.title,arxiv_eprints.value,publication_info,authors.full_name,author_count,collaborations.value,corporate_author,dois.value,isbns.value,document_type,earliest_date,number_of_pages,control_number"
KIND = {"book": "book", "thesis": "thesis", "proceedings": "proceedings", "notes": "notes", "monograph": "book", "edited-book": "book", "reference-book": "book", "dissertation": "thesis"}


def fetch(url):
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "literature-tables"}), timeout=60) as r:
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
    au = [a["full_name"] for a in m.get("authors") or []] or [c["value"] for c in m.get("collaborations") or []] or list(m.get("corporate_author") or [])
    late = [bool(re.match(r"(?:author|publisher)(?:.s)? correction|erratum|corrigendum", flat(t.get("title")), re.I)) for t in m.get("titles") or []]
    if late and late[0] and not all(late):   # a database may put the title of the correction first
        m = dict(m, titles=[t for t, x in sorted(zip(m["titles"], late), key=lambda z: z[1])])
        pubs.sort(key=lambda p: p["y"])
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


def broken(b):
    """A record with letters that were lost on the way into a bibliography: the tables do not take it."""
    return bool(b) and "\ufffd" in " ".join(b["titles"] + b["authors"] + [x for q in b["pubs"] for x in q.values()] + [b.get("publisher") or ""])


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
        if broken(bib.get(i)):   # an eye copies the page instead
            bib[i] = None
        if i not in failed:
            bib.setdefault(i, None)
    return failed


# What journals print at the edge of a page, and what the bibliography calls them. The longer names stand first.
PRINTED = [(re.compile(p, re.I), j) for p, j in (
    (r"physical\s+review\s+letters", "Phys.Rev.Lett."), (r"physical\s+review\s+([A-E])\b", "Phys.Rev.{}"), (r"physical\s+review", "Phys.Rev."),
    (r"reviews?\s+of\s+modern\s+physics|rev\.\s*mod\.\s*phys", "Rev.Mod.Phys."), (r"physics\s+letters\s*([AB])?\b|phys\.\s*lett\.\s*([AB])?", "Phys.Lett.{}"),
    (r"nuclear\s+physics\s*([AB])\s?(?=\d|\()|nucl\.\s*phys\.\s*([AB])", "Nucl.Phys.{}"), (r"physics\s+reports|phys\.\s*rep", "Phys.Rept."),
    (r"journal\s+of\s+mathematical\s+physics|j\.\s*math\.\s*phys", "J.Math.Phys."), (r"commun(?:ications|\.)\s*(?:in\s+)?math(?:ematical|\.)\s*phys", "Commun.Math.Phys."),
    (r"annals\s+of\s+physics", "Annals Phys."), (r"general\s+relativity\s+and\s+gravitation|gen\.\s*rel(?:ativ)?\.\s*grav", "Gen.Rel.Grav."),
    (r"class(?:ical|\.)\s*(?:and\s+)?quantum\s*grav", "Class.Quant.Grav."), (r"acta\s+physica\s+polonica", "Acta Phys.Polon.B"),
    (r"prog(?:ress|\.)\s*(?:of\s+)?theor(?:etical|\.)\s*phys", "Prog.Theor.Phys."), (r"z\.\s*phys\.?\s*([ACD])\b", "Z.Phys.{}"), (r"zeitschrift\s+f.{1,3}r\s+physik|z\.\s*phys", "Z.Phys."),
    (r"nuovo\s+cimento", "Nuovo Cim."), (r"reports\s+on\s+mathematical\s+physics", "Rept.Math.Phys."), (r"international\s+journal\s+of\s+theoretical\s+physics|int\.\s*j\.\s*theor", "Int.J.Theor.Phys."),
    (r"int(?:ernational|\.)\s*j(?:ournal|\.)\s*(?:of\s+)?mod(?:ern|\.)\s*phys(?:ics|\.)\s*([ABDE])", "Int.J.Mod.Phys.{}"), (r"mod(?:ern|\.)\s*phys(?:ics|\.)\s*lett(?:ers|\.)\s*A", "Mod.Phys.Lett.A"),
    (r"geometric\s+methods\s+in\s+modern\s+physics", "Int.J.Geom.Meth.Mod.Phys."), (r"journal\s+of\s+statistical\s+physics|j\.\s*stat\.\s*phys", "J.Statist.Phys."),
    (r"foundations\s+of\s+physics", "Found.Phys."), (r"proc\.?\s*n\.\s*a\.\s*s|proceedings\s+of\s+the\s+national\s+academy", "Proc.Nat.Acad.Sci."), (r"proc(?:eedings|\.)\s*(?:of\s+the\s+)?r(?:oyal|\.)\s*soc", "Proc.Roy.Soc.Lond.A"),
    (r"j\.\s*phys\.\s*([ABCG])\b", "J.Phys.{}"), (r"soviet\s+physics\s+jetp|sov\.\s*phys\.?.{0,3}\s*jetp", "Sov.Phys.JETP"), (r"journal\s+of\s+experimental\s+and\s+theoretical\s+physics", "J.Exp.Theor.Phys."),
    (r"sov(?:iet|\.)\s*j(?:ournal|\.)\s*(?:of\s+)?nucl", "Sov.J.Nucl.Phys."), (r"american\s+journal\s+of\s+physics|am\.\s*j\.\s*phys", "Am.J.Phys."), (r"brazilian\s+journal\s+of\s+physics", "Braz.J.Phys."),
    (r"astrophysical\s+journal", "Astrophys.J."), (r"annals\s+of\s+mathematics", "Annals Math."), (r"helvetica\s+physica\s+acta", "Helv.Phys.Acta"), (r"lett(?:ers|\.)\s*(?:in\s+)?math(?:ematical|\.)\s*phys", "Lett.Math.Phys."),
    (r"living\s+rev", "Living Rev.Rel."), (r"european\s+physical\s+journal\s*C|eur\.\s*phys\.\s*j\.\s*C", "Eur.Phys.J.C"))]


def header(f):
    """(journal, volume, pages it can begin with) as printed at the edges of pages 1 and 2, or None."""
    e = " ".join((f.get("edge", "") + " " + f.get("ocr_edge", "")).split())
    if not re.search(r"(?:18|19|20)\d\d", e) or re.search(r"^\s*Citation:", e):
        return None
    for rx, j in PRINTED:
        m = rx.search(e)
        if not m:
            continue
        j = j.format(next((x for x in m.groups() if x), "").upper()) if "{}" in j else j
        near = e[max(0, m.start() - 60):m.end() + 60]
        v = re.search(r"vol(?:ume|[.,])?\s*([A-E]?)\s*(\d{1,4})\s*([AB]?)\b", near, re.I) or re.search(r"()(\d{1,4})()", e[m.end():m.end() + 12])
        if not v:
            continue
        if j in ("Phys.Lett.", "Nuovo Cim.") and (v[3] or v[1]):
            j = "Phys.Lett." + (v[3] or v[1]).upper() if j == "Phys.Lett." else "Nuovo Cim." + (v[3] or v[1]).upper()
        n = [int(x) for x in re.findall(r"(?<![\d.])(\d{1,6})(?![\d.]*\d)", e)]
        n = [x for x in dict.fromkeys(n) if x != int(v[2]) and not 1850 < x < 2040 or x + 1 in n]
        first = [x for x in n if x + 1 in n and x != int(v[2])] + [x for x in n if x + 1 not in n and x > 0]
        return j, v[2].lstrip("0"), first[:5]
    return None


def people(said):
    """The names in what a library copies from the title page: "edited by A. Bee, C. Dee and E. Eff ; translated by G. Aitch". [] if a part of it does not look like a name."""
    out = []
    first = re.sub(r"[\[\]]", " ", said or "").split(";")[0]
    for x in re.split(r",|&|\s(?:and|und|et|y)\s", re.sub(r"^[\s/]*(?:(?:edited|written)\s+)?(?:by\s+)?", "", first, flags=re.I)):
        x = flat(x).strip(" .")
        if not x or re.fullmatch(r"eds?|editors?|jr", x, re.I):
            continue
        if not re.fullmatch(r"[^\W\d_][^\d:()]*[^\W\d_]", x) or not 1 < len(re.findall(r"[^\W\d_]+", x)) < 7 or not x[0].isupper():
            return []
        out.append(", ".join(reversed(x.rsplit(" ", 1))))
    return out


def of_openlibrary(w, i):
    """Its list of authors often stops after the first one; the words copied from the title page name them all."""
    listed = [", ".join(reversed(flat(a["name"]).rsplit(" ", 1))) for a in w.get("authors", []) if not re.search(r"universit|yliopisto|institut|laitos|department|school of", a["name"], re.I)]
    said = people(w.get("by_statement"))
    au = said if len(said) >= len(listed) else listed
    title, more = flat(w["title"]), re.sub(r"\s*\(.*", "", flat(w.get("subtitle") or ""))
    return {"inspire": "", "titles": [f"{title}: {more}"] * (0 < len(more) <= 60) + [title], "authors": au[:12], "more": len(au) > 12, "pubs": [], "year": (re.findall(r"\d{4}", w.get("publish_date", "")) or [""])[-1],
            "arxiv": [], "doi": [], "isbn": [i], "pages": w.get("number_of_pages") or 0, "kind": "book", "publisher": (w.get("publishers") or [{}])[0].get("name", ""), "src": "openlibrary"}


def look_up(facts, bib, get=fetch):
    """Records for files whose number is not known, by what is printed: journal, volume and page, or an ISBN. {path: keys of bib to try}; no title is sent."""
    keys, todo = collections.defaultdict(list), {}
    for f in facts:
        h = header(f)
        for p in h[2] if h else []:
            todo[f"{h[0]},{h[1]},{p}"] = None
            keys[f["path"]].append(f"j:{h[0]},{h[1]},{p}")
        keys[f["path"]] += ["isbn:" + i for i in f["isbns"]]
    L = [k for k in todo if "j:" + k not in bib]
    for a in range(0, len(L), 15):
        r = get("https://inspirehep.net/api/literature?" + urllib.parse.urlencode({"q": " or ".join("j " + k for k in L[a:a + 15]), "fields": FIELDS, "size": 40}))
        for h in (r or {}).get("hits", {}).get("hits", []):
            b = of_inspire(h["metadata"])
            for p in b["pubs"]:
                k = f"j:{p['j']},{p['v']},{p['p']}"
                bib.setdefault(k, b)
    thesis = {i for f in facts if re.search(r"(?:academic|doctoral|phd)(?:dissertation|thesis)", f["squash"][:4000]) for i in f["isbns"]}
    for i in {i for f in facts for i in f["isbns"] if "isbn:" + i not in bib}:
        r = get("https://api.crossref.org/works?" + urllib.parse.urlencode({"filter": "isbn:" + i, "rows": 20, "select": "DOI,title,author,editor,issued,container-title,volume,page,type,ISBN,publisher"}))
        w = next((w for w in (r or {}).get("message", {}).get("items", []) if w.get("type") in ("book", "monograph", "edited-book", "reference-book", "textbook")), None)
        b = of_crossref(w) if w else None
        if not b or not b["authors"]:
            r = get(f"https://openlibrary.org/api/books?bibkeys=ISBN:{i}&format=json&jscmd=data") or {}
            w = next(iter(r.values()), None) if isinstance(r, dict) and "message" not in r and "hits" not in r else None
            o = of_openlibrary(w, i) if w and w.get("title") else None
            b = dict(b, authors=o["authors"], more=o["more"]) if b and o else b or o
        if b:
            b["isbn"] = sorted(set(b["isbn"]) | {i})
            b["kind"] = "thesis" if i in thesis else "book"
        bib["isbn:" + i] = b
    return {p: [k for k in v if bib.get(k)] for p, v in keys.items()}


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

def unlike(f, b):
    """Nothing of the record stands on the first five pages: not half of a title, and none of the first three names. A mistyped number
    looks like this. So do a garbled text layer and a title in another script: only an eye can tell them apart."""
    text = f.get("five", "") + " " + " ".join(f.get("ocr") or [])
    flat_, words = squash(text), set(re.findall(r"[a-z]+", fold(text)))
    who = [a for a in (surname(x) for x in b["authors"][:3]) if len(a) > 1]
    return not any(a in words or len(a) > 4 and a in flat_ or re.search(r"[\u3040-\u9fff]", a) and a in flat_ for a in who) and not any(on_page(t, flat_) >= 0.5 for t in b["titles"])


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


def short_of(f, b, stamp=False):   # tells a piece from a whole
    """Only a piece of the work. A database often counts the pages of another version, so without a printed range the bar is low."""
    n, sure = length(b)
    return bool(n) and (f["pages"] * 2 < n if sure and not stamp else f["pages"] * 8 < n or f["pages"] == 1 and n > 2)


def own_header(f, b):
    """The top or the bottom edge of the page names this very work: its DOI, or its journal and volume."""
    e, d = squash(f.get("edge", "") + " " + f.get("ocr_edge", "")), set(re.findall(r"\d+", f.get("edge", "") + " " + f.get("ocr_edge", "")))
    if any(squash(i) in e for i in b["doi"]):
        return True
    return any(p["j"] and p["v"].lstrip("0") in d and re.search("[a-z]*?".join(re.escape(x) for x in re.findall(r"[a-z]{2,}", fold(p["j"]))) or "-", e) for p in b["pubs"])


ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9}


def another_part(f, b):
    """The record is part I of a series and the page says II (their titles agree otherwise)."""
    m = re.search(r"(?:[.:]|\bpart)\s*(I{1,3}|IV|VI{0,3}|IX|[1-9])(?=[.:]|\s*$)", b["titles"][0], re.I)
    said = {ROMAN[x] for x in re.findall(r"(?<![A-Za-z])(I{2,3}|IV|VI{1,3}|IX)(?![A-Za-z])", f.get("big", "") + " " + f.get("ocr_big", ""))}
    return bool(m and said) and (ROMAN.get(m.group(1).upper()) or int(m.group(1))) not in said


def is_about(f, b):
    """The file is that work and does not only name it: the title stands in larger letters than the text, or the edge of the page names the work."""
    big = squash(f.get("big", "") + " " + f.get("ocr_big", ""))
    return own_header(f, b) or any(on_page(t, big) >= 0.6 for t in b["titles"]) and not another_part(f, b)


def nearly(f, b):
    """Half of the title and every author: enough beside a printed volume, page and year (symbols and old type are lost in the text)."""
    who = [a for a in (surname(x) for x in b["authors"]) if len(a) > 2]
    return bool(who) and all(a in f["squash"] for a in who) and any(len(squash(t)) >= 20 and on_page(t, f["squash"]) >= 0.5 for t in b["titles"]) and not NO_WORK.fullmatch(b["titles"][0])


def printed(p, b, digits):
    """Volume, page and year stand on pages 1-2. The number of page 2 will do for that of page 1; the year may be one off."""
    v, n, y = re.sub(r"\D", "", p["v"]).lstrip("0"), re.sub(r"\D", "", p["p"]).lstrip("0"), p["y"] or b["year"]
    garbled = p["j"].endswith("B") and "8" + v in digits   # "B249" read as "8249"
    return bool(v and n and y.isdigit()) and (v in digits or garbled) and (n in digits or p["p"].isdigit() and str(int(n) + 1) in digits) and any(str(int(y) + k) in digits for k in (0, -1, 1))


def on_first(f, b):
    """The title and one author of a record that was found by the edge of the page stands on page 1 itself."""
    one = squash(f["raw"][0] + " " + (f.get("ocr") or [""])[0])
    return any(on_page(t, one) >= 0.6 for t in b["titles"]) and any(a in one for a in (surname(x) for x in b["authors"]) if len(a) > 2)


def judge(f, bib, hints=()):
    """("work", record, version, how) | ("not", kind) | ("eye", why) | ("undecided", why)."""
    if f.get("bad"):
        return "undecided", f["bad"]
    got, named = None, False
    if f["stamp"]:
        b = bib.get(f["stamp"][0])
        if b and matches(f, b, True):
            got = ("work", b, "part" if short_of(f, b, True) else ("arXiv " + f["stamp"][1]).strip(), "stamp")
    if not got:
        for i in f["dois"]:
            b = bib.get(i)
            if b and matches(f, b, any(printed(p, b, set(f["digits"])) for p in b["pubs"])):
                if not is_about(f, b):
                    named = True
                    continue
                if f["pages"] <= 2 and not length(b)[0] or f["tall"] > 1300:
                    return "eye", "a DOI on one or two pages, or a poster"
                got = ("work", b, "part" if short_of(f, b) else "published", "doi")
                break
    if not got:
        d = set(f["digits"])
        for i in hints:
            b = bib.get(i)
            if b and (matches(f, b) or nearly(f, b)) and any(printed(p, b, d) for p in b["pubs"]):
                if not is_about(f, b) or i.startswith("j:") and not on_first(f, b):
                    named = True
                    continue
                got = ("work", b, "part" if short_of(f, b) else "published", "jref")
                break
    if not got:
        for i in hints:
            b = bib.get(i)
            if b and matches(f, b) and set(b["isbn"]) & set(f["isbns"]):
                if f["pages"] < max(60, b["pages"] / 2) or not any(on_page(t, squash(f.get("big", "") + " " + f.get("ocr_big", ""))) >= 0.6 for t in b["titles"]):
                    named = True   # a chapter, or a text that quotes it, can carry the number of the whole book
                    continue
                got = ("work", b, "published", "isbn")
                break
    if got and got[2] == "part" and got[3] != "stamp" and not own_header(f, got[1]):
        return "eye", "a page or two that name a paper, without the paper's own header"
    if got and got[3] != "stamp" and not got[1]["authors"]:
        return "eye", "a record that names no author"
    if got and got[3] in ("doi", "jref") and f.get("sparse"):
        return "eye", "a mark, but hardly any words on the pages"
    if f["form"] == "wide":
        return ("eye", "wide pages, with a mark") if got or named else ("undecided", "wide pages")
    if f["form"]:
        return ("eye", "the form of a letter, slides or a figure, with a mark") if got or named else ("not", f["form"])
    if got and got[3] != "stamp" and (f["under_review"] or f["lines"]):
        return "eye", "a printed mark, but the pages of a manuscript under review"
    if got:
        return got
    if named:
        return "eye", "names a work, but neither in larger letters nor at the edge of the page"
    return "undecided", "no mark on the pages" if f["text"] == "t" else "no text layer"


# ---------------------------------------------------------------- tables

COLUMNS = {"works": ["key", "ids", "year", "authors", "title", "venue", "kind", "src"], "copies": ["fp", "work", "ver", "pages", "text", "marks", "how", "when"], "places": ["path", "fp"],
           "gone": ["work", "fp", "place", "when"], "missed": ["work", "noticed", "box"], "counts": ["store", "listed", "bound", "not-paper", "undecided-lit", "undecided-other", "closed-by-name"]}
RANK = {"owner": 3, "eye": 2, "eye-record": 2, "stamp": 1, "doi": 1, "jref": 1, "isbn": 1, "size": 0.5, "path": 0}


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
    """A path is written as it is, two spaces in a row included: with one of them gone it opens nothing."""
    c = COLUMNS[kind]
    cell = lambda k, x: (re.sub(r"[\t\r\n]", " ", str(x)) or "-") if k in ("path", "place") else field(x)  # noqa: E731
    return "\t".join(c) + "\n" + "".join("\t".join(cell(k, r.get(k, "")) for k in c) + "\n" for r in rows)


def twice(folder):
    """Rows that stand in a table of places more than once (read into memory they are one, so nothing else sees them)."""
    n = 0
    for p in glob.glob(os.path.join(folder, "places", "*.tsv")) + glob.glob(os.path.join(folder, "machines", "*.tsv")):
        rows = [r["path"] for r in table(p)]
        n += len(rows) - len(set(rows))
    return n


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
    return ('#!/usr/bin/env python3\n"""Search the tables beside this file: python3 search.py WORD ... (every word, any order; --open, --path, -n N). Written by literature-tables.py; do not edit."""\n'
            "import argparse\nimport datetime as dt\nimport glob\nimport hashlib\nimport json\nimport os\nimport re\nimport subprocess\nimport sys\nimport unicodedata\n\n" + t[a:b] + '\n\nif __name__ == "__main__":\n    raise SystemExit(search_main(sys.argv[1:], os.path.dirname(os.path.abspath(__file__))))\n')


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
    bad += ["a work with broken letters"] * sum(1 for r in t.works.values() if any("\ufffd" in str(v) for v in r.values()))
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


def blobs(folder):
    """[(blob, path)] of the papers that the default branch of origin holds."""
    head = git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main"
    return [(m[2], p) for m, p in ((x.split("\t")[0].split(), x.split("\t", 1)[1]) for x in git(folder, "ls-tree", "-r", "-z", head).split("\0") if "\t" in x) if is_paper_file(p)]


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

    def blob(self, folder, sha, path):
        """Of a file in a repository, from what git holds; of an encrypted one, from the open file beside it; None where that is locked."""
        k = "git:" + sha[:24]
        if k not in self.d:
            b = subprocess.run(["git", "-C", folder, "cat-file", "blob", sha], capture_output=True, check=False).stdout
            if b.startswith(b"\0GITCRYPT"):
                try:
                    with open(os.path.join(folder, path), "rb") as f:
                        b = f.read()
                except OSError:
                    return None
                if b.startswith(b"\0GITCRYPT"):
                    return None
            if not b:
                return None
            self.d[k] = content_hash(b)[:16]
        return self.d[k]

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
    say_no, seen = {}, load(os.path.join(cfg.state, "read.json"), {})
    for f in facts:
        k = hints[key_of[f["path"]]]
        v = judge(f, bib, k)
        tally[(v[0], v[3] if v[0] == "work" else v[1])] += 1
        if v[0] == "work":
            t.add(v[1], f, v[2], v[3], day)
        else:
            queue.append([f.get("fp", ""), v[1], k])
        if v[0] == "not":
            say_no[f["fp"]] = (v[1], "rule:" + v[1], day)
        elif v[0] != "work" and f.get("fp"):
            seen[f["fp"]] = {"v": RULES, "why": v[1], "hint": k, "pages": f.get("pages", 0), "marks": f.get("marks", 0), "text": f.get("text", "")}
        if v[0] in ("work", "not"):
            seen.pop(f.get("fp"), None)
    store(os.path.join(cfg.state, "read.json"), seen)
    if cfg.mirror and os.path.isdir(os.path.dirname(cfg.mirror)):
        note_not_papers(cfg, say_no)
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
    n = twice(cfg.library)
    bad += [f"{n} places are written twice"] * bool(n)
    if cfg.mirror and os.path.isdir(cfg.mirror):
        d, n = same_as_mirror(cfg)
        print(f"the copy in Dropbox: {n} files, {d} differ")
        bad += ["the copy in Dropbox differs"] * bool(d)
    print(f"{len(t.works)} works, {len(t.copies)} contents, {sum(len(m) for m in t.places.values())} places in {len(t.places)} stores, {len(t.machines)} machines: " + ("; ".join(bad) if bad else "ok"))
    return 1 if bad else 0


def one_work_twice(t):
    """Rows with the same title and the same first author: one work under two numbers, or two works that share a name."""
    by = collections.defaultdict(list)
    for k, w in t.works.items():
        by[(squash(w["title"]), surname(w["authors"].split(";")[0]))].append(k)
    return sorted(sorted(v) for k, v in by.items() if len(v) > 1 and k[0])


def beside_pages(cfg, day, say=print):
    """Lay every record of the tables beside the first pages of its copies that can be opened here. Nothing is changed or sent out."""
    t, s = Tables(cfg.library), Sight(cfg, day)
    s.stores = {"repo." + n: [(nfc(p), s.prints.blob(d, sha, p)) for sha, p in blobs(d) if cfg.lit and cfg.lit.search(os.path.dirname(p))] for n, d in repos(cfg).items()}
    s.near()
    at, rows = {}, collections.defaultdict(list)
    for p, fp in s.open:
        if on_disk(p) == "disk":
            at.setdefault(fp, p)
    for fp, w in t.copies:
        rows[fp].append(t.works[w])
    b = lambda w: {"titles": [w["title"]], "authors": w["authors"].split("; ")}  # noqa: E731
    odd = lambda f: not f.get("bad") and f["fp"] in rows and all(unlike(f, b(w)) for w in rows[f["fp"]])  # noqa: E731
    facts = read_all(cfg, sorted(at[fp] for fp in rows if fp in at))
    first = [f for f in facts if odd(f)]
    last = sorted((f["fp"], rows[f["fp"]][0]["key"]) for f in recognise(cfg, first) if odd(f))
    say(f"{len(facts)} of {len(rows)} contents opened, {sum(1 for f in facts if f.get('bad'))} of them cannot be read; of {len(first)} the text layer shows neither title nor author, of {len(last)} the picture of the pages does not either:")
    for fp, k in last:
        say(f"  {fp}  {k}")
    two = one_work_twice(t)
    say(f"{len(two)} titles stand in two rows with the same first author:")
    for v in two:
        say("  " + "  ".join(v))
    return last, two


# ---------------------------------------------------------------- Dropbox: what is where, without opening anything

class Box:
    """The listing of the Dropbox folders, kept up with the change list of the API. The state on this machine holds hashes of
    paths, fingerprints and cursors: no names. A folder that must not be looked into is left out by its name at the top."""

    def __init__(self, cfg, call=None):
        self.cfg, self.file = cfg, os.path.join(cfg.state, "dropbox.json")
        self.s = load(self.file, {})
        self.token, self.call = None, call or self.ask
        self.seen = {}   # {path as printed: fingerprint} of what the API named in this run

    def ask(self, what, body):
        for k in range(5):
            try:
                if not self.token:
                    with open(os.path.expanduser(self.cfg.d["dropbox_key"]), encoding="utf-8") as f:
                        key = json.load(f)
                    q = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": key["refresh_token"], "client_id": key["app_key"]}).encode()
                    with urllib.request.urlopen(urllib.request.Request("https://api.dropboxapi.com/oauth2/token", data=q), timeout=30) as r:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
                        self.token = json.load(r)["access_token"]
                    who = self.ask("users/get_current_account", None)["account_id"]
                    if who != key.get("account_id"):
                        raise SystemExit("the Dropbox key belongs to another account than the one on record: nothing is written")
                q = urllib.request.Request("https://api.dropboxapi.com/2/" + what, data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
                with urllib.request.urlopen(q, timeout=120) as r:  # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 409:
                    return {"error": e.read().decode("utf-8", "replace")}
                if e.code == 401:
                    self.token = None
                time.sleep(int(e.headers.get("Retry-After") or 0) or 2 ** k)
            except OSError:
                time.sleep(2 ** k)
        raise OSError("the Dropbox API does not answer")

    @staticmethod
    def name(path):
        return hashlib.sha256(nfc(path).lower().strip("/").encode()).hexdigest()[:20]

    def kind(self, path):
        """x closed by its name, l in a folder of literature, n elsewhere with a number in its name, o other."""
        p = path.strip("/")
        return "x" if self.cfg.out(p) else "l" if self.cfg.lit and self.cfg.lit.search(os.path.dirname(p)) else "n" if from_name(os.path.basename(p)) else "o"

    def take(self, entries):
        F, D = self.s["files"], self.s["dirs"]
        for e in entries:
            p = e.get("path_display") or e["path_lower"]
            h = self.name(e["path_lower"])
            if e[".tag"] == "deleted":   # a folder goes with everything below it
                F.pop(h, None)
                self.seen.pop(nfc(p.strip("/")), None)
                gone, more = {h}, {h}
                while more:
                    more = {d for d, up in D.items() if up in more} - gone
                    gone |= more
                for k in [k for k, v in F.items() if v[2] in gone]:
                    del F[k]
                for d in gone:
                    D.pop(d, None)
            elif e[".tag"] == "file" and is_paper_file(e["name"]) and e.get("content_hash"):
                up = e["path_lower"].rpartition("/")[0]
                F[h] = [e["content_hash"][:16], self.kind(p), self.name(up)]
                self.seen[nfc(p.strip("/"))] = F[h][0]
                while up and self.name(up) not in D:
                    D[self.name(up)] = self.name(up.rpartition("/")[0])
                    up = up.rpartition("/")[0]
            elif F.pop(h, None):   # the path now holds something else
                self.seen.pop(nfc(p.strip("/")), None)

    def pages(self, root, r):
        while True:
            if "error" in r:
                return False
            self.take(r["entries"])
            self.s["cursor"][root] = r["cursor"]
            if not r["has_more"]:
                return True
            r = self.call("files/list_folder/continue", {"cursor": r["cursor"]})

    def update(self, day, say=lambda *_: None):
        """Bring the listing up to now, once a day: later the same day the old answer stands. A full listing the first time, once a month, and for a folder whose cursor is void."""
        if self.s.get("asked") == day and self.s.get("files"):
            return
        s, r = self.s, self.call("files/list_folder", {"path": "", "recursive": False, "limit": 2000})   # first: a day without an answer must not cost the old listing
        if not s.get("files") or (dt.date.fromisoformat(day) - dt.date.fromisoformat(s.get("full", "2000-01-01"))).days >= 30:
            s.clear()
            s.update(files={}, dirs={}, cursor={}, full=day)
        top = list(r["entries"])
        while r["has_more"]:
            r = self.call("files/list_folder/continue", {"cursor": r["cursor"]})
            top += r["entries"]
        roots = {self.name(e["path_lower"]): e for e in top if e[".tag"] == "folder" and self.inside(e["name"])}
        for h in [h for h in s["cursor"] if h not in roots]:   # a folder at the top is gone, or is no longer looked into
            del s["cursor"][h]
            self.drop(h)
        t0 = time.time()
        for h, e in sorted(roots.items()):
            if h in s["cursor"] and self.pages(h, self.call("files/list_folder/continue", {"cursor": s["cursor"][h]})):
                continue
            self.drop(h)
            if not self.pages(h, self.call("files/list_folder", {"path": e["path_lower"], "recursive": True, "limit": 2000})):
                raise OSError("a folder of Dropbox cannot be listed")
        s["asked"] = day
        say(f"Dropbox: {len(s['files'])} papers and pictures in {len(roots)} folders, {time.time() - t0:.0f} s")

    def inside(self, name):
        """The folders at the top that are looked into: those of literature; the others only if the owner's settings say so (dropbox_outside)."""
        D = nfc(os.path.join(self.cfg.home, "Dropbox")).lower() + "/"
        mine = {nfc(r).lower()[len(D):].split("/")[0] for r in self.cfg.roots if nfc(r).lower().startswith(D)}
        return (nfc(name).lower() in mine or bool(self.cfg.d.get("dropbox_outside"))) and not (self.cfg.skip and self.cfg.skip.search(nfc(name)))

    def given(self, listing):
        """A listing made before, instead of asking: [{"p": path, "h": content_hash}]."""
        self.s.clear()
        self.s.update(files={}, dirs={}, cursor={}, full="2000-01-01")
        self.take([{".tag": "file", "name": os.path.basename(r["p"]), "path_lower": r["p"].lower(), "path_display": r["p"], "content_hash": r["h"]} for r in listing if self.inside(r["p"].strip("/").split("/")[0])])

    def drop(self, h):
        """Forget a folder at the top and everything below it."""
        F, D = self.s["files"], self.s["dirs"]
        gone, more = {h}, {h}
        while more:
            more = {d for d, up in D.items() if up in more} - gone
            gone |= more
        for k in [k for k, v in F.items() if v[2] in gone]:
            del F[k]
        for d in gone:
            D.pop(d, None)

    def save(self):
        store(self.file, self.s)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def store(path, data):
    """A file of this machine only."""
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".new", path)


F_NEW = re.compile(r"(?<!\d)(\d{4}\.\d{4,5})(v\d+)?(?!\d)")
F_OLD = re.compile(r"(?<![A-Za-z])(" + OLD + r")[-_ /.]?(\d{7})(v\d+)?(?!\d)", re.I)
F_APS = re.compile(r"(PhysRev(?:Lett|STAB|Research|X|[A-E])?|RevModPhys)[._](\d+)[._](\d+)", re.I)
F_PII = re.compile(r"1-s2\.0-(S?[0-9X]{15}[0-9A-Z])", re.I)
F_JHEP = re.compile(r"(?<![A-Za-z])JHEP ?_?(\d\d)[_ ]?\((20[12]\d)\)[_ ]?(\d{3})(?!\d)", re.I)
F_OWN = [(re.compile(x, re.I), y) for x, y in (
    (r"(?<![\dA-Za-z])(s\d{5}-\d{3}-\d{4}-[\dx])(?![\dA-Za-z])", "10.1007/{0}"), (r"(?<![A-Za-z])(BF\d{8})(?!\d)", "10.1007/{0}"),
    (r"^(1\.\d{6,7})(?=$|[ _(])", "10.1063/{0}"), (r"^(rsp[abl]\.\d{4}\.\d{4})(?!\d)", "10.1098/{0}"),
    (r"(?<!\d)(\d{4}-\d{3}[\dX])[_/](\d{1,3})[_/](\d{1,2})[_/]([A-Z]?\d{1,6})(?!\d)", "10.1088/{0}/{1}/{2}/{3}"))]


def from_name(name):
    """Identifiers a file name carries. {'arxiv'|'doi': value}."""
    b = nfc(name)
    m = F_OLD.search(b)
    if m:
        return {"arxiv": m.group(1).lower() + "/" + m.group(2)}
    m = F_NEW.search(b)
    if m and 1 <= int(m.group(1)[2:4]) <= 12:
        return {"arxiv": m.group(1)}
    m = F_APS.search(b)
    if m:
        return {"doi": f"10.1103/{m.group(1).lower()}.{m.group(2)}.{m.group(3)}"}
    plain = urllib.parse.unquote(urllib.parse.unquote(b)) if "%" in b else b
    m = PII.search(plain)
    if m:
        return {"doi": "10.1016/" + m.group(1).lower()}
    m = F_PII.search(b)
    if m:
        s = m.group(1).upper()
        s, head = (s[1:], "s") if s.startswith("S") else (s, "")
        if len(s) == 16:   # item number without its punctuation: 0370157388900191 -> 0370-1573(88)90019-1
            return {"doi": f"10.1016/{head}{s[:4]}-{s[4:8]}({s[8:10]}){s[10:15]}-{s[15]}".lower()}
    m = F_JHEP.search(plain)
    if m:
        return {"doi": f"10.1007/jhep{m.group(1)}({m.group(2)}){m.group(3)}"}
    for rx, form in F_OWN:
        m = rx.search(re.sub(r"\.(pdf|djvu)$", "", plain, flags=re.I))
        if m:
            return {"doi": form.format(*m.groups()).lower()}
    return {}


ASKED = {}


def posted(f, b, get=fetch):
    """The version of the arXiv paper that this very file is, by its size (arXiv's public record gives it in whole kB; only the number
    is sent). arXiv does not stamp all papers that were sent in as PDF. Only versions whose record names no source type are compared:
    of one made from TeX (D) or from a word processor (X) the size is that of the source."""
    for n in b["arxiv"]:
        x = ASKED.get(n)   # many files can carry the same number: one question for each paper
        if x is None:
            x = get("https://export.arxiv.org/oai2?" + urllib.parse.urlencode({"verb": "GetRecord", "metadataPrefix": "arXivRaw", "identifier": "oai:arXiv.org:" + n}))
            time.sleep(3 if get is fetch else 0)
            if get is fetch and x is not None:
                ASKED[n] = x
        for v, r in re.findall(r'<version version="(v\d+)">(.*?)</version>', x if isinstance(x, str) else "", re.S):
            kb = re.search(r"<size>(\d+)kb</size>", r)
            if kb and "<source_type>" not in r and int(kb[1]) == f["size"] // 1024 and int(kb[1]) > 9:
                return v
    return None


# ---------------------------------------------------------------- once a day: what this machine sees

RULES = 12   # raise it when judging changes: what was left undecided is then read again


def not_papers(cfg):
    """{fp: kind} from the notes of all machines in the Dropbox copy (fingerprints and kinds, no names); None if no note is
    visible: a machine whose Dropbox is not there yet judges nothing, or everything looked at before would come up again."""
    d, rows = os.path.join(cfg.mirror or "-", "控え"), []
    try:
        names = [n for n in os.listdir(d) if nfc(n).startswith("not-papers.") and n.endswith(".tsv")]
        for n in names:
            rows += table(os.path.join(d, n))
    except OSError:
        return None
    best = {}
    for r in rows:
        k = (RANK.get(r["how"], 0), r["when"], r["kind"] == "undo")
        if r["fp"] not in best or k > best[r["fp"]][0]:
            best[r["fp"]] = (k, r)
    undone = {r["fp"][5:] for r in rows if r["kind"] == "undo" and r["fp"].startswith("rule:")}
    return {fp: r["kind"] for fp, (_, r) in best.items() if r["kind"] != "undo" and not (r["how"].startswith("rule:") and r["how"][5:] in undone)} if names else None


def note_not_papers(cfg, new):
    """Add {fp: (kind, how, day)} to the note of this machine. Only this machine writes its file."""
    if not new:
        return
    p = os.path.join(cfg.mirror, "控え", f"not-papers.{machine_id()}.tsv")
    rows = {r["fp"]: r for r in (table(p) if os.path.exists(p) else [])}
    for fp, (kind, how, day) in new.items():
        if fp not in rows or RANK.get(how, 0) >= RANK.get(rows[fp]["how"], 0):
            rows[fp] = {"fp": fp, "kind": kind, "how": how, "when": day}
    put(p, "fp\tkind\thow\twhen\n" + "".join("\t".join(field(rows[k][c]) for c in ("fp", "kind", "how", "when")) + "\n" for k in sorted(rows)))


def walk(top, skip):
    """The papers below a folder; folders to stay out of are not entered."""
    for d, ds, fs in os.walk(top):
        ds[:] = sorted(x for x in ds if not x.startswith(".") and not (skip and skip.search(nfc(x))))
        for f in sorted(fs):
            if is_paper_file(f) and not f.startswith("."):
                yield os.path.join(d, f)


class Sight:
    """What this machine sees now: the listing of Dropbox, the repositories at origin, the files only it has, and the files it can open."""

    def __init__(self, cfg, day, say=lambda *_: None, call=None, listing=None):
        self.cfg, self.day, self.say, self.listing = cfg, day, say, listing
        self.box, self.prints, self.stores, self.own, self.open = Box(cfg, call), Prints(cfg), {}, {}, []
        self.found, self.fixes, self.silent, self.faults, self.aside = [], {}, False, collections.Counter(), {}   # aside: what is no paper, decided now and noted after the push

    def look(self, again=False):
        """Ask Dropbox and origin. Asked again after a push that came too late: an old answer could undo what another machine wrote."""
        try:
            if self.listing is None:
                self.box.update(self.day, self.say)
            elif not again:
                self.box.given(self.listing)
            self.silent = False
        except (OSError, KeyError) as e:
            self.silent = True
            self.say(f"Dropbox does not answer ({type(e).__name__}): places are only added today")
        if again:
            return
        self.stores = {}
        for name, folder in repos(self.cfg).items():
            lit = [(sha, p) for sha, p in blobs(folder) if self.cfg.lit and self.cfg.lit.search(os.path.dirname(p))]
            if lit:
                self.stores["repo." + name] = [(nfc(p), self.prints.blob(folder, sha, p)) for sha, p in lit]

    def near(self):
        """The files that can be opened here: all below the folders of literature, elsewhere those with a number in the name."""
        cfg, D, self.open, self.own = self.cfg, os.path.join(self.cfg.home, "Dropbox"), [], {}
        F, inside = self.box.s.get("files", {}), [nfc(r) for r in cfg.roots]
        tops = [os.path.join(D, x) for x in sorted(os.listdir(D)) if self.box.inside(x) and not x.startswith(".")] if os.path.isdir(D) else []
        for top in tops:
            if not os.path.isdir(top):
                continue
            for p in walk(top, cfg.skip):
                r = nfc(os.path.relpath(p, D))
                e = F.get(Box.name(r))
                if not e and F and on_disk(p) == "disk" and not cfg.out(r) and nfc(p).lower().startswith(tuple(i.lower() + os.sep for i in inside)):
                    e = [self.prints.of(p)]   # put there after the listing of today
                if e:
                    self.box.seen[r] = e[0]
                    if not cfg.out(r) and (any(nfc(p).lower().startswith(i.lower() + os.sep) for i in inside) or from_name(os.path.basename(p))):
                        self.open.append((p, e[0]))
        held = {nfc(os.path.join(f, p)) for n, f in repos(cfg).items() for _, p in blobs(f)}
        mirror_root = os.path.abspath(cfg.mirror) + os.sep if cfg.mirror else None
        for root, every in [(r, True) for r in cfg.roots] + [(r, False) for r in cfg.numbered]:
            if nfc(root).startswith(nfc(D) + os.sep) or not os.path.isdir(root):
                continue
            for p in walk(root, cfg.skip):
                r = nfc(os.path.relpath(p, cfg.home))
                if nfc(p) in held or cfg.out(r) or not (every or from_name(os.path.basename(p))) or (mirror_root and p.startswith(mirror_root)) or on_disk(p) != "disk":
                    continue
                self.own[r] = self.prints.of(p)
                self.open.append((p, self.own[r]))
        for name, folder in repos(cfg).items():
            self.open += [(os.path.join(folder, p), fp) for p, fp in self.stores.get("repo." + name, []) if fp and not cfg.out(p) and on_disk(os.path.join(folder, p)) == "disk"]

    def read(self, t, cloud=30, get=fetch, bib=None, most=None):
        """Open the contents that no table and no note knows, and judge them."""
        cfg, notes = self.cfg, not_papers(self.cfg)
        if notes is None:
            self.say("the notes in Dropbox are not visible: nothing is judged")
            return
        known, file = {fp for fp, _ in t.copies}, os.path.join(cfg.state, "read.json")
        seen, todo, far = load(file, {}), {}, {}
        for p, fp in self.open:
            if fp in known or fp in notes or seen.get(fp, {}).get("v") == RULES:
                continue
            where = on_disk(p)
            if where == "disk":
                todo.setdefault(fp, p)
            elif where == "cloud":
                far.setdefault(fp, p)
        first = sorted((fp for fp in far if fp not in todo), key=lambda fp: (not seen.get(fp, {}).get("hint"), not (cfg.lit and cfg.lit.search(os.path.dirname(far[fp]))), fp))
        n = 0
        for fp in first[:cloud]:
            try:   # reading a file brings it down
                n += subprocess.run(["cat", far[fp]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300, check=False).returncode == 0
                todo[fp] = far[fp]
            except subprocess.TimeoutExpired:
                self.say("a file does not come down from Dropbox: the rest waits")
                break
        todo = dict(sorted(todo.items())[:most])
        self.say(f"{len(todo)} contents to read ({n} of them brought down; {len(first) - n} wait in the cloud)")
        if not todo:
            return
        of, bib = {p: fp for fp, p in todo.items()}, {} if bib is None else bib
        hint = {fp: list(dict.fromkeys(seen.get(fp, {}).get("hint", []) + list(from_name(os.path.basename(p)).values()))) for fp, p in todo.items()}
        facts = read_all(cfg, sorted(of), say=self.say)
        numbers = lambda fs: [i for f in fs if not f.get("bad") for i in ([f["stamp"][0]] if f["stamp"] else []) + f["dois"]]  # noqa: E731
        lost = ask(numbers(facts) + [i for h in hint.values() for i in h], bib, get)
        for k, r in of_ledger(cfg).items():
            if not bib.get(k):
                bib[k] = r
        again = recognise(cfg, [f for f in facts if not f.get("bad") and (f["text"] == "i" or judge(f, bib, hint[of[f["path"]]])[0] == "undecided")], self.say)
        lost |= ask(numbers(again), bib, get)
        better = {f["path"]: f for f in again}
        lone = [f for f in (better.get(f["path"], f) for f in facts) if not f.get("bad") and judge(f, bib, hint[of[f["path"]]])[0] == "undecided"]
        extra = look_up(lone, bib, get)
        self.say(f"{sum(1 for v in extra.values() if v)} of {len(lone)} without a number are named by their journal and page, or by an ISBN")
        for p, v in extra.items():
            hint[of[p]] = hint[of[p]] + v
        say_no, tally = {}, collections.Counter()
        for f in facts:
            f, fp = better.get(f["path"], f), of[f["path"]]
            if not f.get("bad") and f["fp"] != fp:   # changed since it was listed: tomorrow
                tally["changed meanwhile"] += 1
                continue
            if f.get("bad") in ("AttributeError", "TypeError", "KeyError", "NameError", "IndexError"):   # this tool's own fault, not the file's
                self.faults[f["bad"]] += 1
                continue
            v = judge(f, bib, hint[fp])
            if v[0] == "undecided" and not f.get("bad"):
                v = self.unmarked(f, [bib[i] for i in hint[fp] if bib.get(i)], v, get)
            tally[v[0]] += 1
            if v[0] == "work":
                self.found.append((v[1], f, v[2], v[3]))
                seen.pop(fp, None)
            elif v[0] == "not":
                say_no[fp] = (v[1], "rule:" + v[1], self.day)
                seen.pop(fp, None)
            elif not (lost & set(numbers([f]) + hint[fp])):   # a number without an answer is asked again tomorrow
                seen[fp] = {"v": RULES, "why": v[1], "hint": hint[fp], "pages": f.get("pages", 0), "marks": f.get("marks", 0), "text": f.get("text", "")}
        by_edge = {p for p, v in extra.items() if v}
        came = {f["path"] for _, f, _, _ in self.found} & by_edge
        self.say(f"found by the edge of the page or an ISBN: {len(came)} entered, {len(by_edge - came)} did not agree with the page")
        note_not_papers(cfg, say_no)
        store(file, seen)
        self.say("read: " + ", ".join(f"{k} {n}" for k, n in tally.most_common()))

    def unmarked(self, f, records, v, get=fetch):
        """A file without a mark whose number is known: a posted PDF by its size; the owner's own is a draft."""
        b = next((b for b in records if matches(f, b) and not another_part(f, b)), None)
        own = b and self.cfg.d.get("own_author") and any(re.search(self.cfg.d["own_author"], a, re.I) for a in b["authors"])
        k = posted(f, b, get) if b and b["arxiv"] and self.cfg.d.get("size_evidence") and not f["form"] and not f.get("sparse") else None
        if own:
            return ("eye", "the size of a posted version, of a paper by the owner") if k else ("not", "draft") if str(b["year"]) >= "1995" else v
        return ("work", b, "arXiv " + k, "size") if k else v

    def save(self):
        self.box.save()
        self.prints.save()


def apply(t, s, first=False):
    """Put what a machine saw into the freshest tables, line by line. The same sight gives the same tables, however often and in whatever order machines do it."""
    cfg, day, late = s.cfg, s.day, []
    lines = lambda: {(name, p): fp for name, m in [*t.places.items(), *((i, x[1]) for i, x in t.machines.items())] for p, fp in m.items()}  # noqa: E731
    before, left = lines(), set()
    for fp, (how, b, f, ver) in s.fixes.items():   # an eye corrects the machine and an eye; the owner corrects all
        rows = [k for k in t.copies if k[0] == fp]
        if any(RANK[t.copies[k]["how"]] > RANK[how] for k in rows):
            late.append("a line of the owner's stays as it is")
            continue
        for k in rows:
            del t.copies[k]
            left.add(k[1])
        for w in {k[1] for k in rows} - {w for _, w in t.copies}:   # its line is written anew
            t.works.pop(w, None)
            t.__dict__.pop("by", None)
        if b:
            key = t.add(b, f, ver, how, day)
            t.works[key] = dict(work_row(b), key=key, ids=t.works[key]["ids"])
    for w in left - {w for _, w in t.copies}:   # it was never a copy of that work
        t.works.pop(w, None)
        t.gone.pop(w, None)
    if left and hasattr(t, "by"):
        del t.by
    for b, f, ver, how in s.found:
        t.add(b, f, ver, how, day)
    known, F = {fp for fp, _ in t.copies}, s.box.s.get("files", {})
    seen_file = load(os.path.join(cfg.state, "read.json"), {})

    def heir(old, new):
        """A file that was written into: the same work, if the number of pages is the same."""
        f = seen_file.get(new)
        rows = [r for (fp, _), r in t.copies.items() if fp == old]
        if f and f.get("pages") and rows and all(str(f["pages"]) == str(r["pages"]) for r in rows):
            for r in rows:
                t.copies[(new, r["work"])] = dict(r, fp=new, how="path", when=day, marks=f.get("marks") or "", text=f.get("text") or r["text"])
            known.add(new)
            return True
        return False
    # Dropbox
    old, new, lost = t.places.get("dropbox", {}), {}, {}
    for p, fp in old.items():
        now = F.get(Box.name(p), [None])[0]
        if cfg.out(p) or fp not in known:
            continue
        if s.silent or now == fp:
            new[p] = fp
        elif now is None:
            lost[p] = fp
        elif now in known or heir(fp, now):
            new[p] = now
        elif now in seen_file:   # read, and it is not that work any more
            continue
        else:
            new[p] = fp   # nobody has read the new content yet
    have = {p.lower() for p in new}
    for p, fp in s.box.seen.items():
        if fp in known and p.lower() not in have and not cfg.out(p):
            new[p] = fp
            have.add(p.lower())
    moved = set(new.values())
    truly = {p: fp for p, fp in lost.items() if fp not in moved}
    state = os.path.join(cfg.state, "held.json")
    held = load(state, {})
    if len(truly) > 200:
        mark = hashlib.sha256("\n".join(sorted(truly)).encode()).hexdigest()[:16]
        if held.get("mark") != mark:
            held = {"mark": mark, "since": day, "n": len(truly)}
            store(state, held)
        if (dt.date.fromisoformat(day) - dt.date.fromisoformat(held["since"])).days < 7:
            late.append(f"{len(truly)} places would go at once: held back since {held['since']}")
            new.update(truly)
    elif held:
        store(state, {})
    if new or old:
        t.places["dropbox"] = new
    # repositories: only those that are here
    for name, rows in s.stores.items():
        o = t.places.get(name, {})
        m = {p: fp or o.get(p) for p, fp in rows if not cfg.out(p)}
        m = {p: fp for p, fp in m.items() if fp in known}
        if m or name in t.places:
            t.places[name] = m
    # this machine
    me, own = machine_id(), {p: fp for p, fp in s.own.items() if fp in known}
    sees = ",".join(["dropbox"] * os.path.isdir(os.path.join(cfg.home, "Dropbox")) + sorted(x for x in s.stores if x in t.places))
    head = lambda d: f"# id={me}\tname={cfg.name}\trepos={os.path.relpath(os.path.dirname(os.path.abspath(cfg.library)), cfg.home)}\tsees={sees}\tseen={d}"  # noqa: E731
    was = t.machines.get(me)
    since = (re.search(r"seen=(\d{4}-\d\d-\d\d)", was[0]) or [None, None])[1] if was else None
    if was and s.own is not None and was[1] == own and since and was[0] == head(since) and (dt.date.fromisoformat(day) - dt.date.fromisoformat(since)).days < 7:
        pass
    else:
        t.machines[me] = [head(day), own]
    # the balance, where the notes can be read
    notes = not_papers(cfg)
    if notes is not None:
        notes = {**notes, **s.aside}
    if notes is not None and F and (not s.silent or str(len(F)) == str(t.counts.get("dropbox", {}).get("listed"))):   # without an answer: the last listing, if the balance was made of it
        kept = {Box.name(p) for p, fp in t.places["dropbox"].items() if F.get(Box.name(p), [fp])[0] != fp}
        n = collections.Counter()
        for h, (fp, kind, _) in F.items():
            n["listed"] += 1
            n["closed-by-name" if kind == "x" else "bound" if fp in known or h in kept else "not-paper" if fp in notes else "undecided-lit" if kind == "l" else "undecided-other"] += 1
        t.counts["dropbox"] = dict({k: n[k] for k in COLUMNS["counts"][1:]}, store="dropbox")
        if n["bound"] > len(t.places["dropbox"]) and not first:
            s.box.s["full"] = "2000-01-01"   # a place whose name this machine has not heard: list everything next time
    if notes is not None:
        for name, rows in s.stores.items():
            if name in t.places:
                n = collections.Counter("closed-by-name" if cfg.out(p) else "bound" if p in t.places[name] else "not-paper" if fp in notes else "undecided-lit" for p, fp in rows)
                t.counts[name] = dict({k: n[k] for k in COLUMNS["counts"][1:]}, store=name, listed=len(rows))
    # works whose last copy went, and works that are back
    after = lines()
    work_of = collections.defaultdict(set)
    for fp, w in t.copies:
        work_of[fp].add(w)
    here = {w for fp in after.values() for w in work_of[fp]}
    for (name, p), fp in sorted(before.items()):
        for w in work_of[fp]:
            if w not in here and w not in t.gone:
                t.gone[w] = {"work": w, "fp": fp, "place": f"{name}:{p}", "when": day}
    for w in [w for w in t.gone if w in here]:
        del t.gone[w]
    return late


# ---------------------------------------------------------------- writing together with other machines

def align(cfg, say):
    """The working tree as origin has it. Only this tool works in it: whatever else is there is set aside on this machine first, never lost."""
    d = cfg.library
    if not os.path.isdir(os.path.join(d, ".git")):
        if not cfg.d.get("library_url") or subprocess.run(["git", "clone", "-q", cfg.d["library_url"], d], check=False).returncode:
            raise OSError("the repository of the tables cannot be fetched")
    if subprocess.run(["git", "-C", d, "fetch", "-q", "origin"], capture_output=True, check=False).returncode:
        raise OSError("origin does not answer")
    head = git(d, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip() or "origin/main"
    dirty = [x[3:] for x in git(d, "status", "--porcelain", "-z", "--untracked-files=all").split("\0") if len(x) > 3]
    ahead = git(d, "rev-list", head + "..HEAD").split()
    if dirty or ahead:
        aside = os.path.join(cfg.state, "aside", dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
        for p in dirty:
            if os.path.isfile(os.path.join(d, p)):
                os.makedirs(os.path.dirname(os.path.join(aside, p)), mode=0o700, exist_ok=True)
                shutil.copy2(os.path.join(d, p), os.path.join(aside, p))
        if ahead:
            os.makedirs(aside, mode=0o700, exist_ok=True)
            git(d, "format-patch", "-q", "-o", aside, head)
        say(f"{len(dirty)} files and {len(ahead)} commits that were not at origin are set aside")
        git(d, "clean", "-fdq")
    git(d, "reset", "-q", "--hard", head)
    return head


def publish(cfg, s, say, tries=40, wait=1.0, by=""):
    """Take the freshest tables, apply what was seen, write, check, commit, push; from the top again if another machine was faster.
    Nothing changed: no commit."""
    for k in range(tries):
        head = align(cfg, say)
        if k:
            s.look(again=True)
        before, t = Tables(cfg.library), Tables(cfg.library)
        late = apply(t, s)
        bad = problems(t, cfg, before if before.works else None)
        if bad:
            return ["not written: " + "; ".join(bad)] + late
        n = t.write(github_of(cfg))
        git(cfg.library, "add", "-A")
        if not n or not git(cfg.library, "status", "--porcelain").strip():
            say("nothing changed")
            return late
        a, b, c = len(t.works) - len(before.works), len(t.copies) - len(before.copies), sum(map(len, t.places.values()))
        subprocess.run(["git", "-C", cfg.library, "commit", "-q", "-m", f"{len(t.works)} works ({a:+d}), {len(t.copies)} contents ({b:+d}), {c} places [{machine_id()}{by}]"], capture_output=True, check=False)
        r = subprocess.run(["git", "-C", cfg.library, "push", "-q", "origin", "HEAD:" + head.split("/", 1)[1]], capture_output=True, text=True, check=False)
        if r.returncode == 0:
            say(f"pushed: {len(t.works)} works ({a:+d}), {len(t.copies)} contents ({b:+d}), {c} places" + (f", at attempt {k + 1}" if k else ""))
            return late
        git(cfg.library, "reset", "-q", "--hard", head)   # my commit goes; what I saw is applied to the newer tables
        time.sleep(wait * min(60, 2 ** min(k, 6)) * random.uniform(0.3, 1.0))
    return [f"not pushed after {tries} attempts"]


def began(cfg, day, now=None):
    """The daily run notes that it starts, before anything can go wrong (the search tells by it that the mending has stopped)."""
    os.makedirs(cfg.state, mode=0o700, exist_ok=True)
    p = os.path.join(cfg.state, "last.json")
    last = load(p, {})
    if last.get("all") != day:
        t = (now or dt.datetime.now()).isoformat(timespec="minutes")
        first = last.get("first") or ""   # the first start since a run came through
        store(p, dict(last, daily=last.get("daily") or day, tried=t, first=t if first[:10] <= (last.get("all") or "") else first))


def failed(cfg, day, why):
    store(os.path.join(cfg.state, "trouble.json"), {"day": day, "lines": [why]})


def update(cfg, day, places=False, daily=False, cloud=30, say=print, call=None, get=fetch, listing=None):
    """Once a day, or after a file was put somewhere. places = only where things are (for a job in the background that cannot open Dropbox)."""
    os.makedirs(cfg.state, mode=0o700, exist_ok=True)
    last = os.path.join(cfg.state, "last.json")
    if daily and load(last, {}).get("places" if places else "all") == day:
        return 0
    with open(os.path.join(cfg.state, "lock"), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            say("another run is at work")
            return 0
        s = Sight(cfg, day, say, call, listing)
        try:
            align(cfg, say)
            s.look()
            t = Tables(cfg.library)
            if places:
                s.own = dict(t.machines.get(machine_id(), ["", {}])[1])
            else:
                s.near()
                s.read(t, cloud, get)
            trouble = publish(cfg, s, say) + [f"the tool itself failed on {n} files ({k})" for k, n in s.faults.items()]
        except OSError as e:
            trouble = ["not done: " + (e.strerror or str(e) or type(e).__name__)]   # no path in it; and it counts as no run: tried again today, told when it lasts
        if not trouble or not trouble[0].startswith("not "):
            s.save()
            if not places:
                mirror(cfg, queue_of(cfg))
            store(last, dict(load(last, {}), **{"places" if places else "all": day}, **({} if places else {"places": day})))
        store(os.path.join(cfg.state, "trouble.json"), {"day": day, "lines": trouble})
        for x in trouble:
            say("⚠️ " + x)
        return 1 if trouble else 0


def draw(path, page, out):
    """One page as a picture, in a process of its own: some pages never come to an end."""
    sys.path.append(site.getusersitepackages())
    import fitz
    fitz.TOOLS.mupdf_display_errors(False)
    n = int(page)
    with open(path, "rb") as f:
        scan = djvu(path, [n + 1] if n >= 0 else None) if f.read(8) == b"AT&TFORM" else None
    d, n = (fitz.open(stream=scan[0], filetype="pdf"), -1) if scan else (fitz.open(path), n)
    g = d[min(n, len(d) - 1) if n >= 0 else len(d) - 1]
    k = min(100 / 72, 1100 / max(g.rect.width, g.rect.height, 1))
    g.get_pixmap(matrix=fitz.Matrix(k, k)).save(out)
    return 0


def sheets(cfg, fps, folder, bib, per=6, which=(0,), get=fetch):
    """Pages of undecided contents side by side, for an eye: {number on the sheet: fingerprint}, and what the number of the file is said to be. No name of a file is shown."""
    sys.path.append(site.getusersitepackages())
    import fitz
    s = Sight(cfg, dt.date.today().isoformat())
    s.look()
    s.near()
    at, seen = {}, load(os.path.join(cfg.state, "read.json"), {})
    for p, fp in s.open:
        if fp in fps and on_disk(p) == "disk":
            at.setdefault(fp, p)
    ask([i for fp in fps for i in seen.get(fp, {}).get("hint", [])], bib, get)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    cells, out = [(fp, n) for fp in fps if fp in at for n in which], []
    W, H, across = 560, 740, 3
    tmp = tempfile.mkdtemp(prefix="pages-")
    from concurrent.futures import ThreadPoolExecutor

    def one(job):
        k, (fp, n) = job
        o = os.path.join(tmp, f"{k}.png")
        try:
            subprocess.run([sys.executable, "-I", os.path.abspath(__file__), "--draw", at[fp], str(n), o], capture_output=True, timeout=20, check=False)
        except subprocess.TimeoutExpired:
            pass
        return o if os.path.exists(o) else None
    with ThreadPoolExecutor(4) as pool:
        drawn = list(pool.map(one, enumerate(cells)))
    for a in range(0, len(cells), per):
        part = cells[a:a + per]
        sheet = fitz.open()
        g = sheet.new_page(width=across * W, height=(len(part) + across - 1) // across * (H + 14))
        for k, (fp, n) in enumerate(part):
            x, y = k % across * W, k // across * (H + 14)
            if drawn[a + k]:
                g.insert_image(fitz.Rect(x + 3, y + 14, x + W - 3, y + H + 12), filename=drawn[a + k], keep_proportion=True)
            r = seen.get(fp, {})
            b = next((bib[i] for i in r.get("hint", []) if bib.get(i)), None)
            say = f"{a + k + 1}  {fp}  {r.get('pages', '?')} p. ({b['pages'] if b else '-'})  {' '.join(r.get('hint', []))[:44]}"
            g.insert_text((x + 6, y + 11), say, fontsize=10, color=(1, 0, 0))
            out.append(say + "  |  " + (f"{b['year']} {(b['authors'] or [''])[0][:22]}: {b['titles'][0][:80]} [{' '.join(b['pubs'][0][q] for q in 'jvp') if b['pubs'] else ''}]" if b else "no record") + f"  |  {r.get('why', '')}")
        g.get_pixmap(dpi=72).save(os.path.join(folder, f"sheet{a // per + 1:03d}.png"))
    shutil.rmtree(tmp)
    return out


def settle(cfg, lines, how, by, day, say=print, call=None, get=fetch):
    """Take over what an eye (or the owner) decided. A line: fingerprint, tab, work | not | unsure, tab, the number of the work, or a
    record copied from the page as JSON, or the kind of what is not a work; tab, the version (published if left out); tab, `record` if the
    page itself prints no mark and the eye laid it beside the public record of the work (kept as how = eye-record), and `seen` if the eye
    has read on the page that the record is right although neither its title nor its authors are in the text (without it: not taken)."""
    s, bib, seen_file = Sight(cfg, day, say, call), {}, os.path.join(cfg.state, "read.json")
    rows = [(x + ["", "", "", ""])[:5] for x in (l.rstrip("\n").split("\t") for l in lines) if len(x) >= 2 and re.fullmatch("[0-9a-f]{16}", x[0])]
    with open(os.path.join(cfg.state, "lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s.look()
        s.near()
        at, seen, no, notes, left = {}, load(seen_file, {}), {}, not_papers(cfg) or {}, 0
        for p, fp in s.open:
            if on_disk(p) == "disk":
                at.setdefault(fp, p)
        facts = {f["path"]: f for f in read_all(cfg, sorted({at[r[0]] for r in rows if r[1] == "work" and r[0] in at}))}
        ask([r[2].lower() for r in rows if r[1] == "work" and not r[2].startswith("{")], bib, get)
        bib = dict({k: v for k, v in of_ledger(cfg).items() if not bib.get(k)}, **{k: v for k, v in bib.items() if v})
        record = lambda value: dict({"inspire": "", "titles": [], "authors": [], "more": False, "pubs": [], "year": "", "arxiv": [], "doi": [], "isbn": [], "pages": 0, "kind": "article", "src": "page"}, **json.loads(value)) if value.startswith("{") else bib.get(value.lower())  # noqa: E731
        odd = lambda fp, value: (lambda f, b: bool(f and b and not f.get("bad") and unlike(f, b)))(facts.get(at.get(fp)), record(value))  # noqa: E731
        again = {at[fp]: facts[at[fp]] for fp, what, value, _, beside in rows if what == "work" and "seen" not in beside.split() and odd(fp, value)}
        facts.update({f["path"]: f for f in recognise(cfg, list(again.values()))})   # a scan without a text layer, or with a bad one
        for fp, what, value, ver, beside in rows:
            beside = beside.split()
            if what == "not":
                s.fixes[fp] = (how, None, None, "")
                no[fp] = (value or "draft", how, day)
                s.aside[fp] = value or "draft"
                seen.pop(fp, None)
            elif what == "unsure":
                seen.setdefault(fp, {"v": RULES, "why": "", "hint": []})["eye"] = day
            elif what == "work":
                b, f = record(value), facts.get(at.get(fp))
                if b and f and f.get("bad") == "crash or timeout":   # the eye read what the machine could not get through
                    with open(at[fp], "rb") as o:
                        f = {"fp": content_hash(o.read())[:16], "pages": b["pages"], "text": "i", "marks": ""}
                if not b or broken(b) or not f or f.get("bad") or f["fp"] != fp:
                    say(f"{fp}: " + ("no bibliography knows this number" if not b else "the record has broken letters" if broken(b) else "the file cannot be read here"))
                    left += 1
                    continue
                if "seen" not in beside and unlike(f, b):
                    say(f"{fp}: neither the title nor an author of this record is on the first pages. Look at the file again; if the record is right, write `seen` in the fifth field")
                    left += 1
                    continue
                s.fixes[fp] = (how + "-record" if "record" in beside and how == "eye" else how, b, f, ver or "published")
                seen.pop(fp, None)
                if fp in notes:   # once put aside as no paper
                    no[fp] = ("undo", how, day)
        s.own = {**dict(Tables(cfg.library).machines.get(machine_id(), ["", {}])[1]), **s.own}
        trouble = publish(cfg, s, say, by=" " + how + (" " + by if by else ""))
        if not any(x.startswith("not ") for x in trouble):
            note_not_papers(cfg, no)
            store(seen_file, seen)
            s.save()
            mirror(cfg, queue_of(cfg))
        trouble += [f"{left} lines were not taken"] * bool(left)
        for x in trouble:
            say("⚠️ " + x)
        return 1 if trouble else 0


def queue_of(cfg):
    """What waits for an eye: first the works whose number is known and that have no confirmed copy, then the rest of what stands in a folder of literature."""
    t = Tables(cfg.library)
    held, known = {i.split(":", 1)[1] for w in t.works.values() for i in w["ids"].split()}, {fp for fp, _ in t.copies}
    lit, free = set(), set()
    for fp, kind, _ in load(os.path.join(cfg.state, "dropbox.json"), {}).get("files", {}).values():
        lit |= {fp} if kind == "l" else set()
        free |= {fp} if kind != "x" else set()
    D, prints = nfc(os.path.join(cfg.home, "Dropbox")) + os.sep, Prints(cfg)
    for root in cfg.roots:   # a folder of literature beside Dropbox, as in a repository: the listing of Dropbox does not know it
        if os.path.isdir(root) and not (nfc(root) + os.sep).startswith(D):
            lit |= {prints.of(p) for p in walk(root, cfg.skip) if on_disk(p) == "disk" and not cfg.out(nfc(os.path.relpath(p, cfg.home)))}
    rows, notes = [], not_papers(cfg) or {}
    for fp, r in load(os.path.join(cfg.state, "read.json"), {}).items():
        if fp in notes or not r["v"] and fp not in free:   # never read, and it stands only where a name closes it: no eye comes there
            continue
        if fp not in known and r.get("eye"):
            rows.append((9, "an eye could not tell", fp))
        elif fp not in known and (r["hint"] or fp in lit):
            rows.append(((1 if not any(n in held for n in r["hint"]) else 2) if r["hint"] else 3, r["why"], fp))
    return sorted(rows)


# ---------------------------------------------------------------- selftest

class Fake:
    """The change list of Dropbox, played over a folder on this disk."""

    def __init__(self, root):
        self.root, self.log, self.state, self.asked, self.void, self.dead = root, [], {}, [], False, False
        self.sync()

    def sync(self):
        """Compare the folder with the last look; a folder that went is named alone, as the API does."""
        now, dirs = {}, set()
        for d, ds, fs in os.walk(self.root):
            r = "" if d == self.root else "/" + os.path.relpath(d, self.root)
            dirs.add(r)
            for f in fs:
                with open(os.path.join(d, f), "rb") as h:
                    now[r + "/" + f] = content_hash(h.read())
        told = set()
        for p in sorted(set(self.state) - set(now)):
            q = p
            while os.path.dirname(q) not in dirs and os.path.dirname(q) != "/":
                q = os.path.dirname(q)
            if q not in told:
                self.log.append({".tag": "deleted", "name": os.path.basename(q), "path_lower": q.lower(), "path_display": q})
                told.add(q)
        self.log += [self.entry(p, h) for p, h in sorted(now.items()) if self.state.get(p) != h]
        self.state = now

    @staticmethod
    def entry(p, h):
        return {".tag": "file", "name": os.path.basename(p), "path_lower": p.lower(), "path_display": p, "content_hash": h}

    def call(self, what, body):
        self.asked.append(body.get("path", ""))
        if self.dead:
            raise OSError("no answer")
        if what.endswith("continue"):
            top, _, n = body["cursor"].rpartition("|")
            if self.void:
                self.void = False
                return {"error": '{"error_summary": "reset/"}'}
            return {"entries": [e for e in self.log[int(n):] if (e["path_lower"] + "/").startswith(top + "/")], "cursor": f"{top}|{len(self.log)}", "has_more": False}
        if not body["recursive"]:
            return {"entries": [{".tag": "folder", "name": x, "path_lower": "/" + x.lower(), "path_display": "/" + x} for x in sorted(os.listdir(self.root)) if os.path.isdir(os.path.join(self.root, x))], "cursor": "", "has_more": False}
        return {"entries": [self.entry(p, h) for p, h in self.state.items() if p.lower().startswith(body["path"] + "/")], "cursor": f"{body['path']}|{len(self.log)}", "has_more": False}


def one_machine(make, box, origin, m, rounds):
    """One of several machines that write at the same time: in each round a new work, and a place that only this machine has."""
    os.environ["LITERATURE_TABLES_MACHINE"] = f"m-{m}"
    cfg = make(f"at once {m}")
    for r in range(rounds):
        fp = hashlib.sha256(f"{m} {r}".encode()).hexdigest()[:16]
        s = Sight(cfg, "2026-01-09", call=box.call)
        align(cfg, s.say)
        s.look()
        s.own = dict(Tables(cfg.library).machines.get(f"m-{m}", ["", {}])[1], **{f"down/{r}.pdf": fp})
        both = r % 3 == 0   # sometimes all machines find the same work, each in its own file
        rec = {"inspire": "", "titles": [f"Work {r} of {'all' if both else m}"], "authors": ["Test, A."], "more": False, "pubs": [], "year": "2020", "arxiv": [], "doi": [f"10.1000/{'all' if both else m}.{r}"], "isbn": [], "kind": "article", "src": "crossref"}
        s.found = [(rec, {"fp": fp, "pages": 3, "text": "t", "marks": 0}, "published", "doi")]
        if publish(cfg, s, s.say, wait=0.05):
            os._exit(1)
        s.save()
    os._exit(0)


def daily_test(t, ok, files, fake, rounds):
    """update: Dropbox, repositories, the machine's own files, and several machines at once."""
    os.environ.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.org", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.org")
    cloud, origin, first = os.path.join(t, "cloud"), os.path.join(t, "origin.git"), os.path.join(t, "first")
    for d in ("Texts", "Private things", "Else"):
        os.makedirs(os.path.join(cloud, d))
    for cmd in (["init", "-q", "--bare", "-b", "main", origin], ["clone", "-q", origin, first]):
        subprocess.run(["git", *cmd], capture_output=True, check=True)
    with open(os.path.join(first, "README.md"), "w", encoding="utf-8") as f:
        f.write("tables\n")
    for cmd in (["add", "."], ["commit", "-q", "-m", "start"], ["push", "-q", "origin", "HEAD:main"]):
        subprocess.run(["git", "-C", first, *cmd], capture_output=True, check=True)

    def make(name):
        home = os.path.join(t, name)
        os.makedirs(os.path.join(home, "Claude"), exist_ok=True)
        os.makedirs(os.path.join(home, "down"), exist_ok=True)
        if not os.path.exists(os.path.join(home, "Dropbox")):
            os.symlink(cloud, os.path.join(home, "Dropbox"))
        c = Config({"library": os.path.join(home, "Claude", "tables"), "library_url": origin, "library_state": os.path.join(home, "state"), "library_mirror": os.path.join(home, "Dropbox", "copy"), "machine_name": name, "literature_dirs": "texts|refs",
                    "roots": [os.path.join(home, "Dropbox", "Texts")], "numbered_roots": [os.path.join(home, "down")], "skip_dirs": "^private", "dropbox_outside": True, "page_out": r"manuscript (?:number|id|no\.)", "letter_out": r"^\s*dear\s+\S", "name_out": {"any": "応募"}, "workers": 1})
        c.home = home
        return c
    put_ = lambda k, to: (os.makedirs(os.path.dirname(os.path.join(cloud, to)), exist_ok=True), shutil.copy(files[k], os.path.join(cloud, to)))  # noqa: E731
    for k, to in {"stamp": "Texts/2101.00001v2.pdf", "doi": "Texts/walks.pdf", "slides": "Texts/talk 2101.00001.pdf", "figure": "Texts/plot.pdf", "draft": "Texts/draft.pdf", "contents": "Else/some.pdf", "elsewhere": "Else/2202.00002.pdf", "jref": "Private things/2101.00001.pdf"}.items():
        put_(k, to)
    shutil.copy(files["doi"], os.path.join(cloud, "Texts", "応募 walks.pdf"))
    os.environ["LITERATURE_TABLES_MACHINE"] = "m-1"
    box, one, quiet = Fake(cloud), make("one"), lambda *_: None
    os.makedirs(os.path.join(one.mirror, "控え"))
    put(os.path.join(one.mirror, "控え", "not-papers.m-0.tsv"), "fp\tkind\thow\twhen\n")
    shutil.copy(files["springer"], os.path.join(one.home, "down", "2101.00001v3.pdf"))
    shutil.copy(files["contents"], os.path.join(one.home, "down", "bill.pdf"))
    commits = lambda: int(git(origin, "rev-list", "--count", "main"))  # noqa: E731
    run = lambda c, day, **k: update(c, day, say=k.pop("say", quiet), call=box.call, get=fake, **k)  # noqa: E731
    said = []
    r = run(one, "2026-01-01", say=said.append)
    x = Tables(one.library)
    ok("the first day: what is confirmed gets its place, elsewhere only files with a number in the name are opened", r == 0 and sorted(x.places["dropbox"]) == ["Else/2202.00002.pdf", "Texts/2101.00001v2.pdf", "Texts/walks.pdf"] and list(x.machines["m-1"][1]) == ["down/2101.00001v3.pdf"])
    note = table(os.path.join(one.mirror, "控え", "not-papers.m-1.tsv"))
    ok("the balance holds, and a figure is noted by its fingerprint only", [int(x.counts["dropbox"][k]) for k in COLUMNS["counts"][1:]] == [8, 3, 1, 2, 1, 1] and len(note) == 1 and all(re.fullmatch("[0-9a-f]{16}", r["fp"]) for r in note))
    asked, plain = list(box.asked), Config(dict(one.d, dropbox_outside=False))
    plain.home = one.home
    box.asked.clear()
    narrow = Box(plain, box.call)
    narrow.s = {}
    narrow.update("2026-01-01")
    ok("without the owner's setting only the folders of literature are listed", sorted(set(box.asked)) == ["", "/texts"])
    box.asked = asked
    ok("a folder to stay out of is never listed", not any("private" in p.lower() for p in box.asked))
    state = "".join(open(os.path.join(one.state, f), encoding="utf-8").read() for f in os.listdir(one.state) if f.endswith(".json"))
    ok("what this machine keeps has no names", not re.search("walks|draft|talk|plot|bill|Else", state))
    n = commits()
    ok("pushed once; a second look the same day and the next day makes no commit", n == 2 and run(one, "2026-01-01") == 0 and run(one, "2026-01-02") == 0 and commits() == n)
    os.makedirs(os.path.join(cloud, "Else", "new"))
    shutil.move(os.path.join(cloud, "Texts", "walks.pdf"), os.path.join(cloud, "Else", "new", "w.pdf"))
    box.sync()
    run(one, "2026-01-03")
    x = Tables(one.library)
    ok("a file that moved out of the folders keeps its place in the tables", "Else/new/w.pdf" in x.places["dropbox"] and "Texts/walks.pdf" not in x.places["dropbox"] and not x.gone)
    import fitz
    p = os.path.join(cloud, "Texts", "2101.00001v2.pdf")
    d = fitz.open(p)
    for g in d:
        for a in g.search_for("arXiv:2101"):
            g.add_redact_annot(a + (-50, -5, 400, 5))
        g.apply_redactions()
    d.save(p + "x")
    os.replace(p + "x", p)
    box.sync()
    run(one, "2026-01-04")
    x = Tables(one.library)
    fp = x.places["dropbox"]["Texts/2101.00001v2.pdf"]
    ok("a file that was written into stays the same work", any(k[0] == fp and r["how"] == "path" and r["ver"] == "arXiv v2" for k, r in x.copies.items()))
    os.unlink(os.path.join(cloud, "Else", "2202.00002.pdf"))
    box.sync()
    run(one, "2026-01-05")
    a = Tables(one.library).gone
    put_("elsewhere", "Texts/back.pdf")
    box.sync()
    run(one, "2026-01-06")
    ok("the last copy of a work that goes is noted, and the note goes when it is back", list(a) == ["arXiv:2202.00002"] and a["arXiv:2202.00002"]["place"] == "dropbox:Else/2202.00002.pdf" and not Tables(one.library).gone)
    for k in range(205):
        put_("old title", f"Texts/many/{k}.pdf")
    box.sync()
    run(one, "2026-01-07")
    many = len(Tables(one.library).places["dropbox"])
    shutil.rmtree(os.path.join(cloud, "Texts", "many"))
    box.sync()
    run(one, "2026-01-08", say=said.append)
    kept, told = len(Tables(one.library).places["dropbox"]), any("held back" in str(l) for l in said)
    run(one, "2026-01-15")
    ok("a folder that goes with more than 200 places is held back for a week, then believed", many > 205 and kept == many and told and len(Tables(one.library).places["dropbox"]) == many - 205)
    asked = len(box.asked)
    put_("springer", "Texts/put today.pdf")
    run(one, "2026-01-15")
    ok("Dropbox is asked once a day; a file put there later the same day is found on this disk", len(box.asked) == asked and "Texts/put today.pdf" in Tables(one.library).places["dropbox"])
    box.sync()
    x = Tables(one.library)
    wrong, draft = x.places["dropbox"]["Texts/back.pdf"], content_hash(open(files["draft"], "rb").read())[:16]
    settle(one, [f"{wrong}\tnot\tdraft\n", f"{draft}\twork\t10.1000/rods.7\n"], "eye", "window", "2026-01-15", quiet, box.call, fake)
    y = Tables(one.library)
    ok("an eye takes out what the machine let in, and lets in what it could not", "arXiv:2202.00002" in x.works and "arXiv:2202.00002" not in y.works and wrong not in y.places["dropbox"].values() and y.copies[(draft, "doi:10.1000/rods.7")]["how"] == "eye" and y.places["dropbox"]["Texts/draft.pdf"] == draft and problems(y, one) == [])
    copy = content_hash(open(files["springer"], "rb").read())[:16]
    many = sum(1 for _, w in y.copies if w == "arXiv:2101.00001")
    settle(one, [f"{copy}\twork\t" + json.dumps({"titles": ["Quantum walks on a curved lattice"], "authors": ["AuthorA, X.", "Second, Zoe"], "arxiv": ["2101.00001"], "year": "2022"}) + "\tarXiv v3\n"], "eye", "", "2026-01-15", quiet, box.call, fake)
    y = Tables(one.library).works["arXiv:2101.00001"]
    told = subprocess.run([sys.executable, "-I", os.path.join(one.library, "search.py"), "second", "2022"], capture_output=True, text=True, check=False).stdout
    ok("what an eye read on the title page stands in the line of a work with other copies, and is found by the second name", many > 1 and y["authors"] == "AuthorA, X.; Second, Zoe" and "doi:10.1000/walks.1" in y["ids"] and "手元の論文 1 件" in told)
    put_("old title", "Texts/応募 old.pdf")
    box.sync()
    run(one, "2026-01-15")
    shut, free = (content_hash(open(files[k], "rb").read())[:16] for k in ("old title", "contents"))
    was = load(os.path.join(one.state, "read.json"), {})
    x = load(os.path.join(one.state, "dropbox.json"), {})
    x["files"].update({"n1": [shut, "x", ""], "n2": [free, "o", ""]})
    store(os.path.join(one.state, "dropbox.json"), x)
    store(os.path.join(one.state, "read.json"), dict(was, **{fp: {"v": 0, "why": "", "hint": ["2101.00001"]} for fp in (shut, free, "0" * 16)}))
    q = [fp for _, _, fp in queue_of(one)]
    ok("what stands only where a name closes it, or nowhere, does not wait in the queue", free in q and shut not in q and "0" * 16 not in q)
    shelf = os.path.join(one.home, "shelf")
    os.makedirs(shelf)
    shutil.copy(files["contents"], os.path.join(shelf, "no mark.pdf"))
    store(os.path.join(one.state, "read.json"), dict(was, **{free: {"v": RULES, "why": "no mark on the pages", "hint": []}}))
    q = []
    for more in ([], [shelf]):
        one.roots += more
        q.append(free in [fp for _, _, fp in queue_of(one)])
    one.roots.remove(shelf)
    shutil.rmtree(shelf)
    ok("a paper without a mark waits for an eye also where its folder of literature lies outside Dropbox", q == [False, True])
    store(os.path.join(one.state, "read.json"), was)
    for k in ("n1", "n2"):
        x["files"].pop(k)
    store(os.path.join(one.state, "dropbox.json"), x)
    run(one, "2026-01-15")
    ok("and the machine does not bring it back", "arXiv:2202.00002" not in Tables(one.library).works)
    settle(one, [f"{wrong}\twork\t2202.00002\tarXiv v1\n"], "owner", "", "2026-01-15", quiet, box.call, fake)
    settle(one, [f"{wrong}\tnot\tdraft\n"], "eye", "", "2026-01-15", quiet, box.call, fake)
    settle(one, [f"{copy}\twork\t" + json.dumps({"titles": ["Quantum w\ufffdlks"], "authors": ["AuthorA, X."], "arxiv": ["2101.00001"], "year": "2022"}) + "\tarXiv v3\n"], "eye", "", "2026-01-15", said.append, box.call, fake)
    ok("a record with broken letters is not taken", any("broken letters" in str(x) for x in said) and not any("\ufffd" in v for r in Tables(one.library).works.values() for v in r.values()))
    got = {}
    ask(["10.1000/broken.1"], got, lambda u: {"message": {"items": [{"DOI": "10.1000/broken.1", "title": ["Zur Theorie"], "author": [{"family": "G\ufffdnther"}]}]}} if "crossref" in u else {"hits": {"hits": []}})
    ok("nor one that a bibliography sends", got == {"10.1000/broken.1": None})
    settle(one, [f"{copy}\twork\t2101.00001\tpreprint\trecord\n"], "eye", "", "2026-01-15", quiet, box.call, fake)
    ok("what an eye laid beside a public record says so", [r["how"] for (f, _), r in Tables(one.library).copies.items() if f == copy] == ["eye-record"])
    other, rows = "2202.00002", lambda: {(w, r["how"]) for (f, w), r in Tables(one.library).copies.items() if f == copy}  # noqa: E731
    was_, r = rows(), []
    said.clear()
    for more in ("", "\trecord", "\trecord seen"):
        r.append((settle(one, [f"{copy}\twork\t{other}\tpreprint{more}\n"], "eye", "", "2026-01-15", said.append, box.call, fake), rows() == was_))
    ok("a record of which nothing stands on the first pages is not taken, unless the eye says it has read it there", r == [(1, True), (1, True), (0, False)] and rows() == {("arXiv:2202.00002", "eye-record")} and sum("neither the title nor an author" in str(x) for x in said) == 2)
    told_ = []
    odd, two = beside_pages(one, "2026-01-15", told_.append)
    ok("and the whole table can be laid beside its pages: that row is named, no other", odd == [(copy, "arXiv:2202.00002")] and two == [] and any(copy in x for x in told_))
    settle(one, [f"{copy}\twork\t2101.00001\tpreprint\trecord\n"], "eye", "", "2026-01-15", quiet, box.call, fake)
    fresh = os.path.join(cloud, "Texts", "once aside.pdf")
    with open(files["springer"], "rb") as i, open(fresh, "wb") as o:
        o.write(i.read() + b"\n% another\n")
    with open(fresh, "rb") as i:
        fresh = content_hash(i.read())[:16]
    aside_ = []
    for what in ("not\tdraft", "work\t2101.00001\tpreprint"):
        settle(one, [f"{fresh}\t{what}\n"], "eye", "", "2026-01-15", quiet, box.call, fake)
        aside_.append((fresh in not_papers(one), fresh in {f for f, _ in Tables(one.library).copies}))
    ok("what was put aside and then entered does not stay among the papers that are none", aside_ == [(True, False), (False, True)] and rows() == was_)
    ok("one work in two rows is named", one_work_twice(type("T", (), {"works": {k: {"title": a, "authors": n} for k, a, n in (("doi:1", "The Theory of X. Vol. 1", "W, S."), ("isbn:2", "The theory of X. Vol. 1", "W, S."), ("isbn:3", "The theory of X. Vol. 2", "W, S."), ("isbn:4", "The theory of X. Vol. 1", "V, S."))}})) == [["doi:1", "isbn:2"]])
    ok("the owner's word stands over the eye's", next(r["how"] for (f, _), r in Tables(one.library).copies.items() if f == wrong) == "owner")
    box.dead = True
    b = Tables(one.library).places["dropbox"]
    said.clear()
    run(one, "2026-01-16", say=said.append)
    ok("a day without an answer from Dropbox takes nothing away", Tables(one.library).places["dropbox"] == b and any("does not answer" in str(l) for l in said))
    n = []
    for what in ("unsure\t", "not\tdraft"):
        settle(one, [f"{free}\t{what}\n"], "eye", "", "2026-01-16", quiet, box.call, fake)
        n.append([int(Tables(one.library).counts["dropbox"][k]) for k in ("listed", "not-paper", "undecided-lit", "undecided-other")])
    ok("but what an eye decides on that day moves the balance", n[1][0] == n[0][0] and n[1][1] == n[0][1] + 1 and sum(n[1][2:]) == sum(n[0][2:]) - 1)
    box.dead = False
    d = fitz.open(files["elsewhere"])
    for g in d:
        for a in g.search_for("arXiv:2202"):
            g.add_redact_annot(a + (-9, -5, 400, 5))
        g.apply_redactions()
    d.embfile_add("fill", os.urandom(20000))
    d.save(os.path.join(cloud, "Texts", "2202.00002.pdf"))
    box.sync()
    kb = os.path.getsize(os.path.join(cloud, "Texts", "2202.00002.pdf")) // 1024
    here = content_hash(open(os.path.join(cloud, "Texts", "2202.00002.pdf"), "rb").read())[:16]
    record = lambda url: f'<version version="v3"><size>{kb}kb</size></version>' if "oai2" in url else fake(url)  # noqa: E731
    how = lambda: {r["how"] + " " + r["ver"] for (f, _), r in Tables(one.library).copies.items() if f == here}  # noqa: E731
    update(one, "2026-01-16", say=quiet, call=box.call, get=record)
    no = how()
    one.d.update(size_evidence=True, own_author="^Stat")
    store(os.path.join(one.state, "read.json"), {})
    update(one, "2026-01-16", say=quiet, call=box.call, get=record)
    own = how()
    one.d.update(own_author="^Nobody")
    store(os.path.join(one.state, "read.json"), {})
    update(one, "2026-01-16", say=quiet, call=box.call, get=record)
    ok("the size lets a file in only if the settings say so, and not a paper by the owner", no == own == set() and how() == {"size arXiv v3"})
    seen = {"squash": squash("Means of many things Ann Stat"), "form": "", "size": 5000, "big": ""}
    mine = {"titles": ["Means of many things"], "authors": ["Stat, Ann"], "arxiv": ["2202.00002"], "year": "2022", "pubs": [], "doi": []}
    one.d.update(own_author="^Stat")
    page_ = lambda five, *names, title="Modern views of the quantum theory of light": unlike({"five": five}, {"titles": [title], "authors": list(names)})  # noqa: E731
    ok("half of the title, or one of the first three names as a word, is enough; a short name inside another word is not", [page_("Modern views of quantum light"), page_("by Ann Ito", "Ito, A."), page_("the criterion of Mitosis", "Ito, A."), page_("G\u00fcnther-\nSmith", "Gunther-Smith, A."), page_("by D. Four", "One, A.", "Two, B.", "Three, C.", "Four, D."), page_("", "Ito, A.")] == [False, False, True, False, True, True])
    ok("the owner's own manuscript without a mark is a draft", Sight(one, "2026-01-16").unmarked(seen, [mine], ("undecided", ""), fake) == ("not", "draft"))
    one.d.update(own_author="^Nobody")
    ok("somebody else's waits", Sight(one, "2026-01-16").unmarked(seen, [mine], ("undecided", ""), fake) == ("undecided", ""))
    st = os.path.join(t, "mending")
    os.makedirs(st)
    at_ = lambda d, h=12: dt.datetime(2026, 3, d, h)  # noqa: E731

    def told(now, trouble=None, **last):
        store(os.path.join(st, "last.json"), last)
        store(os.path.join(st, "trouble.json"), trouble or {})
        return behind(st, now)
    fine = ("", "")
    ok("a machine that never mended says nothing", behind(os.path.join(t, "nowhere"), at_(9)) == fine and told(at_(9)) == fine)
    every = dict(daily="2026-02-01", tried="2026-03-09T09:00")
    a_ = told(at_(9), {"day": "2026-03-09", "lines": ["origin does not answer"]}, all="2026-03-06", **every)
    ok("a daily mending that has failed for three days is told with its reason", "3 日止まっている" in a_[0] and "3/6" in a_[0] and "origin does not answer" in a_[0] and not a_[1])
    ok("of yesterday or two days ago it is not", [told(at_(9), {"day": "2026-03-09", "lines": ["x"]}, all=d, **every) for d in ("2026-03-08", "2026-03-07")] == [fine, fine])
    ok("one that is at work after days without a window is not called stopped, one that fell silent is", told(at_(9, 10), all="2026-03-01", **every) == fine and "残っていない" in told(at_(9, 12), all="2026-03-01", **every)[0])
    store(os.path.join(st, "trouble.json"), {})
    store(os.path.join(st, "last.json"), {"all": "2026-03-01", "daily": "2026-02-01", "tried": "2026-03-01T08:00", "first": "2026-03-01T08:00"})
    heard, where = [], type("C", (), {"state": st})
    for h in range(24, 24 * 9):   # a window every hour, and each run ends without a word
        now = dt.datetime(2026, 3, 1) + dt.timedelta(hours=h)
        began(where, now.date().isoformat(), now)
        heard.append(bool(behind(st, now + dt.timedelta(minutes=5))[0]))
    ok("a run that hangs is told also where a window opens every hour, from the third day on", heard == [False] * 48 + [True] * 144)
    ok("nor is an old reason given for a new stop", "残っていない" in told(at_(9, 12), {"day": "2026-02-20", "lines": ["old"]}, all="2026-03-01", **every)[0])
    ok("one that does not start any more is told", "3/4 から始まっていない" in told(at_(9), all="2026-03-04", daily="2026-02-01", tried="2026-03-04T09:00")[0])
    ok("one that never once came through is told too", "まだ 1 度も直せていない" in told(at_(9), {"day": "2026-03-09", "lines": ["no python3"]}, daily="2026-03-02", tried="2026-03-09T09:00")[0])
    a_ = told(at_(9), all="2026-03-04")
    ok("without a daily mending only somebody who found nothing hears of it", not a_[0] and "3/4 が最後" in a_[1])
    told(at_(9), {"day": "2026-03-09", "lines": ["origin does not answer"]}, all="2026-03-04", **every)
    say_ = lambda *q: subprocess.run([sys.executable, "-I", os.path.join(one.library, "search.py"), *q], capture_output=True, text=True, check=False, env=dict(os.environ, LITERATURE_TABLES_STATE=st)).stdout  # noqa: E731
    ok("the search beside the tables says it in both answers, and not among paths", all("止まっている" in say_(*q) for q in (["walks"], ["nobody", "1800"])) and "止まっている" not in say_("--path", "walks"))
    b = Tables(one.library).places["dropbox"]
    box.void = True
    run(one, "2026-01-17")
    ok("a void cursor means a full listing", Tables(one.library).places["dropbox"] == b)
    with open(os.path.join(one.library, "works.tsv"), "a", encoding="utf-8") as f:
        f.write("half written")
    with open(os.path.join(one.library, "note.md"), "w", encoding="utf-8") as f:
        f.write("mine")
    r = run(one, "2026-01-18")
    ok("a working tree that somebody left dirty is set aside, not lost, and does not stop the day", r == 0 and problems(Tables(one.library), one) == [] and any(x == "note.md" for _, _, fs in os.walk(os.path.join(one.state, "aside")) for x in fs))
    os.environ["LITERATURE_TABLES_MACHINE"] = "m-2"
    two, n = make("two"), commits()
    box.dead = True
    run(two, "2026-01-17")
    kept = Box(one)
    kept.s["full"] = "2000-01-01"
    n_files = len(kept.s["files"])
    try:
        kept.update("2026-01-17")
    except (OSError, KeyError):
        pass
    ok("without a key, or without an answer, the old listing stays", n_files > 3 and len(kept.s["files"]) == n_files)
    ok("nor on the first day of a new machine", Tables(two.library).places == Tables(one.library).places and not Tables(two.library).gone)
    box.dead, n = False, commits() - 1
    run(two, "2026-01-18")
    y = Tables(two.library)
    lone = os.path.join(t, "lone")
    os.makedirs(os.path.join(lone, "state"))
    store(os.path.join(lone, "c.json"), {"library": os.path.join(lone, "no library"), "library_state": os.path.join(lone, "state")})
    left = []
    for block in (False, True):
        if block:   # the run falls over before it has done anything
            shutil.rmtree(os.path.join(lone, "state"))
            os.makedirs(os.path.join(lone, "state", "lock"))
        for extra in ([], ["--daily"]):
            subprocess.run([sys.executable, os.path.abspath(__file__), "--config", os.path.join(lone, "c.json"), "update", *extra], capture_output=True, check=False, env=dict(os.environ, HOME=lone, PYTHONPATH=site.getusersitepackages()))
            left.append((sorted(load(os.path.join(lone, "state", "last.json"), {})), (load(os.path.join(lone, "state", "trouble.json"), {}).get("lines") or [""])[0][:20]))
    ok("a daily run that fails leaves its start and the reason, also when it falls over", left == [([], "not done: the reposi"), (["daily", "first", "tried"], "not done: the reposi"), ([], ""), (["daily", "first", "tried"], "the run fell over: I")])
    began(two, "2026-01-19", dt.datetime(2026, 1, 19, 8))
    x = load(os.path.join(two.state, "last.json"), {})
    began(two, "2026-01-20", dt.datetime(2026, 1, 20, 8))
    z_ = load(os.path.join(two.state, "last.json"), {})
    ok("the daily run notes its first day and its last start, and keeps the day it came through", (x["daily"], x["tried"], x["first"], x["all"]) == ("2026-01-19", "2026-01-19T08:00", "2026-01-19T08:00", "2026-01-18") and (z_["daily"], z_["tried"], z_["first"], z_["all"]) == ("2026-01-19", "2026-01-20T08:00", "2026-01-19T08:00", "2026-01-18"))
    store(os.path.join(two.state, "last.json"), dict(z_, all="2026-01-20"))
    began(two, "2026-01-21", dt.datetime(2026, 1, 21, 9))
    ok("after a run that came through the count begins anew", load(os.path.join(two.state, "last.json"), {})["first"] == "2026-01-21T09:00")
    ok("a second machine finds the same tables and adds only its own line", y.works == Tables(one.library).works and y.places == Tables(one.library).places and sorted(y.machines) == ["m-1", "m-2"] and commits() == n + 1)
    import multiprocessing
    ps = [multiprocessing.get_context("fork").Process(target=one_machine, args=(make, box, origin, m, rounds)) for m in "abc"]
    before = commits()
    for q in ps:
        q.start()
    for q in ps:
        q.join()
    end = os.path.join(t, "end")
    subprocess.run(["git", "clone", "-q", origin, end], capture_output=True, check=True)
    z, same = Tables(end), (rounds + 2) // 3
    empty = sum(1 for c in git(end, "rev-list", "HEAD").split() if not git(end, "diff-tree", "--root", "--name-only", "-r", "--no-commit-id", c).strip())
    made = [r for r in z.works.values() if "10.1000/" in r["ids"] and r["title"].startswith("Work ")]
    ok(f"three machines at once, {rounds} rounds each: no line lost, no rule broken, no empty commit", [q.exitcode for q in ps] == [0, 0, 0] and len(made) == same + 3 * (rounds - same) and all(len(z.machines[f"m-{m}"][1]) == rounds for m in "abc") and problems(z, one) == [] and empty == 0 and 0 < commits() - before <= 3 * rounds)
    del os.environ["LITERATURE_TABLES_MACHINE"]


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

        def pdf(name, lines, pages=6, wide=False, dense=True, second=()):
            d = fitz.open()
            for n in range(pages):
                g = d.new_page(width=842, height=595) if wide else d.new_page()
                for k, (size, s) in enumerate(lines if n == 0 else second if n == 1 else []):
                    g.insert_text((40, 50 + 22 * k), s, fontsize=size)
                if dense:
                    for k in range(24):
                        g.insert_text((40, 330 + (10 if wide else 18) * k), f"line {k} of page {n + 1}, which has the running words of a text about nothing", fontsize=9)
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
            "part": pdf("a/first page.pdf", [(9, "J. WALKS 3, 14 (2022)"), (16, T1), (10, "X. AuthorA"), (9, "doi: 10.1000/walks.1, one page of the six")], 2),
            "list": pdf("a/reading.pdf", [(16, "To read"), (10, "on walks:"), (9, "."), (9, "X. AuthorA, " + T1), (9, "J. Walks 3, 14 (2022), doi: 10.1000/walks.1")], 1),
            "plan": pdf("a/what next.pdf", [(16, "What to do next?"), (10, "X. AuthorA"), (9, "Recent work: " + T1), (9, "J. Walks 3, 14 (2022), doi: 10.1000/walks.1")], 8),
            "first years": pdf("a/first years.pdf", [(16, T1), (10, "X. AuthorA")], 20),
            "chapter": pdf("a/chapter.pdf", [(16, "Rods that are short"), (10, "Ivo Rod"), (9, "in: " + T3), (9, "ISBN 978-0-306-40615-7")], 12),
            "book": pdf("a/whole book.pdf", [(22, T3), (12, "Ivo Rod"), (9, "ISBN 978-0-306-40615-7")], 80),
            "note with the paper behind": pdf("a/note first.pdf", [(9, "J. RODS VOLUME 7 (1955) 88 89"), (16, "My reading notes"), (9, "on somebody's text about heat")], 5, second=[(16, T3), (10, "Ivo Rod")]),
            "headed note": pdf("a/headed.pdf", [(9, "J. RODS VOLUME 7 (1955) 88 89"), (16, "My reading notes"), (9, "on somebody's text about heat")], 5),
            "report": pdf("a/notes on it.pdf", [(16, "Reading: " + T1), (10, "X. AuthorA wrote arXiv:2101.00001v2, and this explains it")], 20),
            "photo talk": pdf("a/evening talk.pdf", [(1, " ")], 30, wide=True, dense=False),
            "upright talk": pdf("a/slides printed upright.pdf", [(24, T3), (12, "Ivo Rod"), (12, "J. Rods 7 (1955) 88")], 20, dense=False),
            "dense wide": pdf("a/two pages at once.pdf", [(9, "J. RODS  VOLUME 7  1955, 88"), (16, T3), (10, "Ivo Rod")], 3, wide=True),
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
        d = fitz.open(files["first years"])
        d[0].insert_text((20, 600), "hep-lat/9412091   20 Dec 1994", fontsize=14, rotate=90)
        d.save(files["first years"] + "x")
        os.replace(files["first years"] + "x", files["first years"])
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
        ok("a page that lists a paper is not a piece of it; a text that cites arXiv's number has no stamp", brief["list"][0] == "eye" and brief["report"][0] == "undecided")
        ok("the stamp of the first years has no version and no 'arXiv:'", F["first years.pdf"]["stamp"] == ["hep-lat/9412091", ""])
        oai = lambda _: '<version version="v1"><size>70kb</size><source_type>D</source_type></version><version version="v2"><date>y</date><size>72kb</size></version>'  # noqa: E731
        ok("a posted file without a stamp is known by its size", posted({"size": 72 * 1024 + 9}, {"arxiv": ["1"]}, oai) == "v2" and posted({"size": 73 * 1024}, {"arxiv": ["1"]}, oai) is None and posted({"size": 70 * 1024}, {"arxiv": ["1"]}, oai) is None)
        two = {"big": "Rods in a row. II. The long ones"}
        ok("the title of a correction does not stand for the paper", of_inspire({"titles": [{"title": "Author Correction: " + T1}, {"title": T1}], "publication_info": [{"journal_title": "J", "journal_volume": "9", "year": 2023}, {"journal_title": "J", "journal_volume": "3", "year": 2017}]})["titles"][0] == T1)
        whole = {"isbn:9780306406157": dict(bib["10.1000/rods.7"], isbn=["9780306406157"], kind="book", pubs=[], pages=90), "j:J.Rods,7,88": bib["10.1000/rods.7"]}
        ask1 = lambda k, key: judge(F[os.path.basename(files[k])], whole, [key])[0]  # noqa: E731
        ok("a chapter does not become the book whose number it carries, the book does", ask1("chapter", "isbn:9780306406157") != "work" and ask1("book", "isbn:9780306406157") == "work")
        ok("a journal at the edge of somebody's notes does not make them the paper", ask1("headed note", "j:J.Rods,7,88") != "work" and ask1("contents", "j:J.Rods,7,88") == "work")
        ok("nor do the paper's title and author on page 2, behind a note of one's own", ask1("note with the paper behind", "j:J.Rods,7,88") == "eye")
        nameless = {"10.1000/walks.1": dict(bib["10.1000/walks.1"], authors=[])}
        ok("a record that names no author is left to an eye, unless arXiv's stamp says what it is", judge(F["walks.pdf"], nameless)[0] == "eye" and judge(F["2101.00001v2.pdf"], {"2101.00001": nameless["10.1000/walks.1"]})[0] == "work")
        ok("a collaboration stands where the authors would", of_inspire({"titles": [{"title": T1}], "collaborations": [{"value": "WALK"}]})["authors"] == ["WALK"])
        ok("everybody on the title page of a book is named", [people(x) for x in ("[by] Ann B. Cee, Kip S. Dee [and] John Archibald Eff.", " / Yak Aha & Dan Roh.", "I.S. Gee and I.M. Aitch ; Alan Jay, editor", "edited by Sil Kay, Vit Ell and Ugo Emm.", "Val Enn, Vla Ohh, editors", "with 12 figures by the author", "")]
           == [["Cee, Ann B.", "Dee, Kip S.", "Eff, John Archibald"], ["Aha, Yak", "Roh, Dan"], ["Gee, I.S.", "Aitch, I.M."], ["Kay, Sil", "Ell, Vit", "Emm, Ugo"], ["Enn, Val", "Ohh, Vla"], [], []])
        shelf = {"title": T3, "publish_date": "May 1973", "authors": [{"name": "Ivo Rod"}, {"name": "Institute of Rods"}], "by_statement": "Ivo Rod, Una Bar.", "subtitle": "a first course (Texts on rods)", "number_of_pages": 80}
        book = {}
        look_up([F["whole book.pdf"]], book, lambda u: {"ISBN:9780306406157": shelf} if "openlibrary" in u else {"message": {"items": []}})
        ok("also where the library's list stops after the first", book["isbn:9780306406157"]["authors"] == ["Rod, Ivo", "Bar, Una"] and book["isbn:9780306406157"]["src"] == "openlibrary" and book["isbn:9780306406157"]["titles"] == [T3 + ": a first course", T3])
        he = lambda e: header({"edge": e})  # noqa: E731
        ok("the edge of a page gives journal, volume and page", he("PHYSICAL REVIEW D VOLUME 50, NUMBER 6 15 SEPTEMBER 1994 3874 3875")[:2] == ("Phys.Rev.D", "50") and he("PHYSICAL REVIEW D VOLUME 50, NUMBER 6 15 SEPTEMBER 1994 3874 3875")[2][0] == 3874 and he("Nuclear Physics B267 (1986) 181-202 182")[:2] == ("Nucl.Phys.B", "267") and he("Nuclear Physics B267 (1986) 181-202 182")[2][0] == 181
           and he("Volume 111B, number 4 PHYSICS LETTERS 22 April 1982 98 99")[:2] == ("Phys.Lett.B", "111") and he("the running text of 1994") is None)
        found = look_up([dict(F["person1961.pdf"], edge="J. MATH. PHYS. 12 (1961) 345 346")], {}, lambda u: {"hits": {"hits": [{"metadata": dict(B, publication_info=[{"journal_title": "J.Math.Phys.", "journal_volume": "12", "page_start": "345", "year": 1961}])}]}} if "J.Math.Phys.%2C12%2C345" in u else None)
        ok("and by them the record, without sending a title", list(found.values()) == [["j:J.Math.Phys.,12,345"]])
        ok("part II is not taken for part I", another_part(two, {"titles": ["Rods in a row. 1. The short ones"]}) and not another_part(two, {"titles": ["Rods in a row. 2. The long ones"]}) and not another_part(two, {"titles": ["Rods in a row"]}))
        ok("nor is a plan by the same author that lists the paper", brief["plan"][0] == "eye")
        ok("wide pages are never entered by the machine", brief["photo talk"][0] in ("undecided", "not") and brief["dense wide"][0] == "eye")
        ok("nor pages with hardly any words, unless they are stamped", brief["upright talk"][0] == "eye")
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
            for n in range(5):
                g.new_page().insert_image(g[n].rect, pixmap=d[n].get_pixmap(dpi=200))
            g.save(os.path.join(t, "scan.pdf"))
            f = read_all(cfg, [os.path.join(t, "scan.pdf")])
            w = fitz.open()
            for n in range(3):
                w.new_page(width=842, height=595).insert_image(w[n].rect, pixmap=fitz.open(files["dense wide"])[n].get_pixmap(dpi=200))
            w.save(os.path.join(t, "book.pdf"))
            one = pdf("one image.pdf", [(24, "A single page")], 1, dense=False)
            w = fitz.open()
            w.new_page().insert_image(w[0].rect, pixmap=fitz.open(one)[0].get_pixmap(dpi=200))
            w.save(os.path.join(t, "one.pdf"))
            os.unlink(one)
            h = read_all(cfg, [os.path.join(t, "book.pdf"), os.path.join(t, "one.pdf")])
            calls = lambda: {judge(x, bib, n)[0] for x in h for n in (["10.1000/rods.7"], [])}  # noqa: E731
            before = calls()   # recognise() writes into what it is given
            recognise(cfg, h)
            ok("a book copied two pages at a time, and a page that is an image, are never called slides or figures: not before the letters are recognised", "not" not in before)
            ok("nor after", "not" not in calls())
            ok("a book's number is read whatever dash and word stand in it", [re.sub(r"[^\dX]", "", x) for x in ISBN.findall(
                "ISBN 978\u20130\u2013306\u201340615\u20137 ISBN (hardcover): 978-0-306-40615-7 ISBN-10: 0\u2013306\u201340615\u20132 (pbk. : acid-free) ISBN 978 0 306 40615 7")] == ["9780306406157"] * 2 + ["0306406152", "9780306406157"])
            if all(map(djvu_tool, ("ddjvu", "djvused", "djvutxt", "c44", "djvm"))):   # a book in the other format of scans
                leaf = []
                for k in range(15):
                    w = fitz.open()
                    w.new_page().insert_text((60, 90 + 40 * k), f"Leaf {k + 1}", fontsize=30)
                    w[0].get_pixmap(dpi=60).save(os.path.join(t, "leaf.ppm"))
                    leaf.append(os.path.join(t, f"leaf{k}.djvu"))
                    subprocess.run([djvu_tool("c44"), os.path.join(t, "leaf.ppm"), leaf[-1]], check=True, capture_output=True)
                book = os.path.join(t, "a book.djvu")
                subprocess.run([djvu_tool("djvm"), "-c", book, *leaf], check=True, capture_output=True)
                text = os.path.join(t, "leaf.txt")
                with open(text, "w", encoding="utf-8") as o:
                    o.write("select 2\nset-txt\n(page 0 0 500 500 \"Rods and their films\")\n.\nsave\n")
                subprocess.run([djvu_tool("djvused"), book, "-f", text], check=True, capture_output=True)
                x = recognise(cfg, read_all(cfg, [book]))[0]
                ok("a DjVu file is read: its pages are counted and its own text is taken", not x.get("bad") and x["pages"] == 15 and x["text"] == "i" and "Rods and their films" in x["raw"][1] and not x["raw"][0].strip())
                ok("and its pages 1, 2 and the last are read as images", not recogniser(cfg) or [squash(z) for z in (*x["ocr"][:2], x["ocr_end"])] == ["leaf1", "leaf2", "leaf15"])
                draw(book, 1, os.path.join(t, "leaf.png"))
                two = fitz.Pixmap(os.path.join(t, "leaf.png"))
                draw(book, 2, os.path.join(t, "leaf.png"))
                ok("and the page asked for is the one that is drawn", two.samples != fitz.Pixmap(os.path.join(t, "leaf.png")).samples)
            if recogniser(cfg):
                w = fitz.open()
                w.new_page().insert_text((60, 200), "不確定性原理と量子測定の理論", fontsize=24, fontname="japan")
                g = w[0].get_pixmap(dpi=150)
                w = fitz.open()
                w.new_page().insert_image(fitz.Rect(0, 0, 595, 842), pixmap=g)
                w.save(os.path.join(t, "japanese.pdf"))
                x = recognise(cfg, read_all(cfg, [os.path.join(t, "japanese.pdf")]))[0]
                ok("so is one in Japanese", x["text"] == "i" and not unlike(x, {"titles": ["不確定性原理と量子測定の理論"], "authors": []}))
            ok("a scan without a text layer is read as an image", not f[0].get("bad") and not f[0]["sparse"] and judge(f[0], bib, ["10.1000/film.2"])[0] == "undecided" and judge(recognise(cfg, f)[0], bib, ["10.1000/film.2"])[0] == "work")
        ok("a figure is a figure, and a file that only cites a number is not that paper", brief["figure"] == ("not", "fig") and brief["mention"][0] == "undecided")
        ok("only numbers were sent out", sent and not re.search("Walks|Person|Rod,|lattice|film(?!\\.2)", " ".join(re.sub(r"10\.1000/\S+", "", s) for s in sent)))
        os.makedirs(os.path.join(t, "down"))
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
        ok("the counts say how many wait, and what the name closed", [int(tb.counts["dropbox"][k]) for k in COLUMNS["counts"][1:]] == [32, 11, 0, 20, 0, 1])
        ok("what waits stands in the queue without a name, those without any copy first", [q[0] for q in queue] == sorted(q[0] for q in queue) and len(queue) == 20 and all(re.fullmatch("[0-9a-f]{16}", q[2]) for q in queue))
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
        ok("nothing found is not 'not here'", "とは言えない" in asked("Koopman", "1931") and "未判定 20 個" in asked("Koopman", "1931"))
        ok("search.py answers alone, with the standard library", asked("magnetic", "film", script=True) == asked("magnetic", "film"))
        first = mirror(cfg, queue)
        ok("the copy in Dropbox has the same files and answers the same", first > 5 and same_as_mirror(cfg)[0] == 0 and mirror(cfg, queue) == 0 and subprocess.run([sys.executable, "-I", os.path.join(cfg.mirror, "search.py"), "magnetic", "film"], capture_output=True, text=True, check=False, env={"HOME": t, "PATH": os.environ["PATH"]}).stdout == asked("magnetic", "film"))
        with open(os.path.join(cfg.mirror, "works.tsv"), "a", encoding="utf-8") as f:
            f.write("changed by hand\n")
        ok("a copy that somebody changed is noticed, and put right one way", same_as_mirror(cfg)[0] == 1 and mirror(cfg) == 1 and same_as_mirror(cfg)[0] == 0)
        os.environ["LITERATURE_TABLES_MACHINE"] = "m-other"
        ok("another machine sees that the file is on the first one", "(01/01 に見た)" in asked("Person", "1961") and "この機械からは開けない" in asked("Person", "1961"))
        del os.environ["LITERATURE_TABLES_MACHINE"]
        ok("the catalogue has a link that opens each copy", "?preview=walks.pdf" in open(os.path.join(cfg.library, "目録", "2022.md"), encoding="utf-8").read())
        x = Tables(cfg.library)
        x.dir = os.path.join(t, "spaces")
        odd = {"lib/two  spaces\u3000and\u00a0more .pdf": next(iter(x.copies))[0], "lib/two spaces and more .pdf": next(iter(x.copies))[0]}
        x.places["dropbox"].update(odd)
        x.write()
        y = Tables(x.dir)
        ok("a path is written letter by letter, two spaces and a wide space included", y.places == x.places and twice(x.dir) == 0)
        with open(os.path.join(x.dir, "places", "dropbox.tsv"), "a", encoding="utf-8") as f:
            f.write("\t".join(next(iter(odd.items()))) + "\n")
        ok("a place written twice is noticed", twice(x.dir) == 1)
        x = Tables(cfg.library)
        x.places["dropbox"]["lib/応募/z.pdf"] = next(iter(x.copies))[0]
        x.works["doi:10.1/x"] = dict(next(iter(x.works.values())), key="doi:10.1/x")
        ok("the rules catch a word of the wall, a work without a copy, a number used twice", all(any(k in b for b in problems(x, cfg)) for k in ("wall", "no copy", "two works", "balance") if k != "balance"))
        ok("and a table that shrinks", any("2%" in b for b in problems(type("E", (), {"works": {}, "copies": {}, "gone": {}, "places": {}, "machines": {}, "counts": {}})(), cfg, again)))
        daily_test(os.path.join(t, "daily"), ok, files, fake, int(os.environ.get("LITERATURE_TABLES_ROUNDS", "4")))
    print("selftest:", f"FAIL {len(bad)}" if bad else "ALL PASS")
    return 1 if bad else 0


def able_python(need=("fitz", "yaml")):
    """None if this interpreter can read PDFs; else the path of one that can, or "" (a machine has several python3, and which one a job gets depends on its PATH)."""
    sys.path.append(site.getusersitepackages())
    if all(importlib.util.find_spec(m) for m in need):
        return None
    probe = f"import site, sys; sys.path.append(site.getusersitepackages()); import {', '.join(need)}"
    for p in dict.fromkeys(["/usr/bin/python3"] + [os.path.join(d, "python3") for d in os.environ.get("PATH", "").split(os.pathsep) if d]):
        if os.access(p, os.X_OK) and subprocess.run([p, "-I", "-c", probe], capture_output=True, check=False).returncode == 0:
            return p
    return ""


def main(argv):
    if argv[:1] == ["--selftest"]:
        return selftest()
    if argv[:1] == ["--draw"]:
        return draw(*argv[1:4])
    if argv[:1] == ["--child"]:
        return child(*argv[1:5])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="see the head of this file")
    ap.add_argument("--config", default=os.environ.get("LITERATURE_TABLES_CONFIG"), required=not os.environ.get("LITERATURE_TABLES_CONFIG"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search")
    s.add_argument("rest", nargs=argparse.REMAINDER)
    s = sub.add_parser("judge")
    s.add_argument("files", nargs="+")
    s = sub.add_parser("seed")
    for k in ("--list", "--listing", "--bib"):
        s.add_argument(k, required=True)
    s = sub.add_parser("update")
    s.add_argument("--daily", action="store_true", help="nothing if it has run today")
    s.add_argument("--places", action="store_true", help="only where things are; for a job in the background that cannot open Dropbox")
    s.add_argument("--listing", help="a listing of Dropbox made before (JSON), instead of asking with the key")
    s.add_argument("--cloud", type=int, default=30, help="how many files that are only in the cloud may be brought down and read")
    s = sub.add_parser("look", help="sheets with the pages of what waits for an eye")
    s.add_argument("--first", type=int, default=1, help="up to this line of urgency (1 no confirmed copy of a numbered work, 2 another copy, 3 the rest)")
    s.add_argument("-n", type=int, default=48)
    s.add_argument("--fp", nargs="*", help="these contents instead")
    s.add_argument("--pages", default="1", help="for instance 1,2,-1")
    s.add_argument("--per", type=int, default=6)
    s = sub.add_parser("settle", help="lines from an eye: fingerprint, work | not | unsure, number or kind, version")
    s.add_argument("file")
    s.add_argument("--owner", action="store_true", help="the owner said so")
    s.add_argument("--by", default="", help="who looked (for the commit)")
    s = sub.add_parser("verify")
    s.add_argument("--pages", action="store_true", help="also lay every record beside the first pages of its copies (minutes), and list what an eye should look at")
    a = ap.parse_args(argv)
    with open(os.path.expanduser(a.config), encoding="utf-8") as f:
        cfg = Config(json.load(f))
    if a.cmd == "search":
        return search_main(a.rest, cfg.library, cfg.state)
    if a.cmd == "verify" and not a.pages:
        return verify(cfg)
    day = dt.date.today().isoformat()
    daily = a.cmd == "update" and a.daily and not a.places
    if daily:
        began(cfg, day)
    if not (a.cmd == "update" and a.places):
        other = able_python()
        if other == "":
            why = "no python3 here can import PyMuPDF and PyYAML"
            print(why + ": nothing was read (pip install --user pymupdf pyyaml)")
            if daily:
                failed(cfg, day, why)
            return 3
        if other:
            os.execv(other, [other, os.path.abspath(__file__), *argv])
    if a.cmd == "verify":
        beside_pages(cfg, day)
        return verify(cfg)
    if a.cmd == "update":
        try:
            return update(cfg, day, a.places, a.daily, a.cloud, listing=load(a.listing, None) if a.listing else None)
        except Exception as e:
            if daily:
                failed(cfg, day, "the run fell over: " + type(e).__name__)
            raise
    if a.cmd == "settle":
        with open(a.file, encoding="utf-8") as f:
            return settle(cfg, f.readlines(), "owner" if a.owner else "eye", a.by, day)
    if a.cmd == "look":
        bibfile = os.path.join(cfg.state, "seed-bib.json")
        bib = load(bibfile, {})
        fps = a.fp or [fp for k, _, fp in queue_of(cfg) if k <= a.first][:a.n]
        print("\n".join(sheets(cfg, fps, os.path.join(cfg.state, "look"), bib, a.per, [int(x) - 1 if int(x) > 0 else int(x) for x in a.pages.split(",")])))
        store(bibfile, bib)
        return 0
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
