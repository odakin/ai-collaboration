"""The reviewer that accepted a request adds, by note, a question for the owner it had left out of the acceptance
(CONTRACT.md#owner-reclassify). Through the real commands on a temporary board: the refusal's own command is run as it is
printed. First who may not, then the way that goes."""
import json
import os
import re
import shlex
import subprocess
import sys
import unittest

import board
import board_owner_classes as classes
from test_board_requester_handover import Desks


class Reclassify(Desks):
    ROLE = Desks.FIRST
    ASKING_WINDOW, REVIEWER, WORKER = 'abcd1234 (opus)', '11112222 (opus)', '55556666 (opus)'

    def setUp(self):
        super().setUp()
        self.env = {k: os.environ.pop(k, None) for k in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID', 'BOARD_ASKS_LEDGER')}
        os.environ['BOARD_ASKS_LEDGER'] = str(self.base / 'asks.jsonl')

    def tearDown(self):
        for k, v in self.env.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        super().tearDown()

    def taken(self, accept=True, owner=None):
        """A request of the asking window, worked by a role, and accepted by its reviewer desk."""
        rid = self.asked('--to', 'claude', '--to-session', 'role-eproj-w', '--reviewer', self.ROLE, '--no-launch', '--not-blind',
                         env={board.SEPARATE_REVIEWER_ENV: '1'})
        w = self.by('role-eproj-w', self.WORKER)
        cid = self.rid(self.cli('claim', *w, '--request', rid, '--summary', '引き受ける').stdout)
        sid = self.rid(self.cli('submit', *w, '--request', rid, '--reply-to', cid, '--summary', '出した', '--deliverable', 'results/x.md').stdout)
        if accept:
            self.acc = self.rid(self.cli('accept', *self.by(self.ROLE, self.REVIEWER), '--request', rid, '--reply-to', sid, '--summary', '受け取る',
                                         '--reference', 'results/x.md').stdout)
        return rid

    def add(self, rid, session=None, name=REVIEWER, owner='choice: 頁を 1 枚にするか', ok=False):
        return self.cli('note', *self.by(session or self.ROLE, name), '--request', rid, '--summary', '票に書き落とした問い',
                        '--owner-ruling', owner, ok=ok)

    def ask(self, rid, ground='choice'):
        """The asking window asks the owner; what the owner-asks ledger answered."""
        board.run(self.root, 'pull', '-q', '--ff-only', 'origin', 'main')
        p = subprocess.run([sys.executable, str(board.ENGINE / 'board_asks.py'), 'ask', '--root', str(self.root), '--session', self.ASKER,
                            '--about', '読書会の資料の頁の話', '--text', '資料は 1 枚にしますか', '--recommend', '1 枚にする', '--ground', ground,
                            '--key', f'request:{rid}', '--prior-term', '資料', '--prior', '無し (見た範囲 = 試験の台帳)',
                            '--while-waiting', '止まる = なし / 進める = 資料の下書き', '--json'],
                           capture_output=True, text=True)
        return json.loads(p.stdout)[0]

    def stays(self, rid, p, words):
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(words, p.stderr)
        self.assertEqual(self.ask(rid)['status'], 'refused')


class NotByOthers(Reclassify):
    def test_not_by_the_asking_or_the_working_window(self):
        rid = self.taken()
        self.stays(rid, self.add(rid, session=self.ASKER, name=self.ASKING_WINDOW), '受け取った検収係')       # its own address
        self.stays(rid, self.add(rid, name=self.ASKING_WINDOW), '依頼を出した窓か担当の窓')                    # the reviewer's role borrowed
        self.stays(rid, self.add(rid, session='role-eproj-w', name=self.WORKER), '受け取った検収係')
        self.stays(rid, self.add(rid, name=self.WORKER), '依頼を出した窓か担当の窓')
        os.environ['CLAUDE_CODE_SESSION_ID'] = self.ASKER                                                      # another window's name typed
        self.stays(rid, self.add(rid), '依頼を出した窓か担当の窓')

    def test_not_by_an_unknown_window(self):
        rid = self.taken()
        self.stays(rid, self.add(rid, name=None), 'どの窓が書いたか')
        self.stays(rid, self.add(rid, name='opus-desk (opus)'), 'どの窓が書いたか')

    def test_not_before_the_acceptance_nor_out_of_form(self):
        rid = self.taken(accept=False)
        p = self.add(rid)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('まだ受け取りが無い', p.stderr)
        rid = self.taken()
        self.stays(rid, self.add(rid, owner='urgent: 頁を 1 枚にするか'), 'ground')
        self.stays(rid, self.add(rid, owner='choice:  '), 'ground')

    def test_no_other_command_drops_it_in_silence(self):
        rid = self.taken()
        for cmd, more in (('revise', ['--request', rid, '--reply-to', self.acc]), ('note', ['--thread', '2026-01-01-other', '--project', 'eproj'])):
            p = self.cli(cmd, *self.by(self.ROLE, self.REVIEWER), *more, '--summary', '問い', '--owner-ruling', 'choice: 問い', ok=False)
            self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
            self.assertIn('--owner-ruling は受け取り', p.stderr)

    def test_a_note_in_words_does_not_count(self):
        rid = self.taken()
        self.cli('note', *self.by(self.ROLE, self.REVIEWER), '--request', rid, '--summary', 'この問いは本人の裁定が要る。 分類は choice')
        self.assertEqual(self.ask(rid)['status'], 'refused')

    def test_the_reader_checks_again(self):
        """Lines that came onto the board without the writer's check: by the asking window, or for another acceptance."""
        actor = lambda sid, task: {'agent': 'claude', 'session_id': sid, 'task': task}
        ev = lambda n, kind, who, details='': {'event_id': f'e{n}', 'kind': kind, 'request_id': 'e1', 'created_at': f'2026-01-01T00:0{n}:00Z',
                                               'actor': actor(*who), 'details': details}
        desk = (self.ROLE, self.REVIEWER)
        base = [ev(1, 'request', (self.ASKER, 'x')), ev(2, 'claim', ('role-eproj-w', self.WORKER)),
                ev(3, 'accept', desk, 'review-owner: outbound: 送るか'), ev(4, 'accept', desk, 'review-owner: fact: 版はどれか')]
        note = lambda who, accept: ev(5, 'note', who, f'{classes.RECLASSIFY_PREFIX}{accept}\nreview-owner: choice: 頁の数')
        read = lambda *more: classes.owner_lines([*base, *more], 'e1', board._native8)
        self.assertEqual(read(), ['fact: 版はどれか'])                                                          # the latest acceptance alone
        self.assertEqual(read(note(desk, 'e4')), ['fact: 版はどれか', 'choice: 頁の数'])
        self.assertEqual(read(note(desk, 'e3')), ['fact: 版はどれか'])                                          # bound to an earlier acceptance
        self.assertEqual(read(note((self.ROLE, self.ASKING_WINDOW), 'e4')), ['fact: 版はどれか'])
        self.assertEqual(read(note((self.ASKER, 'x'), 'e4')), ['fact: 版はどれか'])
        self.assertEqual(read(note((self.ROLE, 'workflow'), 'e4')), ['fact: 版はどれか'])
        self.assertIsNone(classes.owner_lines(base[:2], 'e1', board._native8))


class ByTheReviewer(Reclassify):
    def test_the_refusal_s_own_command_goes_through(self):
        rid = self.taken()
        got = self.ask(rid)
        self.assertEqual(got['status'], 'refused')
        line = next((x for x in got['message'].splitlines() if x.strip().startswith('python3 ')), '')
        self.assertIn(' note ', line, got['message'])
        line = line.replace('<窓の id の頭 8 字> (<model>)', self.REVIEWER).replace('<本人に回す問い>', '頁を 1 枚にするか')
        line = line.replace('<受け取りの票に書き落とした訳>', '票に書き落とした')
        self.assertIsNone(re.search(r'<[^>]*>', line), line)                                                   # nothing else to fill in
        p = subprocess.run([*shlex.split(line), '--source', self.src], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        d = [e['details'].splitlines()[:3] for e in self.events(rid) if classes.RECLASSIFY_PREFIX in (e.get('details') or '')]
        self.assertEqual(d, [[classes.RECLASSIFY_PREFIX + self.acc, 'review-owner: choice: 頁を 1 枚にするか', 'review-window: 11112222']])
        self.assertEqual(self.ask(rid, 'outbound')['status'], 'refused')                                       # that ground only
        self.assertEqual(self.ask(rid)['status'], 'made')

    def test_the_status_stays(self):
        rid = self.taken()
        self.add(rid, ok=True)
        self.assertEqual(board.reduce_workflow(self.events(rid), board.view.now_utc())['status'], 'accepted')

    def test_another_window_under_the_same_role(self):
        rid = self.taken()
        self.add(rid, name='77778888 (opus)', ok=True)                                                         # the desk was raised again
        self.assertEqual(self.ask(rid)['status'], 'made')


if __name__ == '__main__':
    unittest.main()
