#!/usr/bin/env python3
"""literature-index.py — Index the papers (PDFs) already on this machine: one record per paper with every place it is kept, found by any words of its title, authors, year or number, without anyone registering a file. --selftest.

Why: a reference ledger knows only what somebody wrote into it. Papers that were on disk were reported as missing, and
fetched again, because the file had a name nobody guessed, sat in a folder no rule mentioned, or because the ledger's
search took the whole query as one string. This index reads the files themselves.

    literature-index.py --config C scan [--daily]      list, read what is new, rebuild (--daily: once a day, one at a time)
    literature-index.py --config C search WORD ...     every word must match, in any order; a year matches one year either side
         -n N   --open   open the copy to read with one's own marks       --path   print the copy without marks (for an agent)
    literature-index.py --config C table --bib F --shared DIR --repo DIR      copy table for a repository shared with others
    literature-index.py --config C check --cases F     searches that must find a paper, and the balance of the counts
    literature-index.py --config C copies              the ledger's copy lines (path, pages, sha256) against the files as last read

The index is private to the machine. It is written to `state_dir` (mode 0700) and nowhere else: it lists drafts, talks and
file names. Never put it in a repository or a synchronised folder; every machine builds its own.

Private papers of other people (applications, CVs, referee correspondence) may lie in the same folders. Three rules:
1. A file whose folder or file name matches `name_out` is not opened. Only the count is kept. If the file name itself
   carries an arXiv number, a DOI or a publisher's number, or the ledger names the file, it is listed, still unopened.
   Names do not tell everything: a file without a number of its own whose title or first lines match `page_out` is dropped
   as soon as page 1 is read. Its path and fingerprint stay in the readings (so that it is not read again), nothing else.
2. `sure` marks a copy that is certainly the published paper: the number is a real one of that file (an arXiv stamp with its
   version, a DOI, a publisher's item number, journal + volume + page, or the ledger's own line), the bibliographic title
   agrees with page 1 (or the file name carries the number or an author), and it is not much shorter than the other copies.
   A CV that cites one DOI and a poster that mentions an arXiv number both fail this. `table` uses sure copies only.
3. Only numbers (arXiv, DOI, journal + volume + page) are sent out, to INSPIRE and Crossref.
A word list has holes (measured: a word glued to the one before it, a plural, a folder called "Reply"). After changing it,
run `scan` (new `page_out` words are tried again on every file without a number) and count near misses with `words --near WORD`.

Config (JSON): `roots` (folders, walked whole), `state_dir`, `ledger` (optional YAML list: bibtex_key, title, authors, year,
journal, volume, pages, doi, arxiv_id, notes; a line `<copy_word> = ~/path.pdf` in notes binds a file to its entry by hand),
`copy_word`, `name_out` {any, dirs, files, joined: regular expressions}, `page_out` (a regular expression), `skip_dirs` (never entered), `figure_dirs`,
`literature_dirs` (only there are the first words of page 1 kept for papers without a number), `workers`, `file_seconds`,
`cloud_hashes` (optional JSON {path: Dropbox content_hash}: identifies files that are only in the cloud, without fetching).

Reading: PyMuPDF in separate low-priority processes, so that a crash or an endless file costs one file (measured: one
228 MB thesis took nine minutes). The same bytes are read once. Cloud-only files (macOS dataless) are never opened. Files
are never moved, renamed or changed. A file that disappears is kept for `keep_days` (the folder may be mid-synchronisation).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import importlib.util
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

DATALESS = 0x40000000
OLD = r"(?:hep-(?:th|ph|ex|lat)|gr-qc|astro-ph|quant-ph|cond-mat|math-ph|math|nucl-(?:th|ex)|physics|nlin|q-alg|alg-geom|solv-int|patt-sol|chao-dyn|dg-ga|funct-an|cs|stat|q-bio|q-fin)"
STAMP = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}|" + OLD + r"(?:\.[A-Za-z]{2})?/\d{7})\s*(v\d+)?", re.I)
DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>|,;]+", re.I)
PII = re.compile(r"(S?\d{4}-\d{3}[\dX]\(\d{2}\)\d{5}-[\dX])", re.I)
F_NEW = re.compile(r"(?<!\d)(\d{4}\.\d{4,5})(v\d+)?(?!\d)")
F_OLD = re.compile(r"(?<![A-Za-z])(" + OLD + r")[-_ /.]?(\d{7})(v\d+)?(?!\d)", re.I)
F_APS = re.compile(r"(PhysRev(?:Lett|STAB|Research|X|[A-E])?|RevModPhys)[._](\d+)[._](\d+)", re.I)
F_PII = re.compile(r"1-s2\.0-(S?[0-9X]{16,17})", re.I)
JOURNALS = [(r"P(?:hys)?\.? ?R(?:ev)?\.? ?L(?:ett)?", "Phys.Rev.Lett."), (r"P(?:hys)?\.? ?R(?:ev)?\.? ?D", "Phys.Rev.D"), (r"P(?:hys)?\.? ?R(?:ev)?\.? ?A", "Phys.Rev.A"),
            (r"R(?:ev)?\.? ?M(?:od)?\.? ?P(?:hys)?", "Rev.Mod.Phys."), (r"P(?:hys)?\.? ?L(?:ett)?\.? ?B", "Phys.Lett.B"), (r"P(?:hys)?\.? ?L(?:ett)?\.? ?A", "Phys.Lett.A"),
            (r"N(?:ucl)?\.? ?P(?:hys)?\.? ?B", "Nucl.Phys.B"), (r"(?:Prog\.? ?Theor\.? ?Phys|PTP)", "Prog.Theor.Phys."), (r"(?:Comm(?:un)?\.? ?Math\.? ?Phys|CMP)", "Commun.Math.Phys."),
            (r"(?:J\.? ?Math\.? ?Phys|JMP)", "J.Math.Phys."), (r"(?:Class\.? ?Quant(?:um)?\.? ?Grav|CQG)", "Class.Quant.Grav."), (r"(?:Ann(?:als)?\.? ?(?:of )?Phys|AP)", "Annals Phys."),
            (r"(?:Phys\.? ?Rept?|PRep)", "Phys.Rept."), (r"(?:PR|Phys\.? ?Rev)", "Phys.Rev.")]


def nfc(s):
    return unicodedata.normalize("NFC", s or "")


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").casefold()
    s = unicodedata.normalize("NFC", "".join(c for c in s if not unicodedata.combining(c)))
    return re.sub(r"[\s\-_‐-―,.;:'’“”\"()\[\]【】/+]+", " ", s)


def words(t):
    return {x for x in re.findall(r"[a-z0-9]{4,}|[\u3040-\u9fff]{2,}", fold(re.sub(r"\$[^$]*\$|<[^>]+>", " ", t or "")))}


def good_title(t):
    return len(re.findall(r"[A-Za-z]{3,}|[\u3040-\u9fff]{2,}", t or "")) >= 3 and "PII:" not in t and not re.search(r"\.(dvi|tex|docx?|key|indd|pptx?)\b", t)


# ---------------------------------------------------------------- numbers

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
    m = PII.search(b.replace("%2528", "(").replace("%2529", ")").replace("%28", "(").replace("%29", ")"))
    if m:
        return {"doi": "10.1016/" + m.group(1).lower()}
    m = F_PII.search(b)
    if m:
        s = m.group(1).upper()
        s, head = (s[1:], "s") if s.startswith("S") else (s, "")
        if len(s) == 16:   # item number without its punctuation: 0370157388900191 -> 0370-1573(88)90019-1
            return {"doi": f"10.1016/{head}{s[:4]}-{s[4:8]}({s[8:10]}){s[10:15]}-{s[15]}".lower()}
    return {}


def cite(name):
    """Journal, volume and page from a file name such as Hayward_PRD49(1994)6467.pdf."""
    b = nfc(name).replace("_", " ").rsplit(".", 1)[0]
    for rx, j in JOURNALS:
        m = re.search(r"(?<![A-Za-z])(?:" + rx + r")\.?[ ,]*(\d{1,3})[ ,]*\(?((?:19|20)\d\d)\)?[ ,]*(\d{1,6})", b)
        if m:
            return j, m.group(1), m.group(3)
        m = re.search(r"(?<![A-Za-z])(?:" + rx + r")\.?[ ,]*(\d{1,3})[ ,]+(\d{1,6})[-\d ]*\(((?:19|20)\d\d)\)", b)
        if m:
            return j, m.group(1), m.group(2)
    return None


def ident(r):
    """(kind, id, version, how) of one reading, or None."""
    if r.get("stamp"):
        m = re.match(r"(.*?)(v\d+)?$", r["stamp"])
        return "arxiv", m.group(1), m.group(2) or "", "stamp" if m.group(2) else "mention"
    if len(r.get("meta_doi") or []) == 1:
        return "doi", r["meta_doi"][0], "", "pdf"
    if len(r.get("p1_doi") or []) == 1:
        return "doi", r["p1_doi"][0], "", "page1"
    m = PII.search(r.get("meta_title") or "")
    if m:
        return "doi", "10.1016/" + m.group(1).lower(), "", "item"
    n = from_name(os.path.basename(r["path"]))
    for k in ("doi", "arxiv"):
        if n.get(k):
            return k, n[k], "", "name"
    c = cite(os.path.basename(r["path"]))
    if c:
        return "cite", "|".join(c), "", "journal"
    return None


def numbered(r):
    """Whether the file has a number of its own (a DOI printed on page 1 may be one that the text cites)."""
    i = ident(r)
    return bool(i) and i[3] not in ("mention", "page1")


def private_page(rx, text):
    """Whether page 1 begins like a private paper. Also without the blanks that spread a heading out."""
    return bool(rx) and bool(rx.search(nfc(text)) or rx.search(re.sub(r"\s+", "", nfc(text))))


def bound(cfg, ledger):
    """{path in lower case: entry} of the files that the ledger names by hand."""
    out = {}
    for e in ledger:
        for m in re.finditer(re.escape(cfg.copy_word) + r"\s*=\s*(~/[^\n]*?\.(?:pdf|djvu))", nfc(str(e.get("notes") or "")), re.I):
            out[cfg.home.lower() + m.group(1)[1:].lower()] = e
    return out


# ---------------------------------------------------------------- listing

class Config:
    def __init__(self, d):
        self.d = d
        self.home = os.path.expanduser("~")
        self.state = os.path.expanduser(d["state_dir"])
        self.roots = [os.path.expanduser(r) for r in d["roots"]]
        rx = lambda v, f=re.I: re.compile(v, f) if v else None  # noqa: E731
        n = d.get("name_out", {})
        self.any, self.dirs, self.files = rx(n.get("any")), rx(n.get("dirs")), rx(n.get("files"))
        self.joined = rx(n.get("joined"), 0)
        self.page = rx(d.get("page_out"))
        self.wall = hashlib.sha256(self.page.pattern.encode()).hexdigest()[:12] if self.page else ""
        self.skip, self.figure, self.lit = rx(d.get("skip_dirs")), rx(d.get("figure_dirs")), rx(d.get("literature_dirs"))
        self.workers, self.seconds = int(d.get("workers", 3)), int(d.get("file_seconds", 60))
        self.keep_days = int(d.get("keep_days", 7))
        self.copy_word = d.get("copy_word", "copy")

    def file(self, name):
        return os.path.join(self.state, name)

    def short(self, p):
        return "~" + p[len(self.home):] if p.startswith(self.home + os.sep) else p

    def out(self, path):
        """Whether the name alone keeps this file closed."""
        p = nfc(path)
        for r in self.roots:
            if p.startswith(nfc(r) + os.sep):
                p = os.path.basename(r) + p[len(nfc(r)):]
                break
        if self.joined and self.joined.search(p):
            return True
        q = p.replace("_", " ")
        d, b = os.path.dirname(q), os.path.basename(q)
        return bool((self.any and self.any.search(q)) or (self.dirs and self.dirs.search(d)) or (self.files and self.files.search(b)))


def listing(cfg):
    """[(path, size, mtime, cloud-only)] of every PDF and DjVu under the roots. Names only: nothing is opened."""
    out = []
    for root in cfg.roots:
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(x for x in dn if x != ".git" and not (cfg.skip and cfg.skip.search(nfc(x))))
            for f in fn:
                if f.lower().endswith((".pdf", ".djvu")) and not f.startswith("."):
                    p = os.path.join(dp, f)
                    try:
                        s = os.lstat(p)
                    except OSError:
                        continue
                    out.append((p, s.st_size, int(s.st_mtime), bool(getattr(s, "st_flags", 0) & DATALESS)))
    return out


# ---------------------------------------------------------------- reading (child process)

def drop_hash(b):
    """Dropbox's content_hash: the SHA-256 of the SHA-256s of the 4 MiB blocks."""
    return hashlib.sha256(b"".join(hashlib.sha256(b[i:i + 4194304]).digest() for i in range(0, len(b), 4194304))).hexdigest()


def big_title(page):
    by = {}
    for bl in page.get_text("dict").get("blocks", []):
        for ln in bl.get("lines", []):
            if abs(ln.get("dir", (1, 0))[0]) < 0.9:
                continue
            for sp in ln.get("spans", []):
                if len(sp["text"].strip()) > 2:
                    by.setdefault(round(sp["size"], 1), []).append(sp["text"].strip())
    for size in sorted(by, reverse=True):
        t = " ".join(by[size])
        if len(re.sub(r"[^A-Za-z\u3040-\u9fff]", "", t)) >= 12:
            return t[:160]
    return ""


def read_one(p, known, fitz, head, page=None):
    r = {"path": p}
    with open(p, "rb") as f:
        b = f.read()
    r["sha"], r["hash"] = hashlib.sha256(b).hexdigest(), drop_hash(b)
    if r["sha"] in known:
        r["same"] = True
        return r
    if b"%PDF" not in b[:2048]:
        r["state"] = "notpdf"
        return r
    d = fitz.open(stream=b, filetype="pdf")
    if d.needs_pass:
        r["state"] = "locked"
        return r
    norm = lambda x: x.rstrip(").]}'’”*").lower()  # noqa: E731
    txt = [d[i].get_text() for i in range(min(3, len(d)))]
    one = " ".join(txt[0].split()) if txt else ""
    r["pages"], md = len(d), d.metadata or {}
    m = STAMP.search(one)
    if m:
        r["stamp"] = m.group(1).lower() + (m.group(2) or "")
    r["meta_doi"] = sorted({norm(x) for x in DOI.findall(" ".join(str(md.get(k) or "") for k in ("subject", "title", "keywords")) + " " + (d.get_xml_metadata() or ""))})[:3]
    r["p1_doi"] = list(dict.fromkeys(norm(x) for x in DOI.findall(one)))[:4]
    r["meta_title"], r["big"] = (md.get("title") or "")[:160], big_title(d[0]) if len(d) else ""
    if page and not numbered(r) and private_page(page, " ".join([r["meta_title"], r["big"], one[:300]])):
        return {"path": p, "sha": r["sha"], "hash": r["hash"], "state": "private"}
    if head:
        r["head"] = (one[:300] + " " + (md.get("author") or "")[:120]).strip()
    r["marks"] = sum(1 for i in range(min(len(d), 400)) for a in (d[i].annots() or []) if a.type[1] not in ("Link", "Widget", "Popup"))
    r["state"] = "scan" if len(" ".join(" ".join(txt).split())) < 100 else "ok"
    return r


def child(listfile, outfile, knownfile, litre, pagere):
    sys.path.append(site.getusersitepackages())
    import fitz
    try:
        fitz.TOOLS.mupdf_display_errors(False)
        fitz.TOOLS.mupdf_display_warnings(False)
    except Exception:
        pass
    known = set(open(knownfile).read().split())
    lit, page = (re.compile(x, re.I) if x else None for x in (litre, pagere))
    with open(outfile, "a", encoding="utf-8") as o:
        for line in open(listfile, encoding="utf-8"):
            p = line.rstrip("\n")
            o.write(json.dumps({"start": p}, ensure_ascii=False) + "\n")
            o.flush()
            try:
                r = read_one(p, known, fitz, bool(lit and lit.search(nfc(os.path.dirname(p)))), page)
                if r.get("state") in ("ok", "scan"):
                    known.add(r["sha"])
            except Exception as e:
                r = {"path": p, "state": "error", "err": type(e).__name__}
            o.write(json.dumps(r, ensure_ascii=False) + "\n")
            o.flush()
    return 0


def crew(cfg):
    """Fewer readers when the machine is busy."""
    load, n = os.getloadavg()[0], os.cpu_count() or 4
    return 1 if load > 3 * n else max(1, min(cfg.workers, 2)) if load > n else cfg.workers


def read_files(cfg, paths, known, say=lambda *_: None):
    """Read `paths` in child processes. A child that dies or stalls loses the file it was on, nothing else."""
    out, step, t0 = [], 40, time.time()
    queue = [paths[i:i + step] for i in range(0, len(paths), step)]
    with tempfile.TemporaryDirectory(dir=cfg.state) as tmp:
        kf = os.path.join(tmp, "known")
        with open(kf, "w") as f:
            f.write("\n".join(known))
        live, n = [], 0
        while queue or live:
            while queue and len(live) < crew(cfg):
                part = queue.pop(0)
                n += 1
                lf, of = os.path.join(tmp, f"{n}.l"), os.path.join(tmp, f"{n}.o")
                with open(lf, "w", encoding="utf-8") as f:
                    f.write("\n".join(part) + "\n")
                open(of, "w").close()
                q = subprocess.Popen(["nice", "-n", "15", sys.executable, "-I", os.path.abspath(__file__), "--child", lf, of, kf, cfg.lit.pattern if cfg.lit else "", cfg.page.pattern if cfg.page else ""],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                live.append([q, part, of, time.time(), 0])
            time.sleep(0.2)
            for job in list(live):
                q, part, of, last, size = job
                now = os.path.getsize(of)
                if now != size:
                    job[3], job[4] = time.time(), now
                stalled = q.poll() is None and time.time() - job[3] > cfg.seconds
                if stalled:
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
                    bad = cur or rest[0]
                    out.append({"path": bad, "state": "timeout" if stalled else "crash"})
                    rest.remove(bad)
                if rest:
                    queue.insert(0, rest)
                if len(out) % 400 < step:
                    say(f"read {len(out)} of {len(paths)}, {time.time() - t0:.0f} s, {len(live) + 1} at a time")
    return out


# ---------------------------------------------------------------- bibliography

def fetch(url):
    for k in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "literature-index"}), timeout=60) as r:
                return json.load(r)
        except Exception:
            time.sleep(3 * (k + 1))
    return None


INSPIRE = "https://inspirehep.net/api/literature?"
FIELDS = "titles.title,arxiv_eprints.value,publication_info,authors.full_name,dois.value,earliest_date,number_of_pages"


def slim(h):
    m = h["metadata"]
    p = (m.get("publication_info") or [{}])[0]
    return {"rec": "inspire:" + str(h["id"]), "title": (m.get("titles") or [{}])[0].get("title", ""), "authors": [a["full_name"] for a in (m.get("authors") or [])[:12]],
            "arxiv": [a["value"].lower() for a in m.get("arxiv_eprints") or []], "doi": sorted({d["value"].lower() for d in m.get("dois") or []}),
            "journal": " ".join(str(p.get(k) or "") for k in ("journal_title", "journal_volume")).strip(), "page": str(p.get("page_start") or p.get("artid") or ""),
            "year": p.get("year") or (m.get("earliest_date") or "")[:4], "pages": m.get("number_of_pages")}


def lookup(ids, bib, get=fetch):
    """Fill bib for the identifiers not asked before. Only the numbers leave the machine."""
    todo = [i for i in ids if i not in bib]
    kinds = collections.defaultdict(list)
    for i in todo:
        kinds["cite" if "|" in i else "doi" if i.startswith("10.") else "arxiv"].append(i)
    ask = {"arxiv": lambda i: f"arxiv:{i}", "doi": lambda i: f'doi:"{i}"', "cite": lambda i: 'j "%s,%s,%s"' % tuple(i.split("|"))}
    failed = set()
    for kind, step in (("arxiv", 40), ("doi", 25), ("cite", 20)):
        L = [i for i in kinds[kind] if '"' not in i]
        for a in range(0, len(L), step):
            part = L[a:a + step]
            r = get(INSPIRE + urllib.parse.urlencode({"q": " or ".join(ask[kind](i) for i in part), "fields": FIELDS, "size": len(part) + 40}))
            if r is None:
                failed |= set(part)
                continue
            for h in r["hits"]["hits"]:
                s = slim(h)
                for k in s["arxiv"] + s["doi"]:
                    if k in part:
                        bib[k] = s
                for p in h["metadata"].get("publication_info") or []:
                    k = f"{p.get('journal_title')}|{p.get('journal_volume')}|{p.get('page_start') or p.get('artid')}"
                    if k in part:
                        bib[k] = s
    L = [i for i in kinds["doi"] if i not in bib and i not in failed and "," not in i]
    for a in range(0, len(L), 20):
        part = L[a:a + 20]
        r = get("https://api.crossref.org/works?" + urllib.parse.urlencode({"filter": ",".join("doi:" + i for i in part), "rows": len(part), "select": "DOI,title,author,issued,container-title,volume,page"}))
        if r is None:
            failed |= set(part)
            continue
        for w in r["message"]["items"]:
            k = w["DOI"].lower()
            y = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
            bib[k] = {"rec": "doi:" + k, "title": (w.get("title") or [""])[0], "authors": [", ".join(x for x in (z.get("family"), z.get("given")) if x) for z in (w.get("author") or [])[:12]],
                      "arxiv": [], "doi": [k], "journal": f"{(w.get('container-title') or [''])[0]} {w.get('volume') or ''}".strip(), "page": (w.get("page") or "").split("-")[0], "year": y or "", "pages": None}
    for i in todo:
        if i not in failed:
            bib.setdefault(i, None)
    return len(todo), len(failed)


# ---------------------------------------------------------------- building

def load_ledger(cfg):
    if not cfg.d.get("ledger"):
        return []
    sys.path.append(site.getusersitepackages())
    import yaml
    with open(os.path.expanduser(cfg.d["ledger"]), encoding="utf-8") as f:
        return yaml.load(f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)) or []


def build(cfg, files, readings, bib, ledger, cloud=None):
    """files: listing rows that the name wall let through or that carry a number in the name (closed=True)."""
    cloud = cloud or {}
    by_id, by_path, entry = {}, bound(cfg, ledger), {}
    for e in ledger:
        entry[e["bibtex_key"]] = e
        for k in ("doi", "arxiv_id"):
            if e.get(k):
                by_id[str(e[k]).lower()] = e
    hash_of = {r["hash"]: r for r in readings.values() if r.get("hash") and r.get("state") in ("ok", "scan")}
    sha_of = {r["sha"]: r for r in readings.values() if r.get("sha") and r.get("state") in ("ok", "scan")}
    shut = {r.get(k) for r in readings.values() if r.get("state") == "private" for k in ("sha", "hash")}
    works, count = {}, collections.Counter()

    def place(p, r, closed, only_cloud):
        e = by_path.get(nfc(p).lower())
        i = ident(dict(r, path=p))
        if i is None and r.get("path") and r["path"] != p:
            i = ident(r)
        b = bib.get(i[1]) if i else None
        if e is None and i:
            e = next((by_id[x] for x in [i[1]] + ((b["arxiv"] + b["doi"]) if b else []) if x in by_id), None)
        if e is not None and b is None:
            b = next((bib[x] for x in (str(e.get("doi") or "").lower(), str(e.get("arxiv_id") or "").lower()) if bib.get(x)), None)
        key = "ledger:" + e["bibtex_key"] if e is not None else b["rec"] if b else f"{i[0]}:{i[1]}" if i and i[0] != "cite" else "file:" + (r.get("sha") or p)
        hand = nfc(p).lower() in by_path
        w = works.get(key)
        if w is None:
            w = works[key] = {"key": key, "title": "", "authors": [], "year": "", "journal": "", "ids": [], "ledger": None, "copies": [], "pages": (b or {}).get("pages")}
            if e is not None:
                w.update(title=e.get("title") or "", authors=[str(a) for a in e.get("authors") or []][:12], year=e.get("year") or "", ledger=e["bibtex_key"],
                         journal=" ".join(str(e.get(k) or "") for k in ("journal", "volume", "pages")).strip(), ids=[str(x) for x in (e.get("doi"), e.get("arxiv_id")) if x])
            elif b:
                w.update(title=b["title"], authors=b["authors"], year=b["year"], journal=f"{b['journal']} {b['page']}".strip(), ids=b["doi"] + b["arxiv"])
            else:
                w.update(title=r.get("meta_title") if good_title(r.get("meta_title") or "") else r.get("big") or "", guess=True, ids=[i[1]] if i and i[0] != "cite" else [])
        how = "hand" if hand else i[3] if i else ""
        own = bool(from_name(os.path.basename(p))) or how == "journal"
        t, near = words(w["title"]), words(r.get("big")) | words(r.get("meta_title")) | words(os.path.basename(p))
        named = any(len(a) > 2 and a in fold(os.path.basename(p)) for a in (fold(str(x).split(",")[0]).strip() for x in w["authors"]))
        agree = own or named or (t and len(t & near) / len(t) >= (0.7 if how == "page1" else 0.5))
        sure = not key.startswith("file:") and (hand or (how not in ("", "mention") and bool(agree))) and not (how == "mention" and not own)
        ver = "arXiv " + i[2] if i and how == "stamp" else "published" if how in ("pdf", "page1", "item", "journal") or (how == "name" and i[0] == "doi") else "unknown"
        w["copies"].append({"path": p, "sha": r.get("sha"), "pages": r.get("pages"), "ver": ver, "text": r.get("state") == "ok", "marks": r.get("marks") or 0, "cloud": only_cloud,
                            "closed": closed, "how": how, "sure": sure, "head": r.get("head", "") if key.startswith("file:") else ""})

    for p, size, mtime, only_cloud, closed in files:
        r = readings.get(p) or {}
        if not closed and ((r.get("sha") in shut) if r else only_cloud and cloud.get(nfc(p)) in shut):
            if not from_name(os.path.basename(p)) and nfc(p).lower() not in by_path:
                count["closed by page 1"] += 1
                continue
            r, closed = {}, True
        if r.get("same"):
            r = dict(sha_of.get(r["sha"]) or r, **{"sha": r["sha"]})
        if only_cloud and not r:
            r = hash_of.get(cloud.get(nfc(p)), {})
        if not closed and not only_cloud and r.get("state") not in ("ok", "scan"):
            if not (r.get("state") == "notpdf" and (from_name(os.path.basename(p)) or p.lower().endswith(".djvu"))):
                count["unreadable"] += 1
                continue
        place(p, r, closed, only_cloud)
    for k in [k for k in works if k.startswith("file:")]:
        w = works[k]
        if all((c["pages"] or 0) == 1 for c in w["copies"]):
            count["single pages without a number (figures)"] += len(w["copies"])
            del works[k]
    titles = collections.defaultdict(list)
    for k, w in works.items():
        long = max([w.get("pages") or 0 if not w["key"].startswith("file:") else 0] + [c["pages"] or 0 for c in w["copies"]])
        for c in w["copies"]:
            if c["pages"] and c["pages"] * 2 < long and c["how"] != "hand":
                c["sure"], c["part"] = False, True
        t = " ".join(re.findall(r"[a-z0-9\u3040-\u9fff]+", fold(re.sub(r"\$[^$]*\$|<[^>]+>", " ", w["title"]))))
        if len(t.split()) >= 4 or len(re.sub(r"[^\u3040-\u9fff]", "", t)) >= 10:
            titles[t].append(k)
        w["find"] = fold(" ".join([w["title"], " ".join(w["authors"]), str(w["year"]), w["journal"], " ".join(w["ids"])] + [os.path.basename(nfc(c["path"])) + " " + c.pop("head", "") for c in w["copies"]])) + " " + " ".join(w["ids"]).lower()
    for ks in titles.values():
        if 1 < len(ks) <= 6 and any(k.startswith("file:") for k in ks):
            for k in ks:
                works[k]["maybe"] = [works[o]["copies"][0]["path"] for o in ks if o != k and (k.startswith("file:") or o.startswith("file:"))][:3]
    count["indexed"] = sum(len(w["copies"]) for w in works.values())
    return list(works.values()), dict(count)


def save(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def scan(cfg, daily=False, get=fetch, say=print):
    os.makedirs(cfg.state, mode=0o700, exist_ok=True)
    os.chmod(cfg.state, 0o700)
    today = dt.date.today().isoformat()
    if daily and str(load(cfg.file("index.json"), {}).get("built", ""))[:10] == today:
        return 0
    lock = cfg.file("lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        try:
            pid = int(open(lock).read() or 0)
            os.kill(pid, 0)
            say(f"another scan is running (pid {pid})")
            return 0
        except (OSError, ValueError):
            os.replace(lock, lock + ".stale")
            return scan(cfg, daily, get, say)
    try:
        t0 = time.time()
        rows = listing(cfg)
        old = load(cfg.file("readings.json"), {})
        gone = load(cfg.file("gone.json"), {})
        files, todo, shut, ledger = [], [], 0, load_ledger(cfg)
        hand = bound(cfg, ledger)
        for p, size, mtime, cloud in rows:
            if cfg.out(p):
                shut += 1
                old.pop(p, None)
                if from_name(os.path.basename(p)) or nfc(p).lower() in hand:
                    files.append((p, size, mtime, cloud, True))
                continue
            files.append((p, size, mtime, cloud, False))
            r = old.get(p)
            again = r is not None and r.get("wall", "") != cfg.wall and (r.get("state") == "private" or r.get("state") == "ok" and not numbered(dict(r, path=p)))
            if not cloud and (r is None or again or r.get("size") != size or r.get("mtime") != mtime) and not (cfg.figure and cfg.figure.search(nfc(os.path.dirname(p)))):
                todo.append((size, p, mtime))
        figures = {p for p, s, m, c, x in files if not x and not c and p not in old and cfg.figure and cfg.figure.search(nfc(os.path.dirname(p)))}
        files = [f for f in files if f[0] not in figures]
        say(f"{len(rows)} files listed, {shut} kept closed by name, {len(figures)} in figure folders, {len(todo)} to read ({time.time() - t0:.0f} s)")
        meta = {p: (size, mtime) for size, p, mtime in todo}
        known = {r["sha"] for p, r in old.items() if p not in meta and r.get("sha") and not r.get("same") and r.get("state") in ("ok", "scan")}
        got = []
        todo = [p for _, p, _ in sorted(todo, reverse=True)]
        for a in range(0, len(todo), 1200):   # saved in stages: a stopped first run goes on where it was
            part = read_files(cfg, todo[a:a + 1200], known, say)
            for r in part:
                r["size"], r["mtime"] = meta[r["path"]]
                r["wall"] = cfg.wall
                old[r["path"]] = r
                if r.get("state") in ("ok", "scan"):
                    known.add(r["sha"])
            got += part
            save(cfg.file("readings.json"), old)
        here = {f[0] for f in files}
        for p in [p for p in old if p not in here]:
            first = gone.setdefault(p, today)
            if cfg.out(p) or (dt.date.fromisoformat(today) - dt.date.fromisoformat(first)).days >= cfg.keep_days or not old[p].get("sha"):
                del old[p], gone[p]
        gone = {p: d for p, d in gone.items() if p in old and p not in here}
        full = {r["sha"] for r in old.values() if r.get("sha") and not r.get("same")}
        for p in [p for p, r in old.items() if r.get("same") and r["sha"] not in full]:
            del old[p]   # the copy that held the reading is gone: read this one next time
        bib = load(cfg.file("bib.json"), {})
        ids = {i[1] for i in (ident(dict(old.get(f[0]) or {}, path=f[0])) for f in files if not (old.get(f[0]) or {}).get("same")) if i}
        ids |= {str(e[k]).lower() for e in ledger for k in ("doi", "arxiv_id") if e.get(k)}
        asked, failed = lookup(sorted(ids), bib, get)
        save(cfg.file("bib.json"), bib)
        cloud = {nfc(os.path.expanduser(k)): v for k, v in load(os.path.expanduser(cfg.d.get("cloud_hashes") or "/nonexistent"), {}).items()}
        works, count = build(cfg, files, old, bib, ledger, cloud)
        count.update({"listed": len(rows), "closed by name": shut, "closed but listed by number": sum(1 for f in files if f[4]), "in figure folders": len(figures)})
        save(cfg.file("index.json"), {"built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "count": count, "works": works})
        save(cfg.file("readings.json"), old)
        save(cfg.file("gone.json"), gone)
        say(f"{len(works)} records ({sum(1 for w in works if not w['key'].startswith('file:'))} with a number), {len(got)} files read, {asked} numbers asked ({failed} unanswered), {time.time() - t0:.0f} s")
        return 0
    finally:
        try:
            os.unlink(lock)
        except OSError:
            pass


# ---------------------------------------------------------------- searching

def find(works, query):
    s = " ".join(query)
    toks = [x.lower() for x in query] if re.search(r"\d{4}\.\d{4,5}|10\.\d{4}", s) else fold(s).split()

    def ok(w, x):
        if x in w["find"]:
            return True
        return bool(re.fullmatch(r"(?:19|20)\d\d", x)) and str(w["year"]).isdigit() and abs(int(w["year"]) - int(x)) <= 1
    hit = [w for w in works if toks and all(ok(w, x) for x in toks)]
    return sorted(hit, key=lambda w: (w["ledger"] is None, w["key"].startswith("file:"), not any(c["sure"] for c in w["copies"]), -len(w["copies"])))


def order(c, marks_first):
    m = re.search(r"v(\d+)", c["ver"])
    return (bool(c.get("part")), 0 if c["ver"] == "published" else 1 if m else 2, -int(m.group(1)) if m else 0, (c["marks"] > 0) != marks_first, not c["text"], c["cloud"], len(c["path"]))


def best(w, marks_first):
    return sorted(w["copies"], key=lambda c: order(c, marks_first))[0]


VER = {"published": "出版版", "unknown": "版は未判定"}


def show(cfg, w):
    who = "・".join(a.split(",")[0] for a in w["authors"][:3]) + (" ほか" if len(w["authors"]) > 3 else "")
    title = re.sub("<[^>]+>", "", w["title"])[:120]
    print(f"■ {who} {w['year']}「{title}」" + (f" {w['journal']}" if w["journal"] else "") + (" (題は PDF から拾ったまま)" if w.get("guess") else ""))
    print(f"   {' / '.join(w['ids'][:3]) or '番号なし'} / " + (f"台帳 {w['ledger']}" if w["ledger"] else "台帳には無い") + ("" if any(c["sure"] for c in w["copies"]) else " / この Mac の中だけ (題と file 名を repo に写さない)"))
    seen = collections.OrderedDict()
    for c in sorted(w["copies"], key=lambda c: order(c, True)):
        seen.setdefault(c["sha"] or c["path"], []).append(c)
    for n, cs in enumerate(seen.values()):
        c = cs[0]
        flag = "・".join(x for x in (f"{c['pages']} 頁" if c["pages"] else "", "切れ端か別物" if c.get("part") else "", "名で外したので開いていない" if c["closed"] else "",
                                    "クラウドだけ" if c["cloud"] else "" if c["text"] or c["closed"] else "文字の層なし", f"書き込み {c['marks']}" if c["marks"] else "") if x)
        print(f"   {'→ 開く ' if n == 0 else '       '}{VER.get(c['ver'], c['ver'])}: {cfg.short(nfc(c['path']))} [{flag}]" + (f" (同じ中身がほかに {len(cs) - 1} か所)" if len(cs) > 1 else ""))
        if n == 7 and len(seen) > 8:
            print(f"          ほか {len(seen) - 8} 個")
            break
    for m in w.get("maybe", []):
        print(f"   同じかもしれない: {cfg.short(nfc(m))}")


def search(cfg, query, n=6, opened=False, path=False):
    ix = load(cfg.file("index.json"), None)
    if ix is None:
        print("手元の論文の索引がまだ無い (作り方 = literature-index.py scan)")
        return 3
    hit = find(ix["works"], query)
    if path:
        for w in hit[:n]:
            print(best(w, False)["path"])
        return 0 if hit else 1
    age = (dt.datetime.now() - dt.datetime.strptime(ix["built"], "%Y-%m-%d %H:%M")).days
    if age >= 2:
        print(f"⚠️ 索引は {ix['built']} のもの ({age} 日前)")
    if not hit:
        print(f"手元の論文 0 件 ({' '.join(query)}、 索引 {ix['built'][5:].replace('-', '/')})。 私的な書類として外した {ix['count'].get('closed by name', 0) + ix['count'].get('closed by page 1', 0)} 個は見ていない = その中に在るかもしれない")
        return 1
    print(f"手元の論文 {len(hit)} 件 (索引 {ix['built'][5:].replace('-', '/')})")
    for w in hit[:n]:
        show(cfg, w)
    if len(hit) > n:
        print(f"   ほか {len(hit) - n} 件 (-n で増やす)")
    if opened:
        subprocess.run(["open", best(hit[0], True)["path"]], check=False)
    return 0


def table(cfg, bibfile, shared, repo):
    """Where a coauthor finds each work of a .bib: in the repository, in the shared folder, or not shared. Sure copies only."""
    ix = load(cfg.file("index.json"), {"works": []})
    by = {i.lower(): w for w in ix["works"] for i in w["ids"]}
    shared, repo = (os.path.realpath(os.path.expanduser(x)).rstrip("/") + "/" for x in (shared, repo))
    rows, count = [], collections.Counter()
    with open(bibfile, encoding="utf-8") as f:
        text = f.read()
    for m in re.finditer(r"@(\w+)\s*\{([^,\s]+),(.*?)\n\s*\}", text, re.S):
        if m.group(1).lower() in ("string", "comment", "preamble"):
            continue
        field = lambda k: (re.search(r"\b" + k + r"\s*=\s*[{\"]\s*(.+?)\s*[\"}]\s*,?\s*(?:\n|$)", m.group(3), re.I) or [0, ""])[1]  # noqa: E731,B023
        d, a = field("doi").lower().replace("\\_", "_"), field("eprint").lower()
        w = by.get(d) or by.get(a)
        cs = [c for c in (sorted(w["copies"], key=lambda c: order(c, False)) if w else []) if c["sure"]]
        for name, base in (("repo", repo), ("shared", shared)):
            c = next((c for c in cs if os.path.realpath(c["path"]).startswith(base)), None)
            if c:
                rows.append((m.group(2), name, nfc(os.path.realpath(c["path"])[len(base):]), c["ver"]))
                break
        else:
            name = "elsewhere" if cs else "none"
            rows.append((m.group(2), "not shared", f"arXiv:{a}" if a else f"doi:{d}" if d else "", ""))
        count[name] += 1
    return rows, count


def check(cfg, casefile):
    """Every query of every case must find a work whose record contains `expect`; the counts must balance."""
    ix = load(cfg.file("index.json"), {"works": [], "count": {}})
    bad = 0
    for case in load(casefile, []):
        for q in case["queries"]:
            ok = any(fold(case["expect"]).strip() in w["find"] for w in find(ix["works"], q.split())[:6])
            bad += not ok
            print(("ok   " if ok else "MISS ") + q + "  -> " + case["expect"])
    c = ix["count"]
    parts = ("indexed", "single pages without a number (figures)", "unreadable", "in figure folders", "closed by page 1")
    total = sum(c.get(k, 0) for k in parts) + c.get("closed by name", 0) - c.get("closed but listed by number", 0)
    print(f"listed {c.get('listed')} = " + " + ".join(f"{k} {c.get(k, 0)}" for k in parts) + f" + closed by name {c.get('closed by name', 0)} - listed by number {c.get('closed but listed by number', 0)}: " + ("ok" if total == c.get("listed") else f"OFF BY {c.get('listed', 0) - total}"))
    return 1 if bad or total != c.get("listed") else 0


def copies(cfg):
    """The ledger's copy lines against the last readings: nothing is opened or fetched. A copy that only gained marks is no error."""
    rd = {nfc(p).lower(): (p, r) for p, r in load(cfg.file("readings.json"), {}).items()}
    full = {r["sha"]: r for _, r in rd.values() if r.get("sha") and not r.get("same")}
    at = {}
    for p, r in rd.values():
        at.setdefault(r.get("sha"), p)
    n, bad = collections.Counter(), 0
    for e in load_ledger(cfg):
        for m in re.finditer(re.escape(cfg.copy_word) + r"\s*=\s*(~/[^\n]*?\.(?:pdf|djvu))([^\n]*)", nfc(str(e.get("notes") or "")), re.I):
            sha, pages = (re.search(x, m.group(2)) for x in (r"sha256[ :]*([0-9a-f]{64})", r"(\d+) ?(?:頁|pages)"))
            path = cfg.home + m.group(1)[1:]
            r = rd.get(nfc(path).lower(), (None, {}))[1]
            if r.get("same"):
                r = full.get(r["sha"], {})
            name = f"{e['bibtex_key']}  {m.group(1)}"
            if r.get("state") not in ("ok", "scan"):
                there, moved = os.path.lexists(path), sha and at.get(sha.group(1))
                n["there, not read here (only in the cloud, kept closed, or outside the roots)" if there else "moved" if moved else "missing"] += 1
                if not there:
                    bad += 1
                    print(("MOVED   " if moved else "MISSING ") + name + (f"\n        now {cfg.short(moved)}" if moved else ""))
            elif not sha or r["sha"] == sha.group(1):
                n["as recorded" if sha else "there, no fingerprint in the ledger"] += 1
            elif pages and int(pages.group(1)) != r.get("pages"):
                n["another file under this name"] += 1
                bad += 1
                print(f"OTHER   {name}: {pages.group(1)} pages recorded, {r.get('pages')} now")
            else:
                n["same pages, written on since"] += 1
    print("; ".join(f"{k} {v}" for k, v in n.most_common()) or "no copy lines")
    return 1 if bad else 0


def near(cfg, word):
    """How many names with this word the wall lets through. Counts only: no name is printed."""
    rx = re.compile(word, re.I)
    left = [p for p, *_ in listing(cfg) if rx.search(nfc(cfg.short(p)).replace("_", " ")) and not cfg.out(p)]
    print(f"{word}: {len(left)} files not kept closed, in {len({os.path.dirname(p) for p in left})} folders ({sum(1 for p in left if rx.search(os.path.basename(nfc(p)).replace('_', ' ')))} by the file name)")
    return 0


# ---------------------------------------------------------------- selftest

def selftest():
    sys.path.append(site.getusersitepackages())
    import fitz
    bad = []

    def ok(name, cond):
        print(("ok   " if cond else "FAIL ") + name)
        if not cond:
            bad.append(name)

    ok("numbers in file names", from_name("2101.00001v2.pdf") == {"arxiv": "2101.00001"} and from_name("hep-th0001001.pdf") == {"arxiv": "hep-th/0001001"} and from_name("PhysRevD.21.3269.pdf") == {"doi": "10.1103/physrevd.21.3269"})
    ok("a publisher's item number becomes a DOI", from_name("1-s2.0-0370157388900191-main.pdf") == {"doi": "10.1016/0370-1573(88)90019-1"} and from_name("1-s2.0-S037015730300139X-main.pdf") == {"doi": "10.1016/s0370-1573(03)00139-x"})
    ok("a month past 12 is no arXiv number", from_name("5520.13170.pdf") == {})
    ok("journal, volume and page from a name", cite("Hayward_PRD49(1994)6467.pdf") == ("Phys.Rev.D", "49", "6467") and cite("Annals Phys. 210 (1991) 323-379.pdf") == ("Annals Phys.", "210", "323"))
    ok("Dropbox's content hash of an empty and a short file", drop_hash(b"") == hashlib.sha256(b"").hexdigest() and drop_hash(b"x") == hashlib.sha256(hashlib.sha256(b"x").digest()).hexdigest())

    with tempfile.TemporaryDirectory() as t:
        t = os.path.realpath(t)
        L = os.path.join(t, "lib")

        def pdf(rel, lines, pages=4, mark=False, subject=""):
            p = os.path.join(L, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            d = fitz.open()
            for n in range(pages):
                g = d.new_page()
                for k, (size, s) in enumerate(lines if n == 0 else [(10, f"page {n + 1} of the text, with enough words on it to count as a text layer")]):
                    g.insert_text((50, 80 + 40 * k), s, fontsize=size)
                if mark and n == 0:
                    g.add_highlight_annot(fitz.Rect(50, 60, 200, 90))
            if subject:
                d.set_metadata({"subject": subject})
            d.save(p)
            return p

        body = (10, "Some words of an abstract so that the page has a text layer that is long enough to be read as text by the reader.")
        T1, T2 = "Quantum walks on a curved lattice", "Spin waves in a thin magnetic film"
        a2 = pdf("misc/a.pdf", [(18, T1), (10, "Ada Example"), (10, "arXiv:2101.00001v2 [quant-ph] 3 Feb 2021"), body])
        import shutil
        os.makedirs(os.path.join(L, "copy"))
        shutil.copy(a2, os.path.join(L, "copy", "same bytes.pdf"))
        pdf("misc/a-v1.pdf", [(18, T1), (10, "Ada Example"), (10, "arXiv:2101.00001v1 [quant-ph] 4 Jan 2021"), body])
        pdf("journal/walks.pdf", [(18, T1), (10, "Ada Example"), body], mark=True, subject="doi:10.1000/walks.1")
        pdf("journal/walks clean.pdf", [(18, T1), (10, "Ada Example"), body, body], subject="doi:10.1000/walks.1")
        pdf("journal/errata.pdf", [(18, "Erratum: " + T1), (10, "arXiv:2101.00001v2 [quant-ph]"), body], pages=1)
        pdf("books/no name.pdf", [(18, "Lectures on thin films and waves"), (10, "Bela Writer"), body])
        pdf("refs/old paper.pdf", [(18, "Notes on the arrival of waves"), (10, "Cora Author"), body])
        shut = [pdf(x, [(18, T2), (10, "Dan Person 10.1000/film.2"), body]) for x in
                ("people/PersonCV/x.pdf", "people/CV/x.pdf", "journal/Referees/1.pdf", "journal/Reply/2.pdf", "journal/reply_to_report.pdf", "Application 2020/plan.pdf", "応募書類/a.pdf", "a/DanCV2020.pdf")]
        num = pdf("from Referee/2101.00002.pdf", [(18, T2), body])
        plain = pdf("people/dan.pdf", [(18, "Dan Person"), (10, "Curriculum of my work, with one paper: 10.1000/film.2"), body])
        eve = pdf("people/eve.pdf", [(18, "Eve Other"), (10, "C u r r i c u l u m   V i t a e, with 10.1000/film.2"), body])
        shutil.copy(eve, os.path.join(L, "people", "eve again.pdf"))
        pdf("misc/photon.pdf", [(18, "The curriculum vitae of a photon"), (10, "arXiv:2101.00003v1 [quant-ph]"), body])
        back = pdf("journal/Referees/good.pdf", [(18, "A useful old paper"), body])
        poster = pdf("talks/board.pdf", [(24, "Spin waves in a thin film: our work"), (10, "see arXiv:2101.00002"), body])
        pdf("figs/plot.pdf", [(10, "x")], pages=1)
        pdf("misc/loose plot.pdf", [(10, "axis")], pages=1)
        with open(os.path.join(L, "misc", "broken.pdf"), "wb") as f:
            f.write(b"not a pdf")
        for p in shut + [num, back]:
            os.chmod(p, 0)   # opening one of them would fail and be counted as unreadable
        led = os.path.join(t, "ledger.yaml")
        with open(led, "w", encoding="utf-8") as f:
            f.write(f'- bibtex_key: Author:1987\n  title: Notes on the arrival of waves\n  authors: ["Author, Cora"]\n  year: 1987\n  doi: null\n  arxiv_id: null\n  notes: "copy = {L}/refs/old paper.pdf"\n'.replace(L, "~/lib"))
            f.write('- bibtex_key: Useful:1950\n  title: A useful old paper\n  authors: ["Useful, Fay"]\n  year: 1950\n  notes: "copy = ~/lib/journal/Referees/good.pdf"\n')
        rec = {"10.1000/walks.1": 0, "2101.00001": 0, "10.1000/film.2": 1, "2101.00002": 1}
        R = [{"id": 1, "metadata": {"titles": [{"title": T1}], "arxiv_eprints": [{"value": "2101.00001"}], "dois": [{"value": "10.1000/walks.1"}], "authors": [{"full_name": "Example, Ada"}], "publication_info": [{"journal_title": "J.Walks", "journal_volume": "3", "page_start": "14", "year": 2022}], "number_of_pages": 4}},
             {"id": 2, "metadata": {"titles": [{"title": T2}], "arxiv_eprints": [{"value": "2101.00002"}], "dois": [{"value": "10.1000/film.2"}], "authors": [{"full_name": "Person, Dan"}], "publication_info": [{"year": 2021}], "number_of_pages": 9}}]
        sent = []

        def fake(url):
            sent.append(urllib.parse.unquote_plus(url))
            return {"hits": {"hits": [R[n] for n in sorted({v for k, v in rec.items() if k in sent[-1]})]}} if "inspire" in url else {"message": {"items": []}}

        cfg = Config({"roots": [L], "state_dir": os.path.join(t, "state"), "ledger": led, "copy_word": "copy", "literature_dirs": "books|refs", "figure_dirs": r"(^|/)figs(/|$)", "skip_dirs": "^never$", "file_seconds": 30, "page_out": "curriculum\\s*vitae|履歴書",
                      "name_out": {"any": "応募", "dirs": r"(?<![a-z])(cvs?|referees?|reply|applications?)(?![a-z])", "files": r"(?<![a-z])(cv|reply)(?![a-z])", "joined": r"CV(?![a-z])|Referee"}})
        cfg.home = t
        os.makedirs(os.path.join(L, "never"))
        pdf("never/secret.pdf", [(18, "never entered"), body])
        log = []
        scan(cfg, get=fake, say=log.append)
        ix = load(cfg.file("index.json"), None)
        W, C = ix["works"], ix["count"]
        got = lambda *q: find(W, list(q))  # noqa: E731
        everything = json.dumps(load(cfg.file("readings.json"), {}), ensure_ascii=False) + json.dumps(ix, ensure_ascii=False)
        ok("a closed file leaves no trace but the count", C["closed by name"] == 10 and not any(os.path.relpath(p, L) in everything for p in shut))
        ok("a closed file was not opened (they are unreadable here)", C.get("unreadable") == 1)
        ok("a private paper with an ordinary name is dropped at page 1, and its duplicate too", C["closed by page 1"] == 2 and "Eve Other" not in everything and got("Eve") == [] and got("eve again") == [])
        ok("a paper with a number of its own stays, whatever its title says", len(got("photon", "curriculum")) == 1)
        ok("a heading spread out with blanks is seen", private_page(re.compile("履歴書"), "履 歴\u3000書") and not private_page(re.compile("履歴書"), "履歴現象"))
        ok("a line in the ledger brings a closed file back, unopened", [(x["ledger"], x["copies"][0]["closed"]) for x in got("Useful", "1950")] == [("Useful:1950", True)])
        ok("a skipped folder is not even listed", "never" not in everything and C["listed"] == sum(1 for dp, _, fn in os.walk(L) for f in fn if "never" not in dp))
        w = got("curved", "walks", "Example")
        ok("one record for one paper, by title words and author in any order", len(w) == 1 and w[0]["key"] == "inspire:1")
        ok("found by number and by a year one off", got("2101.00001") == w and got("Example", "2021", "walks") == w and got("Example", "2019", "walks") == [])
        v = collections.Counter(c["ver"] for c in w[0]["copies"])
        ok("versions are told apart, the published one first", v["published"] == 2 and v["arXiv v1"] == 1 and v["arXiv v2"] == 3 and best(w[0], True)["ver"] == "published")
        ok("one's own marks open first, an agent gets the clean copy", best(w[0], True)["marks"] == 1 and best(w[0], False)["marks"] == 0 and best(w[0], False)["ver"] == "published")
        ok("a one-page fragment is not a copy to trust", [c["sure"] for c in w[0]["copies"] if c["path"].endswith("errata.pdf")] == [False])
        s2 = got("thin", "magnetic", "film")
        sure = [c["path"] for x in s2 for c in x["copies"] if c["sure"]]
        ok("a CV that cites a DOI and a poster that mentions a number are not sure copies", plain not in sure and poster not in sure)
        ok("a closed file with a number in its name is listed by the number, unopened", any(c["path"] == num and c["closed"] for x in s2 for c in x["copies"]))
        ok("a book without a number is found by the author on page 1", [os.path.basename(x["copies"][0]["path"]) for x in got("Writer", "films")] == ["no name.pdf"])
        ok("the ledger's own line binds a file", [x["ledger"] for x in got("Author", "1987")] == ["Author:1987"] and got("Author", "1987")[0]["copies"][0]["sure"])
        ok("only numbers were sent out", sent and not re.search("Walks|Person|Writer|film:|wave", " ".join(re.sub(r"10\.1000/\S+", "", s) for s in sent), re.I))
        ok("the state folder is private", oct(os.stat(cfg.state).st_mode)[-3:] == "700" and oct(os.stat(cfg.file("index.json")).st_mode)[-3:] == "600")
        cases = os.path.join(t, "cases.json")
        save(cases, [{"expect": "curved lattice", "queries": ["Example walks", "2101.00001"]}])
        ok("the balance of the counts and the known searches", check(cfg, cases) == 0)
        save(cases, [{"expect": "curved lattice", "queries": ["nobody 1850"]}])
        ok("a lost paper fails the check", check(cfg, cases) == 1)
        n = len(sent)
        pdf("new/late.pdf", [(18, "A late arrival about spin foam"), (10, "Eve New"), body])
        os.unlink(os.path.join(L, "misc", "a-v1.pdf"))
        scan(cfg, get=fake, say=log.append)
        W = load(cfg.file("index.json"), None)["works"]
        ok("a new file appears by itself and only it is read", len(got("late", "foam")) == 1 and any(", 1 to read" in x for x in log[-3:]))
        ok("known numbers are not asked again", len(sent) == n)
        ok("a file that vanished keeps its reading for some days", any(p.endswith("a-v1.pdf") for p in load(cfg.file("gone.json"), {})))
        ok("--daily does nothing the second time in a day", scan(cfg, daily=True, get=fake, say=log.append) == 0 and "records" in log[-1])
        bibf = os.path.join(t, "r.bib")
        with open(bibf, "w") as f:
            f.write('@article{w,\n doi = "10.1000/walks.1",\n}\n@article{f,\n doi = "10.1000/film.2",\n}\n')
        rows, _ = table(cfg, bibf, os.path.join(L, "journal"), os.path.join(L, "none"))
        ok("the shared table names a sure copy inside the shared folder and nothing private", rows[0][1:3] == ("shared", "walks clean.pdf") and rows[1][1] == "not shared" and "people" not in str(rows))
        import contextlib
        import io
        o = io.StringIO()
        with contextlib.redirect_stdout(o):
            search(cfg, ["Koopman", "1931"])
        ok("nothing found says what was not looked at", "0 件" in o.getvalue() and "外した 12 個" in o.getvalue())
        cfg2 = Config(dict(cfg.d, page_out=cfg.d["page_out"] + "|on thin films"))
        cfg2.home = t
        os.utime(a2)
        scan(cfg2, get=fake, say=log.append)
        ix = load(cfg.file("index.json"), None)
        W = ix["works"]
        ok("a new word is tried again on the files read before, and only without a number", got("Writer", "films") == [] and ix["count"]["closed by page 1"] == 3 and len(got("photon", "curriculum")) == 1)
        ok("a file with a new date and the same bytes keeps its place", any(c["path"] == a2 for x in got("curved", "walks", "Example") for c in x["copies"]) and ix["count"]["unreadable"] == 1)
        with open(os.path.join(L, "journal", "walks clean.pdf"), "rb") as f:
            print_of = hashlib.sha256(f.read()).hexdigest()

        def lines(*rows):
            with open(led, "w", encoding="utf-8") as f:
                json.dump([{"bibtex_key": f"K:{i}", "notes": "copy = ~/lib/" + x} for i, x in enumerate(rows)], f)
            o = io.StringIO()
            with contextlib.redirect_stdout(o):
                rc = copies(cfg2)
            return rc, o.getvalue()

        rc, told = lines(f"journal/walks clean.pdf (4 pages, sha256 {print_of})", f"journal/walks.pdf (4 pages, sha256 {'0' * 64})", "journal/Referees/good.pdf (4 pages)")
        ok("copy lines: as recorded, written on since, kept closed", rc == 0 and "as recorded 1" in told and "written on since 1" in told and "not read here" in told)
        rc, told = lines(f"old place/x.pdf (4 pages, sha256 {print_of})", f"journal/walks.pdf (9 pages, sha256 {'0' * 64})", "gone.pdf (4 pages)")
        ok("copy lines: moved, another file, missing", rc == 1 and "MOVED" in told and "walks clean.pdf" in told and "OTHER" in told and "MISSING" in told)
        for p in shut + [num, back]:
            os.chmod(p, 0o600)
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
    if argv[:1] == ["--child"]:
        return child(*argv[1:6])
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="see the head of this file")
    ap.add_argument("--config", default=os.environ.get("LITERATURE_INDEX_CONFIG"), required=not os.environ.get("LITERATURE_INDEX_CONFIG"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--daily", action="store_true")
    s = sub.add_parser("search")
    s.add_argument("query", nargs="+")
    s.add_argument("-n", type=int, default=6)
    s.add_argument("--open", action="store_true")
    s.add_argument("--path", action="store_true")
    s = sub.add_parser("table")
    for k in ("--bib", "--shared", "--repo"):
        s.add_argument(k, required=True)
    s = sub.add_parser("check")
    s.add_argument("--cases", required=True)
    sub.add_parser("copies")
    s = sub.add_parser("words")
    s.add_argument("--near", required=True)
    a = ap.parse_args(argv)
    with open(os.path.expanduser(a.config), encoding="utf-8") as f:
        cfg = Config(json.load(f))
    if a.cmd == "scan":
        other = able_python()
        if other == "":
            print("no python3 here can import PyMuPDF and PyYAML: nothing was read (pip install --user pymupdf pyyaml)")
            return 3
        if other:
            os.execv(other, [other, os.path.abspath(__file__), *argv])
        return scan(cfg, a.daily)
    if a.cmd == "search":
        return search(cfg, a.query, a.n, a.open, a.path)
    if a.cmd == "check":
        return check(cfg, a.cases)
    if a.cmd == "copies":
        return copies(cfg)
    if a.cmd == "words":
        return near(cfg, a.near)
    rows, count = table(cfg, a.bib, a.shared, a.repo)
    for r in rows:
        print("| `%s` | %s | %s | %s |" % r)
    print(dict(count), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
