#!/usr/bin/env python3
"""board_ask_limits.py — three checks on a question before it goes to the owner (CONTRACT.md#owner-asks).

1. `limit_problem`: a question that asks to lift a limit ("a promise", "a rule", "we do not …") says where that limit
   comes from. A limit the work side set for one job is copied from handover to handover until it reads as the owner's
   promise, and the owner is then asked for a permission nobody needs. Measured: the asking side had written "a promise
   of the work side" into the prior record, the ledger dropped the line, and the owner answered a question about a
   promise that was never made.
2. `waiting_problem`: a question says which work stops while there is no answer. Measured: a question marked "no hurry"
   held a discussion for eight hours, although the recommended answer could have stood in for the owner's; that the
   discussion had stopped was written nowhere the owner could read it.
3. `stance_problem`: a question that makes the owner settle a position (a premise, a definition, what to build on) while
   nothing waits for it is not asked: the recommended position stands for now, marked as such, and the owner says when
   it is decided. Measured: such questions, repeated in the closing box, hurried an owner who was still thinking. Two marks
   only (the form "…, で決めてよいですか"; and a prior record that quotes the owner's words as still thinking, unless the question
   already ends in the form the refusal tells the writer to use): replayed on the whole ledger they hit those questions
   and nothing else. The bare word "検討中" is no mark: it also stands in priors of permissions and errands. Other wording
   passes; the rule is what stops it (claude-config conventions/concise-output.md#thinking-not-asked). A check before
   implementation (ground `policy`) is not a position.

The rule for the first two = claude-config conventions/requirements-from-source.md#holds-need-source. Pure functions; the
wording they read is Japanese. A limit lifted without a ruling is not decided here: the text names what stays with the
owner whoever wrote it.
"""
import re

LIMIT_GROUNDS = ('choice', 'policy')              # a guard, a protected part and a send have checks of their own
WAITING_GROUNDS = ('choice', 'policy', 'fact')    # with the others, what is asked about is itself what waits
STANCE_GROUNDS = ('choice', 'fact')
MAX_WAITING = 300

STANCE_RE = re.compile(r'、\s*で決めて(?:よい|いい)(?:です)?か')
THINKING_RE = re.compile(r'検討中の(?:発言|言葉|考え)')
PLAIN_ASK_RE = re.compile(r'て(?:よい|いい)(?:です)?か|にしますか')   # the two endings the refusal names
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


def stance_problem(ground, text, prior, waiting):
    """'' unless the question settles a position that nothing waits for."""
    text = text or ''
    if ground not in STANCE_GROUNDS or not (
            STANCE_RE.search(text) or (THINKING_RE.search(prior or '') and not PLAIN_ASK_RE.search(text))):
        return ''
    if (waiting_parts(waiting) or ('', ''))[0]:
        return ''
    return ('立場 (前提・定義・何を土台に置くか・読みの確かめ) を決めさせる問いで、 答えが無くても止まる仕事は無い = 立てない。 推しを仮に置いて進め、'
            ' 仮だと書き、 頁の「分かれ道」 の欄に並べて、 在る事を 1 回だけ伝える (「お答え待ち」 と書かず、 箱にも入れない)。 本人が決めたと言ったら記録する。'
            ' 許しか、 人に見せる物の形か、 事務の選びなら、 問いの終わりを「〜してよいですか」「〜にしますか」 に直す。'
            " 本当に止まる仕事が在るなら、 --while-waiting の「止まる」 に書く (claude-config conventions/concise-output.md#thinking-not-asked)")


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
    idle, stops = '止まる = なし / 進める = 計算', '止まる = 締め切りの在る原稿の 1 節 / 進める = なし'
    pos = '連続な場合も同じ置き方とする、 で決めてよいですか'
    check('分かれ道' in stance_problem('choice', pos, '無し (見た範囲 = 記録)', idle), '立場を決めさせる問いは、 止まる仕事が無ければ立てない')
    check('分かれ道' in stance_problem('fact', 'この読みで合っていますか', '本人 1/2「並べたい」(検討中の発言)', idle), '前の記録が検討中と言う問いも立てない')
    check(not stance_problem('choice', pos, '', stops), '止まる仕事が書いて在れば立てる')
    check(not any(stance_problem(g, t, p, idle) for g, t, p in (
        ('choice', 'この日程で返事を送ってよいですか', '本人 1/2「検討中」'), ('choice', 'この机を買いますか', '記録 1/2 = 机は検討中'),
        ('fact', '提出先は学科で合っていますか', '様式の改訂は事務が検討中 (1/2)'))),
          '前の記録に「検討中」 の語が在るだけの、 許しと事務の問いは立てる')
    inn, mark = '宿は駅前のほうにする、 で決めてよいですか', '本人 1/2「どちらも良い」(検討中の発言)'
    check('〜にしますか' in stance_problem('choice', inn, '無し', idle)
          and not any(stance_problem('choice', t, mark, idle) for t in ('宿は駅前のほうにしますか', 'この宿を予約してよいですか')),
          '事務の選びが決める形で書かれて断られても、 断る文のとおりに終わりを直せば、 前の記録が何でも立つ')
    check(not any(stance_problem(g, t, '本人 1/2「直す」', idle) for g, t in (
        ('choice', 'この文面で送ってよいですか'), ('choice', '図に誤差の帯を入れますか'), ('choice', '宿は駅前のほうにしますか'),
        ('policy', 'この方針で作り始める、 で決めてよいですか'), ('rule', '候補のとおり当ててよいですか'))),
          '許し・人に見せる物の形・事務の選び・実装の前の確認は、 今までどおり立てる')
    print('selftest:', 'OK' if not fails else f'{len(fails)} FAIL')
    return 1 if fails else 0


if __name__ == '__main__':
    raise SystemExit(selftest())
