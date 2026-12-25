#!/usr/bin/env python3
"""window_name.py — the one place that makes a window's name in an app's list, and reads one back.

The rule (the table and the reasons) = claude-config conventions/multi-session-coordination.md#window-names. In short:

  a standing window          <case><joint><desk> [<model family>]   例の論文の対話所 [fable]
    a second one of a desk   <case><joint><desk> <n> [<family>]     例の論文の検収所 2 [opus]
  a window that closes when  <the work> [<model family>]          承認を 1 回で通す直し [opus]
  its work is done

The joint is の unless the board's settings give the case another one (`case_joints`: none at all, or a space before の
after a name in Latin letters), as the words of the case are given there too (`case_names`, board_config.py). The other
standing windows of a case then read like the name the owner gave its first one. `of_project` and `standing … --board`
look both up by the project's key, so a title typed by hand takes the same form as one the board makes.

Only the family of the model goes in the brackets: no version, no effort. A name written by hand, or left from an older
form (tags in front, " · opus xhigh" at the end), gives the same work through `work_of`, so old and new names of one piece
of work compare equal. `--selftest`; `--examples FILE` checks that the table in the rule's document is what this file makes.

  python3 window_name.py name WORK --model MODEL       the name of a window that closes when its work is done
  python3 window_name.py standing CASE DESK --model M  the name of a standing window (--n 2 = the second window of that desk)
  python3 window_name.py standing PROJECT DESK --model M --board DIR   the same, the case looked up in the board's settings
  python3 window_name.py rename NAME --model MODEL     the same name after the window changed to another model
"""
import argparse
import os
import re
import sys

DESKS = ('指揮所', '書記所', '検収所', '対話所', '弁護役')
FAMILIES = ('fable', 'opus', 'sonnet', 'haiku', 'sol', 'astra', 'terra', 'luna')
SAME_FAMILY = {'mythos': 'fable'}
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max', 'ultra')
WORK_LIMIT = 40
JOINT = 'の'   # between the case and the desk, where the board's `case_joints` gives the case no other

_FAM = '|'.join((*FAMILIES, *SAME_FAMILY))
_EFF = '|'.join(EFFORTS)
# a model as people and tools wrote it in a name: "opus", "Opus 5.5", "claude-opus-5-5", "gpt-6.2-sol"
_MODEL = rf'(?:claude-|gpt-[\d.]+-)?(?:{_FAM})(?:[-\s]?\d+(?:[.-]\d+)*)?(?:\[1m\])?'
_FRONT = re.compile(r'^\s*(?:⇄\S+\s+)?(?:\[[^\[\]]*\]\s*)*')   # "⇄<account>" = the mark the account mirror puts on a copied session
_TAIL = re.compile(
    rf'\s*(?:\[\s*(?:model:\s*)?{_MODEL}(?:\s+(?:{_EFF}))?\s*\]'          # [opus]  [model: opus xhigh]
    rf'|[·・|/]\s*{_MODEL}(?:\s+(?:{_EFF}))?'                              # · opus xhigh
    rf'|[(（]\s*{_MODEL}(?:\s+(?:{_EFF}))?\s*[)）]'                        # （Sol）
    rf'|\s{_MODEL}\s+(?:{_EFF}))\s*$', re.I)                               # opus xhigh with nothing before it


def family(model):
    """'claude-opus-5-5' → 'opus', 'gpt-6.2-sol' → 'sol', 'Fable 5.2 xhigh' → 'fable'; '' when the model names none."""
    m = re.search(rf'(?<![a-z])({_FAM})(?![a-z])', (model or '').lower())
    return SAME_FAMILY.get(m.group(1), m.group(1)) if m else ''


def work_of(name):
    """The name without its tags in front and its model at the end, in every form in use, with the spaces folded."""
    s = ' '.join(_FRONT.sub('', name or '').split())
    while True:
        t = _TAIL.sub('', s).rstrip()
        if t == s or not t:
            return s
        s = t


def family_in(name):
    """The model family the name shows at its end, or ''."""
    s = ' '.join((name or '').split())
    m = _TAIL.search(s)
    return family(m.group(0)) if m else ''


def same_work(a, b):
    """True when two names, old form or new, are of the same work."""
    return bool(work_of(a)) and work_of(a) == work_of(b)


def name(work, model, limit=WORK_LIMIT):
    """The name of a window: the work, cut to `limit`, then the model's family. Whatever model, version or effort the
    given words already end with is dropped first, so a hand-written title comes out in the same form."""
    w = work_of(work)
    if limit and len(w) > limit:
        w = w[:limit - 1] + '…'
    f = family(model)
    return f'{w} [{f}]' if f else w


def standing(case, desk, model='', joint=JOINT, n=1):
    """The name of a standing window: 例の論文 + 対話所 + fable → 例の論文の対話所 [fable]. `n` = which window of that desk it
    is: the first carries no number, so its name does not move when a second one is raised (検収所, 検収所 2, 検収所 3)."""
    if desk not in DESKS:
        raise ValueError(f'desk {desk!r} is not one of {"・".join(DESKS)}')
    if not 1 <= int(n) <= 99:
        raise ValueError(f'the number of a desk is 1 to 99, not {n!r}')
    return name(f'{" ".join((case or "").split())}{joint}{desk}' + (f' {int(n)}' if int(n) > 1 else ''), model, limit=None)


def case_form(project, settings=None):
    """(the words, the joint) of a project's standing windows by the board's settings; a project in neither table shows its key."""
    s = settings or {}
    return (s.get('case_names') or {}).get(project) or project, (s.get('case_joints') or {}).get(project, JOINT)


def of_project(project, desk, model='', settings=None, n=1):
    """The name of a project's standing window, its case looked up in the board's settings (board_config.load)."""
    case, joint = case_form(project, settings)
    return standing(case, desk, model, joint, n)


_NTH = re.compile(rf'^(.*(?:{"|".join(DESKS)})) ([2-9]|[1-9][0-9])$')


def desk_number(shown):
    """Which window of its desk a name shows: 2 for 例の論文の検収所 2 [opus], 1 for a name without a number."""
    m = _NTH.match(work_of(shown))
    return int(m.group(2)) if m else 1


def case_and_desk(shown, settings=None):
    """('例の論文', '検収所') for a standing window's name, its number left out (desk_number), ('', '') for any other. A name
    joined without の is read only with the board's settings: 新しい検収所 alone does not say whether 新しい is a case."""
    w = work_of(shown)
    m = _NTH.match(w)
    w = m.group(1) if m else w
    for desk in DESKS:
        if not w.endswith(desk):
            continue
        for project in (settings or {}).get('case_joints') or {}:
            if w == work_of(of_project(project, desk, '', settings)):
                return case_form(project, settings)[0], desk
        head = w[:-len(desk)]
        if head.endswith(JOINT) and len(head) > len(JOINT):
            return head[:-len(JOINT)].rstrip(), desk
    return '', ''


def rename(old, model):
    """The same window's name after its model changed (nothing else in the name moves)."""
    return name(old, model, limit=None)


def example_rows(text):
    """The rows of the rule's table: (the form, the example), read between its anchor and the next heading."""
    part = text.split('<a id="window-names"></a>', 1)
    if len(part) < 2:
        return []
    rows = []
    for line in re.split(r'\n#{2,4} ', part[1])[0].splitlines():
        cells = [c.strip().strip('`') for c in line.strip().strip('|').split('|')]
        if line.lstrip().startswith('|') and len(cells) >= 3 and cells[2].endswith(']'):
            rows.append((cells[1], cells[2]))
    return rows


def check_examples(text):
    """The examples this file would not make, as lines; a table with no example is itself a finding."""
    rows = example_rows(text)
    if not rows:
        return ['no example found under #window-names']
    bad = []
    for form, example in rows:
        f = family_in(example)
        case, desk = case_and_desk(example)
        made = standing(case, desk, f, n=desk_number(example)) if desk else name(work_of(example), f)
        if made != example:
            bad.append(f'{form}: the document says {example}, this file makes {made}')
    return bad


def selftest():
    bad = []

    def check(got, want, what):
        if got != want:
            bad.append(f'{what}: {got!r}, wanted {want!r}')

    for model, want in (('claude-opus-5-5', 'opus'), ('opus', 'opus'), ('claude-fable-5-2[1m]', 'fable'), ('claude-mythos-5', 'fable'),
                        ('gpt-6.2-sol', 'sol'), ('gpt-6.2-astra', 'astra'), ('', ''), (None, ''), ('solver', ''), ('gpt-6.2', '')):
        check(family(model), want, f'family of {model!r}')
    work = '合成の依頼 A の見直し'
    for old in (work, f'[local推奨] [model: opus xhigh] {work}', f'[worktree推奨] {work}', f'{work} · opus xhigh', f'{work} · Opus 5.5 xhigh',
                f'⇄acct [local推奨][model: Fable 5.1 xhigh] {work}', f'{work} · gpt-6.2-sol xhigh', f'{work} [opus]', f'{work} [model: Opus 5.5 xhigh]', f'{work} [model: opus xhigh] · opus xhigh',
                f'[local推奨] {work} · fable max', f'{work}（Sol）', f'  {work}   [fable] ', f'{work} opus xhigh'):
        check(work_of(old), work, f'work of {old!r}')
        check(name(old, 'claude-opus-5-5'), f'{work} [opus]', f'name from {old!r}')
    # the model's word inside the work, and brackets that are not a model, stay
    for kept in ('fable の検証', 'Codex の Sol を選ぶ直し', '図 [旧版]', '雑用の指揮役 (11/19)', 'Opus', '題に xhigh が残る件'):
        check(work_of(kept), kept, f'kept {kept!r}')
    check(name('x' * 60, 'opus'), 'x' * 39 + '… [opus]', 'a long work is cut, the family is not')
    check(name('表の直し · opus xhigh', ''), '表の直し', 'no model known = no brackets')
    check(standing('例の論文', '対話所', 'claude-fable-5-2'), '例の論文の対話所 [fable]', 'a standing window')
    check((standing('例の論文', '弁護役', 'fable'), case_and_desk('例の論文の弁護役 [fable]')),
          ('例の論文の弁護役 [fable]', ('例の論文', '弁護役')), 'the window that defends the value of a work')
    check((standing('例の論文', '検収所', 'opus', n=2), standing('例の論文', '検収所', 'opus', n=1), case_and_desk('例の論文の検収所 2 [opus]'),
           desk_number('例の論文の検収所 2 [opus]'), desk_number('例の論文の検収所 [opus]'), desk_number('検収所 2 の直し [opus]')),
          ('例の論文の検収所 2 [opus]', '例の論文の検収所 [opus]', ('例の論文', '検収所'), 2, 1, 1), 'a second window of the same desk')
    check((case_and_desk('検収所 2 の直し [opus]'), case_and_desk('例の論文の検収所 1 [opus]'), rename('例の論文の検収所 2 [opus]', 'fable')),
          (('', ''), ('', ''), '例の論文の検収所 2 [fable]'), 'a number elsewhere is not one of a desk')
    check((case_and_desk('例の案件の検収所 [opus]'), case_and_desk('検収所の直し [opus]'), case_and_desk('の検収所')),
          (('例の案件', '検収所'), ('', ''), ('', '')), 'the case and the desk read back')
    tables = {'case_names': {'proj-a': '例の案件', 'proj-b': 'なんでも例', 'proj-c': 'Example–Case'}, 'case_joints': {'proj-b': '', 'proj-c': ' の'}}
    made = [of_project(p, '書記所', 'claude-opus-5-5', tables) for p in ('proj-a', 'proj-b', 'proj-c', 'proj-d')]
    check(made, ['例の案件の書記所 [opus]', 'なんでも例書記所 [opus]', 'Example–Case の書記所 [opus]', 'proj-dの書記所 [opus]'],
          "the case and the joint from the board's settings")
    check([case_and_desk(n, tables) for n in made], [('例の案件', '書記所'), ('なんでも例', '書記所'), ('Example–Case', '書記所'), ('proj-d', '書記所')],
          'the four forms read back')
    check([(n, case_and_desk(n, tables)) for n in (of_project(p, '書記所', 'opus', tables, n=2) for p in ('proj-a', 'proj-b', 'proj-c'))],
          [('例の案件の書記所 2 [opus]', ('例の案件', '書記所')), ('なんでも例書記所 2 [opus]', ('なんでも例', '書記所')),
           ('Example–Case の書記所 2 [opus]', ('Example–Case', '書記所'))], 'a second window in the forms of the settings')
    check((case_and_desk('なんでも例書記所 [opus]'), case_and_desk('新しい書記所 [opus]', tables), case_and_desk('なんでも例書記所の直し [opus]', tables)),
          (('', ''),) * 3, 'a name without の is a desk only for a case the settings join that way')
    check(rename('なんでも例書記所 [opus]', 'fable'), 'なんでも例書記所 [fable]', 'a change of model keeps the joint')
    check(rename('例の案件の検収所 [opus]', 'claude-fable-5-2'), '例の案件の検収所 [fable]', 'the name after a change of model')
    check(rename('[local推奨] [model: opus xhigh] ' + 'y' * 50, 'sol'), 'y' * 50 + ' [sol]', 'a rename does not cut')
    check(family_in('例の案件の検収所 [opus]') + family_in('x · fable xhigh') + family_in('図 [旧版]'), 'opusfable', 'the family read back')
    check((same_work('[local推奨] a b', 'a  b [sol]'), same_work('a', 'b'), same_work('', '')), (True, False, False), 'same work')
    try:
        standing('x', '会議室')
        bad.append('an unknown desk was accepted')
    except ValueError:
        pass
    doc = '### <a id="window-names"></a>names\n\n| w | form | example |\n|---|---|---|\n| s | c の d | 例の案件の検収所 [opus] |\n\n## next\n| a | b | 別の節 [opus xhigh] |\n'
    check(check_examples(doc), [], 'a table that agrees')
    check(len(check_examples(doc.replace('[opus] |\n\n', '[opus xhigh] |\n\n'))), 1, 'a table that disagrees')
    check(check_examples(doc.replace('検収所 [opus]', '検収所 2 [opus]')), [], 'a table with a second window of a desk')
    check(check_examples('nothing'), ['no example found under #window-names'], 'no table')
    print('\n'.join('FAIL ' + b for b in bad) or 'window_name selftest: ok')
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--selftest', action='store_true')
    ap.add_argument('--examples', metavar='FILE', help='the rule\'s document: exit 1 when its table is not what this file makes')
    ap.add_argument('words', nargs='*', metavar='name WORK | standing CASE DESK | rename NAME')
    ap.add_argument('--model', default='')
    ap.add_argument('--n', type=int, default=1, help='with standing: which window of that desk (2 = the second one)')
    ap.add_argument('--board', metavar='DIR', help='with standing: CASE is a project key, looked up in this board\'s settings')
    a = ap.parse_args(argv)
    if a.selftest:
        return selftest()
    if a.examples:
        with open(a.examples, encoding='utf-8') as f:
            bad = check_examples(f.read())
        print('\n'.join(bad) or 'the examples agree')
        return 1 if bad else 0
    made = {('name', 2): name, ('standing', 3): standing, ('rename', 2): rename}.get((a.words[0] if a.words else '', len(a.words)))
    if made is None:
        ap.error('say name WORK, standing CASE DESK, or rename NAME')
    if made is not standing and (a.board or a.n != 1):
        ap.error('--board and --n go with standing')
    if a.board:
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import board_config
        print(of_project(*a.words[1:], a.model, board_config.load(os.path.expanduser(a.board)), n=a.n))
        return 0
    print(standing(*a.words[1:], a.model, n=a.n) if made is standing else made(*a.words[1:], a.model))
    return 0


if __name__ == '__main__':
    sys.exit(main())
