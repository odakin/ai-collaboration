"""A request or submit is told which other open requests change the same file (board_same_file.notice_lines); nothing
is stopped. Runs on a temporary workspace with the board's own path helpers (touch_state, norm_touch, touch_overlaps)."""
import datetime as dt
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import test_board as tb
import board_same_file as sf

board = tb.board
LATER = tb.NOW + dt.timedelta(minutes=10)


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class SameFile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ws = Path(os.path.realpath(tmp.name))
        repo = self.ws / 'example'
        (repo / 'conventions').mkdir(parents=True)
        (repo / 'conventions/rules.md').write_text('# rules\n')
        (repo / 'scripts').mkdir()
        (repo / 'scripts/tool.py').write_text('x = 1\n')
        (repo / 'results').mkdir()
        (repo / 'results/other.md').write_text('other\n')
        git(repo, 'init', '-q')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'add', '-A')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qm', 'base')
        (repo / 'scripts/tool.py').write_text('x = 2\n')
        git(repo, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-qam', 'tool')
        self.tool_commit = git(repo, 'rev-parse', 'HEAD')
        self.notes = self.ws / 'side-notes'   # outside any repository, like a shared notes folder
        self.notes.mkdir()

    def other(self, thread='2026-12-18-other', status='submitted', **submit):
        """An open request in another thread: request, claim and (unless status == 'working') a submission."""
        r = tb.event('request', 0, thread=thread)
        c = tb.event('claim', 1, thread=thread)
        out = [r, c]
        if status != 'working':
            s = tb.event('submit', 2, reply=c, thread=thread)
            s.update(deliverables=[], references=[])
            s.update(submit)
            out.append(s)
        if status == 'accepted':
            a = tb.event('accept', 3, reply=out[-1], thread=thread)
            out.append(a)
        return out

    def found(self, events, ev):
        return sf.overlapping_requests([*events, ev], ev, ws=str(self.ws), now=LATER, touch_state=board.touch_state,
                                       norm=lambda p: board.norm_touch(p, str(self.ws)), overlaps=board.touch_overlaps)

    def new_request(self, summary, thread='2026-12-18-mine'):
        r = tb.event('request', 20, thread=thread)
        r.update(summary=summary, acceptance='done when pushed', references=[])
        return r

    def new_submit(self, deliverables, thread='2026-12-18-mine', references=()):
        s = tb.event('submit', 22, thread=thread)
        s.update(deliverables=list(deliverables), references=list(references))
        return s

    def files(self, found):
        return sorted({(req['thread_id'], b, where) for req, _, hits in found for _, b, where in hits})

    def test_a_second_request_on_a_file_with_a_submitted_candidate_sees_it(self):
        cand = self.notes / 'example__conventions__rules.md.txt'
        cand.write_text('# rules\nnew\n')
        others = self.other(deliverables=[str(cand)])
        got = self.found(others, self.new_request('example conventions/rules.md の節を言い直す'))
        self.assertEqual(self.files(got), [('2026-12-18-other', 'example/conventions/rules.md', '候補')])
        lines = sf.notice_lines([*others, self.new_request('example conventions/rules.md の節を言い直す')],
                                self.new_request('example conventions/rules.md の節を言い直す'), ws=str(self.ws),
                                now=LATER, touch_state=board.touch_state,
                                norm=lambda p: board.norm_touch(p, str(self.ws)), overlaps=board.touch_overlaps)
        self.assertIn('止めない', lines[0])
        self.assertIn('parallel-full-text-candidates', lines[0])
        self.assertIn(others[0]['event_id'], lines[1])
        self.assertIn('example/2026-12-18-other', lines[1])
        self.assertIn('example/conventions/rules.md', lines[1])

    def test_a_candidate_name_without_a_suffix_stands_for_its_target(self):
        cand = self.notes / 'example__scripts__tool.py'
        cand.write_text('x = 3\n')
        others = self.other(deliverables=[str(cand)])
        got = self.found(others, self.new_submit(['example/scripts/tool.py']))
        self.assertEqual(self.files(got), [('2026-12-18-other', 'example/scripts/tool.py', '候補')])

    def test_a_submit_sees_a_file_another_open_request_declared(self):
        others = self.other(status='working')
        t = tb.event('note', 3, thread='2026-12-18-other')
        t['touches'] = ['example/scripts/tool.py']
        got = self.found([*others, t], self.new_submit(['example/scripts/tool.py']))
        self.assertEqual(self.files(got), [('2026-12-18-other', 'example/scripts/tool.py', '宣言')])

    def test_a_commit_reference_stands_for_the_files_it_changed(self):
        others = self.other(references=[f'example@{self.tool_commit[:9]}'])
        got = self.found(others, self.new_submit(['example/scripts/tool.py']))
        self.assertEqual(self.files(got), [('2026-12-18-other', 'example/scripts/tool.py', 'commit')])
        got = self.found(self.other(deliverables=[f'example {self.tool_commit[:9]}']),
                         self.new_submit(['scripts/tool.py']))   # `repo sha` form; a deliverable below its project
        self.assertEqual(self.files(got), [('2026-12-18-other', 'example/scripts/tool.py', 'commit')])

    def test_closed_own_and_restricted_requests_are_not_listed(self):
        mine = self.new_submit(['example/scripts/tool.py'])
        self.assertEqual(self.found(self.other(status='accepted', deliverables=['example/scripts/tool.py']), mine), [])
        own = self.other(thread='2026-12-18-mine', deliverables=['example/scripts/tool.py'])
        self.assertEqual(self.found(own, mine), [])
        hidden = self.other(deliverables=['example/scripts/tool.py'])
        hidden[0]['source_policy'] = 'encrypted-metadata-only'
        self.assertEqual(self.found(hidden, mine), [])
        self.assertEqual(self.found(self.other(deliverables=['example/scripts/tool.py']),
                                    dict(mine, source_policy='encrypted-metadata-only')), [])

    def test_a_section_citation_is_not_a_changed_file(self):
        others = self.other(deliverables=['example/conventions/rules.md'])
        cited = self.new_request('務め = example/conventions/rules.md#desk に従って受け取る')
        self.assertEqual(self.found(others, cited), [])
        named = self.new_request('example/conventions/rules.md の 1 節を書き直す (example/conventions/rules.md#desk も読む)')
        self.assertEqual(len(self.found(others, named)), 1)

    def test_what_is_not_a_file_matches_nothing(self):
        mine = self.new_submit(['20261205T054431Z-codex-25d0c1', 'example'])   # an event id, a bare repository
        others = self.other(deliverables=['20261205T054431Z-codex-25d0c1', 'example'])
        t = tb.event('note', 3, thread='2026-12-18-other')
        t['touches'] = ['example']
        self.assertEqual(self.found([*others, t], mine), [])

    def test_a_request_that_names_no_file_or_only_its_spec_is_quiet(self):
        others = self.other(deliverables=['example/results/other.md'])
        self.assertEqual(self.found(others, self.new_request('掲示板の動きを直す')), [])
        spec = self.new_request('依頼書 = example/results/other.md を読んで進める')
        spec['references'] = ['example/results/other.md']
        self.assertEqual(self.found(others, spec), [])

    def test_the_notice_names_at_most_four_requests(self):
        events = []
        for i in range(6):
            events += self.other(thread=f'2026-12-18-other-{i}', deliverables=['example/scripts/tool.py'])
        mine = self.new_submit(['example/scripts/tool.py'])
        lines = sf.notice_lines([*events, mine], mine, ws=str(self.ws), now=LATER, touch_state=board.touch_state,
                                norm=lambda p: board.norm_touch(p, str(self.ws)), overlaps=board.touch_overlaps)
        self.assertEqual(len(lines), 1 + 4 + 1)
        self.assertEqual(lines[-1].strip(), 'ほか 2 件')


if __name__ == '__main__':
    unittest.main()
