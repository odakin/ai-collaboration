#!/usr/bin/env python3
"""文書の数を # に伏せて出す — 検収する側が、 書かれた値を見る前に原典から値を写すため。--selftest 内蔵。

いつ使うか
----------
他の書き手 (人・別の agent) が書いたノートの表を、 原典と独立に照らすとき。 ノートの値を先に見ると、
原典の読み (どの行・どの版・どの誤差か) をノートに合わせて選んでしまう。 数を伏せた文で「どの原典の・
どの表か」 だけを拾い、 原典から写し終えてから元の文を開く。
手順の正本 = conventions/physics-verification-cycle.md#originals-first-note-review。

使い方
------
  mask-numbers.py NOTE.md [NOTE2.md ...]     数を伏せた全文
  mask-numbers.py NOTE.md --keep 'Table \\d+'  正規表現に当たる所は残す (何度でも)

残すもの (原典を引くのに要る): URL・markdown の link の行き先・arXiv の番号・1900〜2099 の年・日付・
字に続く数 (NIST-17、 h2017、 表 5 の「表」 の直後は空白が入るので伏せる = 要るなら --keep)。
伏せるもの: それ以外の数の全部 (整数も。 小数だけを伏せると、 整数で書かれた表の値が先に見える)。
添字の Unicode の数字 (10⁻⁹ など) は残る = 値の大きさは分かる。

⚠️ 伏せた文にも、 語で書かれた結論 (「一致する」「合わない」) は残る。 見たくなければ --keep では消せない =
結論の節を読まない。
"""
from __future__ import annotations

import argparse
import re
import sys

KEEP = [
    r"https?://[^\s)>\]]+",                       # URL
    r"\]\([^)]*\)",                               # markdown の link の行き先
    r"(?<![\d.])\d{4}\.\d{4,5}(?:v\d+)?(?!\d)",   # arXiv の新しい番号
    r"[a-z-]+(?:\.[A-Z]{2})?/\d{7}(?:v\d+)?",     # arXiv の古い番号
    r"(?<!\d)(?:19|20)\d\d-\d\d-\d\d(?!\d)",      # 日付
    r"(?<![\d.,])(?:19|20)\d\d(?![\d.])",         # 年
    r"[A-Za-z_][A-Za-z_-]*\d+(?![\d.]*\d*\()",    # 字に続く数 = 識別子 (NIST-17)
]
NUMBER = re.compile(r"(?:[-−+±]\s?)?(?:\d+(?:[.,]\d+)*|\.\d+)(?:\(\d+\))?")


def mask(text, keep=()):
    pats = re.compile("|".join(f"(?:{p})" for p in list(keep) + KEEP))
    out, pos = [], 0
    for m in pats.finditer(text):
        out.append(NUMBER.sub("#", text[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(NUMBER.sub("#", text[pos:]))
    return "".join(out)


def selftest():
    ok = True

    def check(name, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("ok  " if cond else "NG  ") + name)

    # 値はどれも合成
    src = ("| NIST-17 | −66 | 88 | 1.234567(89) |\n[Doe 2013](https://arxiv.org/abs/1301.12345) は 12.5 ± 0.4、"
           " 2013-05-06 に公開。 hep-ex/0301001v2 と 1301.12345v2 の Table 5 で x=(470,467,.245)。")
    got = mask(src)
    for value in ("66", "88", "1.234567", "(89)", "12.5", "0.4", "470", "467", ".245"):
        check(f"値 {value} が消える", value not in got)
    for name in ("NIST-17", "https://arxiv.org/abs/1301.12345", "2013-05-06", "hep-ex/0301001v2", "1301.12345v2", "Doe 2013"):
        check(f"{name} が残る", name in got)
    check("既定では Table の番号も伏せる", "Table 5" not in got and "Table" in got)
    check("--keep で残せる", "Table 5" in mask(src, [r"Table \d+"]))
    check("整数だけの表も伏せる (歯)", mask("| a | 640 | 380 |") == "| a | # | # |")
    check("数の無い文は変わらない", mask("値は合う") == "値は合う")
    print("selftest: " + ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--keep", action="append", default=[], metavar="REGEX")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if not a.files:
        ap.error("文書の path が要る")
    for path in a.files:
        with open(path, encoding="utf-8") as fh:
            print(f"--- {path} (数を # に伏せた)")
            print(mask(fh.read(), a.keep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
