#!/usr/bin/env python3
"""board_ask_limits.py — two checks on a question before it goes to the owner (CONTRACT.md#owner-asks).

1. `limit_problem`: a question that asks to lift a limit ("a promise", "a rule", "we do not …") says where that limit
   comes from. A limit the work side set for one job is copied from handover to handover until it reads as the owner's
   promise, and the owner is then asked for a permission nobody needs. Measured: the asking side had written "a promise
   of the work side" into the prior record, the ledger dropped the line, and the owner answered a question about a
   promise that was never made.
2. `waiting_problem`: a question says which work stops while there is no answer. Measured: a question marked "no hurry"
   held a discussion for eight hours, although the recommended answer could have stood in for the owner's; that the
   discussion had stopped was written nowhere the owner could read it.

The rule for both = claude-config conventions/requirements-from-source.md#holds-need-source. Pure functions; the
wording they read is Japanese. A limit lifted without a ruling is not decided here: the text names what stays with the
owner whoever wrote it.
"""
import re

LIMIT_GROUNDS = ('choice', 'policy')              # a guard, a protected part and a send have checks of their own
WAITING_GROUNDS = ('choice', 'policy', 'fact')    # with the others, what is asked about is itself what waits
MAX_WAITING = 300

LIFT_RE = re.compile(r'(?:約束|決まり|縛り|決め|取り決め|制限|しない|写さない|置かない|書かない)[^。]{0,24}'
                     r'(?:外す|外し|変え|やめ|広げ|緩め|解[くき])')
OWN_RE = re.compile(r'作業の側の(?:約束|決め|決まり|取り決め)')
QUOTE_OR_DAY_RE = re.compile(r'「[^」]+」|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日')
RULE_RE = re.compile(r'CLAUDE\.md|\bconventions/|規則\s*\d')
SECTION_RE = re.compile(r'\.md#|§|の節|#[a-z][a-z0-9]*-[a-z0-9-]+')
COPY_RE = re.compile(r'引き継ぎ|依頼書|作業書|hand-?o(?:ff|ver)|-spec\b|-request\b')   # a copy of the limit is not where it comes from
NONE_RE = re.compile(r'^\s*[（(]?\s*(?:無し|なし|無い|ない|none)(?![ぁ-ん])', re.I)
WAITING_RE = re.compile(r'^\s*止まる\s*[=＝:：]\s*(?P<stop>.+?)\s*[/／]\s*進める\s*[=＝:：]\s*(?P<go>.+?)\s*$', re.S)

KEPT = '守りの道具・規則の文書・任された範囲・外への発信・原稿の保護された所・お金と予定・共著者が主筆の文書'
WAITING_FORM = "--while-waiting '止まる = <仕事、 無ければ なし> / 進める = <仕事、 無ければ なし>'"


def has_source(prior, terms=(), names=()):
    """The prior record names the owner's words (a quote or a day), a rule, or what was searched without a hit."""
    p = (prior or '').strip()
    if NONE_RE.match(p):
        return '範囲' in p and any((t or '').strip() for t in terms or [])
    owner = any(n and n in p for n in ('本人', 'オーナー', 'owner', *names))
    return (bool(owner and QUOTE_OR_DAY_RE.search(p)) or bool(RULE_RE.search(p))
            or bool(SECTION_RE.search(p) and not COPY_RE.search(p)))


def limit_problem(ground, text, effect, prior, terms=(), names=()):
    """'' unless the question lifts a limit without saying where the limit comes from."""
    if ground not in LIMIT_GROUNDS or not LIFT_RE.search(f'{text or ""}。{effect or ""}') or has_source(prior, terms, names):
        return ''
    own = ('前の記録に「作業の側の」 と書いてある = 本人の許可は要らない見込み。 ' if OWN_RE.search(prior or '') else '')
    return ('制約 (約束・決まり・〜しない) を外す問いだが、 前の記録にその制約の出どころが無い。 ' + own
            + '--prior に、 本人の発言 (日付か引用) か、 規則の file と節を書く。 引いて見つからなければ、 引いた語を --prior-term に、'
              ' 「無し (見た範囲 = …)」 を --prior に書く。 初めの文を作業の側が書いたと辿れたら、 問わずに外して返事に 1 行。'
            + f' ただし {KEPT}の限りは、 書いたのが作業の側でも外さずに問う'
              ' (claude-config conventions/requirements-from-source.md#holds-need-source)')


def waiting_parts(waiting):
    """(work that stops, work that goes on), '' for none; None when the form cannot be read."""
    m = WAITING_RE.match(waiting or '')
    if not m:
        return None
    return tuple('' if NONE_RE.match(m.group(k)) else ' '.join(m.group(k).split()) for k in ('stop', 'go'))


def waiting_problem(ground, waiting, wording=None):
    """'' when the question says what stops without an answer. `wording(text)` = why the owner cannot read a text, or ''."""
    if ground not in WAITING_GROUNDS:
        return ''
    w = (waiting or '').strip()
    if not w:
        return (f'答えが無い間に止まる仕事を書く: {WAITING_FORM}。 取り消せる内部の仕事 (議論・計算・下調べ) は、 推す答えを仮に'
                '置いて進める側に書く。 確認を待つ実装・守られた file・原稿の保護された所・外への発信は、 止まる側')
    if len(w) > MAX_WAITING:
        return f'答えが無い間の仕事 (--while-waiting) は {MAX_WAITING} 字まで (今 {len(w)} 字)'
    parts = waiting_parts(w)
    if parts is None:
        return f'答えが無い間の仕事を読めない。 形 = {WAITING_FORM}'
    why = wording(parts[0]) if wording and parts[0] else ''
    return f'止まる仕事は本人が読む文に出る。 {why}' if why else ''


def waiting_line(waiting):
    """The line of the owner's block: only when some work stops."""
    parts = waiting_parts(waiting)
    return f'　答えが無い間、 止まる仕事: {parts[0]}' if parts and parts[0] else ''


def selftest():
    fails = []

    def check(cond, msg):
        print(('PASS ' if cond else 'FAIL ') + msg)
        if not cond:
            fails.append(msg)
    lift = '結果を、 共有の置き場に置いてよいですか'
    eff = '本人が読んで決めるまで写さない、 という今の約束を、 この分だけ外します'
    own = '本人が読んで決めるまで写さない、 という作業の側の約束 (前提 = 形が未決)'
    why = limit_problem('policy', lift, eff, own, ['写さない'])
    check('出どころが無い' in why and '許可は要らない見込み' in why, '作業の側の約束を外す問いは立てず、 許可が要らない見込みと言う')
    check(all(w in why for w in ('守りの道具', '規則の文書', '任された範囲', '外への発信', '保護された所', 'お金と予定', '共著者')),
          '断りの文は、 書いたのが作業の側でも外さない物を全部並べる')
    check('辿れたら' in why and '無し (見た範囲' in why, '断りの文は、 辿れたときだけ外すことと、 見つからないときの書き方を言う')
    check(limit_problem('choice', lift, eff, '', []), '前の記録が空なら立てない')
    check(not limit_problem('policy', lift, eff, '本人 3/4「読むまで置かないで」', ['置く']), '本人の発言 (引用) が在れば立つ')
    check(not limit_problem('policy', lift, eff, '3 月 4 日の本人の指示', ['置く']), '本人の発言 (日付) が在れば立つ')
    check(limit_problem('policy', lift, eff, '3/4 の引き継ぎ書に在る', ['置く']), '日付だけで本人の発言と言わない物は、 出どころに数えない')
    check(not limit_problem('policy', lift, eff, '名前さん 3/4 の指示', ['置く'], ['名前さん']), '掲示板が名指す本人の名でも読む')
    check(not limit_problem('policy', lift, eff, 'conventions/x.md#keep-private の決まり', ['置く']), '規則の節が在れば立つ')
    check(not limit_problem('policy', lift, eff, '設計記録の「置き場」 の節', ['置く'])
          and limit_problem('policy', lift, eff, 'plans/night-handoff.md#next-steps', ['置く'])
          and limit_problem('policy', lift, eff, '引き継ぎ書の 10 の節', ['置く']), '引き継ぎ書・依頼書の節は、 写しなので出どころに数えない')
    check(not limit_problem('policy', lift, eff, '無し (見た範囲 = 会話の記録と台帳)', ['置く', 'share']),
          '引いて見つからなければ、 語と範囲を書いて立つ (黙って外させない)')
    check(limit_problem('policy', lift, eff, '無し (見た範囲 = 会話の記録)', []), '「無し」 でも、 引いた語が無ければ立てない')
    check(not limit_problem('policy', '机を買ってよいですか', '席が 1 つ増えます', '', []), '制約を外さない問いには求めない')
    check(not any(limit_problem(g, lift, eff, '', []) for g in ('rule', 'protected', 'outbound', 'fact')),
          '守られた file・送る問い・事実の問いは、 この検査の外')
    check('止まる仕事を書く' in waiting_problem('choice', ''), '欄の無い選ぶ問いは立てない')
    check(all(waiting_problem(g, '') for g in WAITING_GROUNDS) and not any(waiting_problem(g, '') for g in ('rule', 'protected', 'outbound')),
          '選ぶ・方針・事実の問いに求め、 当てる・送る問いには求めない')
    check('守られた file' in waiting_problem('policy', '') and '取り消せる' in waiting_problem('policy', ''),
          '断りの文は、 仮に進めてよいのは取り消せる内部の仕事だけと言う')
    check('読めない' in waiting_problem('choice', '急がない'), '形の違う値は断る')
    check(not waiting_problem('choice', '止まる = なし / 進める = 下調べ') and waiting_line('止まる = なし / 進める = 下調べ') == '',
          '止まる仕事が無ければ、 本人の段に 1 字も足さない')
    check(waiting_line('止まる = 2 人の議論 / 進める = なし') == '　答えが無い間、 止まる仕事: 2 人の議論', '止まる仕事が在れば、 段に 1 行出る')
    check(waiting_parts('止まる＝ないしょの話／進める：計算') == ('ないしょの話', '計算'), '全角の印も読み、 「ない」 で始まる語を無しと読まない')
    check('読めない語' in waiting_problem('choice', '止まる = x.py の直し / 進める = なし', lambda t: '読めない語' if '.py' in t else ''),
          '本人が読む側だけ、 作業の語を断る')
    check(not waiting_problem('choice', '止まる = なし / 進める = x.py の直し', lambda t: '読めない語' if '.py' in t else ''),
          '進める側の語は本人の段に出ないので断らない')
    print('selftest:', 'OK' if not fails else f'{len(fails)} FAIL')
    return 1 if fails else 0


if __name__ == '__main__':
    raise SystemExit(selftest())
