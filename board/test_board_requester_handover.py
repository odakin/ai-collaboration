"""The requesting window moves the reviewer role of its own request to another reviewer desk it raised, before that review
has begun (CONTRACT.md#requester-handover). First the forms that must stay refused, then the two that go."""
import copy
import os
import unittest

import board
import board_reviewer_move as move
import board_workflow
import test_board
from board_workflow import REQUESTER_HANDOVER_PREFIX, reduce_workflow


class Desks(test_board.EffortFlag):
    """A requesting window with two reviewer desks: the posts the tests below are made of."""
    test_order = test_three_surfaces = test_refusals_and_live_note = test_preview_writes_nothing_to_the_outbox = None   # EffortFlag's tests run once, in EffortFlag
    ASKER = 'abcd1234-0000-4000-8000-000000000001'
    FIRST, SECOND = 'role-eproj-reviewer-abcd1234', 'role-eproj-reviewer-abcd1234-2'
    THIRD = 'role-eproj-reviewer-abcd1234-3'
    DESK1, DESK2 = '11112222 (opus)', '33334444 (opus)'
    WHY = '1 つ目の検収所が長い計算に入っているので、 2 つ目に回す'

    def setUp(self):
        super().setUp()
        self.saved = {k: os.environ.pop(k, None) for k in (board.REQUEST_DESK_ENV, board.SEPARATE_REVIEWER_ENV)}
        b = self.post_args()
        b[b.index('--session') + 1] = self.ASKER
        self.src, self.ask_args = b[b.index('--source') + 1], b
        self.n = 0

    def tearDown(self):
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
        super().tearDown()

    def asked(self, *more, env=None, asker=None, name='abcd1234 (opus)'):
        self.n += 1
        args = list(self.ask_args)
        args[args.index('--session') + 1] = asker or self.ASKER
        os.environ.update(env or {})
        try:
            return self.rid(self.cli('request', *args, '--session-name', name, '--thread', f'2026-01-01-rh-{self.n}', *more).stdout)
        finally:
            for k in env or {}:
                os.environ.pop(k, None)

    def by(self, session, name=None, agent='claude'):
        return ['--root', str(self.root), '--agent', agent, '--session', session, '--source', self.src, '--policy', 'ordinary',
                *(['--session-name', name] if name else [])]

    def desk(self, role, name, asker=None, asker_name='abcd1234 (opus)', review=True, claim=True):
        """A standing request the asking window raised for `role`, claimed by the window `name`."""
        rid = self.asked('--to', 'claude', '--to-session', role, '--standing', *(['--review-desk'] if review else []), '--reviewer',
                         'role-eproj-owner-review', '--no-launch', '--not-blind', env={board.REQUEST_DESK_ENV: '0'}, asker=asker, name=asker_name)
        if claim:
            self.cli('claim', *self.by(role, name), '--request', rid, '--summary', '検収所を引き受ける')
        return rid

    def work(self, submit=False, separate=True):
        rid = self.asked('--to', 'codex', '--to-session', 'codex-w-9', '--reviewer', self.FIRST,
                         env={board.SEPARATE_REVIEWER_ENV: '1'} if separate else None)
        if submit:
            w = self.by('codex-w-9', agent='codex')
            cid = self.rid(self.cli('claim', *w, '--request', rid, '--summary', '引き受ける').stdout)
            self.sub = self.rid(self.cli('submit', *w, '--request', rid, '--reply-to', cid, '--summary', '出した', '--deliverable', 'results/x.md').stdout)
        return rid

    def move(self, rid, to=None, session=None, name='abcd1234 (opus)', why=None, ok=False):
        return self.cli('handover', *self.by(session or self.ASKER, name), '--request', rid, '--role', 'reviewer', '--to', 'claude',
                        '--to-session', to or self.SECOND, '--summary', self.WHY if why is None else why, ok=ok)

    def events(self, rid=None):
        with board.snapshot(self.root, fresh=True) as snap:
            return [e for e in board.read(snap) if rid is None or e.get('request_id') == rid]

    def reviewer(self, rid):
        return reduce_workflow(self.events(rid), board.view.now_utc())['reviewer']['session_id']

    def stays(self, rid, p, words, reviewer=None):
        """The move was refused for the reason expected, and nothing changed on the board."""
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(words, p.stderr)
        self.assertEqual(self.reviewer(rid), reviewer or self.FIRST)
        self.assertFalse([e for e in self.events(rid) if REQUESTER_HANDOVER_PREFIX in (e.get('details') or '')])


class StaysRefused(Desks):
    """Where the move would go, and who asks."""

    def test_not_to_the_requester(self):
        self.desk(self.SECOND, 'abcd1234 (opus)')   # the asking window itself holds the desk's role
        rid = self.work()
        self.stays(rid, self.move(rid, to=self.ASKER), '自分には移せない')
        self.stays(rid, self.move(rid), '別だと確かめられない')

    def test_not_to_the_worker(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.asked('--to', 'claude', '--to-session', self.SECOND, '--reviewer', self.FIRST, '--no-launch', '--not-blind',
                         env={board.SEPARATE_REVIEWER_ENV: '1'})
        self.stays(rid, self.move(rid), '担当の役には移せない')

    def test_not_to_a_desk_the_workers_window_holds(self):
        self.desk(self.SECOND, self.DESK2)
        work = lambda role: self.asked('--to', 'claude', '--to-session', role, '--reviewer', self.FIRST, '--no-launch', '--not-blind',
                                       env={board.SEPARATE_REVIEWER_ENV: '1'})
        words = 'この依頼の担当の窓と別だと確かめられない'
        done = work('role-eproj-calc')   # the window that holds the second desk did the work under another role
        w = self.by('role-eproj-calc', self.DESK2)
        cid = self.rid(self.cli('claim', *w, '--request', done, '--summary', '引き受ける').stdout)
        self.cli('submit', *w, '--request', done, '--reply-to', cid, '--summary', '出した', '--deliverable', 'results/x.md')
        self.stays(done, self.move(done), words)
        self.desk('role-eproj-build-desk', self.DESK2, review=False)   # it holds the scribe's role, and has not claimed this one yet
        waiting = work('role-eproj-build-desk')
        self.stays(waiting, self.move(waiting), words)
        unnamed = work('role-eproj-calc-3')   # a role post that does not say which window wrote it: nothing to compare with
        self.cli('claim', *self.by('role-eproj-calc-3', '計算係 (opus)'), '--request', unnamed, '--summary', '引き受ける')
        self.stays(unnamed, self.move(unnamed), words)
        other = work('role-eproj-calc-2')   # another window's work goes to the same desk
        self.cli('claim', *self.by('role-eproj-calc-2', '99990000 (opus)'), '--request', other, '--summary', '引き受ける')
        self.move(other, ok=True)
        self.assertEqual(self.reviewer(other), self.SECOND)

    def test_not_to_a_role_that_is_no_reviewer_desk_of_this_window(self):
        rid = self.work()
        self.stays(rid, self.move(rid), '検収所の役でない')                                   # nobody stands there
        self.desk('role-eproj-build-desk', self.DESK2, review=False)                          # a standing desk, not a reviewer's
        self.stays(rid, self.move(rid, to='role-eproj-build-desk'), '検収所の役でない')
        self.desk('role-other-reviewer', self.DESK2, asker='ffff0000-0000-4000-8000-000000000002', asker_name='ffff0000 (opus)')
        self.stays(rid, self.move(rid, to='role-other-reviewer'), '検収所の役でない')          # another window's reviewer desk
        self.desk(self.SECOND, self.DESK2, claim=False)
        self.stays(rid, self.move(rid), 'まだ常駐の依頼を引き受けていない')                    # no window there yet


class StaysRefusedOnceBegun(Desks):
    """The review has begun: only its reviewer hands it over."""

    def test_not_once_the_reviewer_wrote(self):
        self.desk(self.SECOND, self.DESK2)
        note = self.work(submit=True)                                                          # what it saw, under the role id
        self.cli('note', *self.by(self.FIRST, self.DESK1), '--request', note, '--summary', '式 3 の符号を見た')
        self.stays(note, self.move(note), '検収が始まっている')
        window = self.work(submit=True)                                                        # the same under the window's own id
        self.cli('note', *self.by('11112222-0000-4000-8000-000000000003'), '--request', window, '--summary', '式 3 の符号を見た')
        self.stays(window, self.move(window), '検収が始まっている')
        own = self.work(submit=True)                                                           # the asking window, writing as the reviewer
        self.cli('note', *self.by(self.FIRST, 'abcd1234 (opus)'), '--request', own, '--summary', '式 3 の符号を見た')
        self.stays(own, self.move(own), '検収が始まっている')
        mark = self.work(submit=True)                                                          # an unmarked pickup counts as begun
        self.cli('pickup', *self.by('11112222-0000-4000-8000-000000000003', self.DESK1), '--request', mark, '--summary', '検収する')
        self.stays(mark, self.move(mark), '検収が始まっている')

    def test_not_after_a_return(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work(submit=True)
        self.cli('revise', *self.by(self.FIRST, self.DESK1), '--request', rid, '--reply-to', self.sub, '--summary', '式 3 を直す')
        self.stays(rid, self.move(rid), '検収が始まっている (revise')
        w = self.by('codex-w-9', agent='codex')                                                # nor after the corrected submission
        cid = next(e['event_id'] for e in self.events(rid) if e['kind'] == 'claim')
        self.cli('submit', *w, '--request', rid, '--reply-to', cid, '--summary', '直した', '--deliverable', 'results/x.md')
        self.stays(rid, self.move(rid), '検収が始まっている (revise')
        own = self.work(submit=True)   # a return the asking window itself wrote under the reviewer's role is a return too
        self.cli('revise', *self.by(self.FIRST, 'abcd1234 (opus)'), '--request', own, '--reply-to', self.sub, '--summary', '式 3 を直す')
        self.stays(own, self.move(own), '検収が始まっている (revise')

    def test_not_after_the_reviewer_or_the_owner_moved_it(self):
        self.desk(self.SECOND, self.DESK2)
        self.desk(self.THIRD, '77778888 (opus)')
        seen = self.work(submit=True)   # the first desk passes the review on, with what it saw in the handover's own words
        self.cli('handover', *self.by(self.FIRST, self.DESK1), '--request', seen, '--role', 'reviewer', '--to', 'claude',
                 '--to-session', self.SECOND, '--summary', '式 3 の符号が合わない。 続きは 2 つ目で')
        owner = self.work(submit=True)
        self.cli('handover', *self.by('chat:owner-1', agent='human'), '--request', owner, '--role', 'reviewer', '--to', 'claude',
                 '--to-session', self.SECOND, '--summary', '本人の指示で 2 つ目に移す')
        for rid in (seen, owner):
            self.stays(rid, self.move(rid, to=self.THIRD), '検収が始まっている (handover', reviewer=self.SECOND)
            forged = copy.deepcopy(self.events(rid)[-1])   # an engine that skipped the check: readers drop it all the same
            forged.update(event_id='20990101T000000Z-claude-ffffff', created_at='2099-01-01T00:00:00Z', target={'agent': 'claude', 'session_id': self.THIRD},
                          actor=dict(forged['actor'], agent='claude', session_id=self.SECOND), details=REQUESTER_HANDOVER_PREFIX + 'abcd1234')
            state = reduce_workflow(self.events(rid) + [forged], board.view.now_utc())
            self.assertEqual(state['reviewer']['session_id'], self.SECOND)
            self.assertIn('the review had begun', state['errors'][-1])

    def test_a_received_mark_then_a_real_start(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work(submit=True)
        desk1 = self.by('11112222-0000-4000-8000-000000000003', self.DESK1)
        self.cli('pickup', *desk1, '--request', rid, '--summary', '検収係が受け持つ (確認待ち)', '--received')
        self.cli('pickup', *desk1, '--request', rid, '--summary', '検収する')
        self.stays(rid, self.move(rid), '検収が始まっている')


class StaysRefusedElsewhere(Desks):
    """Another reviewer, another window, no reason; and what the requester still cannot do after a move."""

    def test_not_from_a_window_as_the_reviewer(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.asked('--to', 'codex', '--to-session', 'codex-w-9', '--reviewer', '55556666-0000-4000-8000-000000000004',
                         env={board.SEPARATE_REVIEWER_ENV: '1'})
        p = self.move(rid)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('その窓が渡す', p.stderr)
        self.assertEqual(self.reviewer(rid), '55556666-0000-4000-8000-000000000004')

    def test_not_by_another_window(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()
        for session, name in (('ffff0000-0000-4000-8000-000000000002', 'ffff0000 (opus)'), (self.ASKER, 'ffff0000 (opus)')):
            self.stays(rid, self.move(rid, session=session, name=name), 'only current reviewer or owner can hand over')

    def test_not_without_a_reason_or_the_separate_mark(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()
        self.stays(rid, self.move(rid, why='回す'), '--summary に理由')
        plain = self.work(separate=False)   # a request its window could receive itself after the move
        self.stays(plain, self.move(plain), 'review-separate')

    def test_the_requester_still_does_not_receive(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work(submit=True)
        self.move(rid, ok=True)
        for session in (self.ASKER, self.SECOND):
            p = self.cli('accept', *self.by(session, 'abcd1234 (opus)'), '--request', rid, '--reply-to', self.sub, '--summary', '受け取る',
                         '--reference', 'results/x.md', ok=False)
            self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(reduce_workflow(self.events(rid), board.view.now_utc())['status'], 'submitted')

    def test_the_marks_come_only_with_their_commands(self):
        rid = self.work()
        p = self.cli('note', *self.by(self.ASKER, 'abcd1234 (opus)'), '--request', rid, '--summary', 'x', '--received', ok=False)
        self.assertIn('--received は pickup だけ', p.stderr)
        p = self.cli('request', *self.ask_args, '--thread', '2026-01-01-rh-mark', '--to', 'claude', '--to-session', self.SECOND, '--review-desk',
                     '--no-launch', '--not-blind', ok=False)
        self.assertIn('--review-desk は --standing', p.stderr)


class Moves(Desks):
    """What goes, how readers take it, and the board as it is when the post goes up."""

    def test_moves_before_the_submission_and_back(self):
        self.desk(self.FIRST, self.DESK1)
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()
        p = self.move(rid, ok=True)
        self.assertIn('requester-handover', p.stderr)
        self.assertEqual(self.reviewer(rid), self.SECOND)
        h = [e for e in self.events(rid) if REQUESTER_HANDOVER_PREFIX + 'abcd1234' in (e.get('details') or '').splitlines()]
        self.assertEqual(len(h), 1)
        self.assertEqual((h[0]['actor']['session_id'], h[0]['actor']['task'].split(' ')[0]), (self.FIRST, 'abcd1234'))
        self.assertIn(self.WHY, h[0]['summary'])
        self.move(rid, to=self.FIRST, ok=True)    # neither desk has begun: back, and away again
        self.move(rid, ok=True)
        self.assertEqual(self.reviewer(rid), self.SECOND)
        # the new reviewer reads: from here it stays where it is
        self.cli('note', *self.by(self.SECOND, self.DESK2), '--request', rid, '--summary', '作業書を読み始めた')
        p = self.move(rid, to=self.FIRST)
        self.assertIn('検収が始まっている', p.stderr)
        self.assertEqual(self.reviewer(rid), self.SECOND)

    def test_moves_a_submission_that_only_arrived(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work(submit=True)
        self.cli('pickup', *self.by('11112222-0000-4000-8000-000000000003', self.DESK1), '--request', rid, '--summary',
                 '検収係が受け持つ (確認待ち)', '--received')
        self.move(rid, ok=True)
        self.assertEqual(self.reviewer(rid), self.SECOND)
        # the new desk takes and receives it as usual (the first desk's mark does not hold it any more)
        self.cli('pickup', *self.by('33334444-0000-4000-8000-000000000005', self.DESK2), '--request', rid, '--summary', '検収する')
        self.cli('accept', *self.by(self.SECOND, self.DESK2), '--request', rid, '--reply-to', self.sub, '--summary', '受け取る',
                 '--reference', 'results/x.md')
        self.assertEqual(reduce_workflow(self.events(rid), board.view.now_utc())['status'], 'accepted')

    def test_moves_after_the_mark_was_given_back(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work(submit=True)
        desk1 = self.by('11112222-0000-4000-8000-000000000003', self.DESK1)
        self.cli('pickup', *desk1, '--request', rid, '--summary', '検収係が受け持つ (確認待ち)', '--received')
        self.cli('pickup', *desk1, '--request', rid, '--release', '--summary', '2 つ目に渡す')
        self.move(rid, ok=True)
        self.assertEqual(self.reviewer(rid), self.SECOND)

    def test_the_words_are_the_engines(self):
        for name in ('STANDING_LINE', 'REVIEW_DESK_LINE', 'SEPARATE_REVIEWER_LINE'):
            self.assertEqual(getattr(move, name), getattr(board, name), name)
        for name in ('RECEIVED_LINE', 'PICKUP', 'PICKUP_RELEASE'):
            self.assertEqual(getattr(board_workflow, name), getattr(board, name), name)

    def test_marks_under_the_role_id(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()   # taken before there is anything to read, then the submission's arrival: writer and readers agree
        role = self.by(self.FIRST, self.DESK1)
        self.cli('pickup', *role, '--request', rid, '--summary', '担当の窓を起こす')
        w = self.by('codex-w-9', agent='codex')
        cid = self.rid(self.cli('claim', *w, '--request', rid, '--summary', '引き受ける').stdout)
        self.cli('submit', *w, '--request', rid, '--reply-to', cid, '--summary', '出した', '--deliverable', 'results/x.md')
        self.cli('pickup', *role, '--request', rid, '--summary', '検収係が受け持つ (確認待ち)', '--received')
        self.move(rid, ok=True)
        self.assertEqual(self.reviewer(rid), self.SECOND)

    def test_readers_see_a_return_the_requester_made_as_its_own_reviewer(self):
        rid = self.asked('--to', 'codex', '--to-session', 'codex-w-9')   # no separate desk: the asking window reviews, returns, and
        w, me = self.by('codex-w-9', agent='codex'), self.by(self.ASKER, 'abcd1234 (opus)')
        cid = self.rid(self.cli('claim', *w, '--request', rid, '--summary', '引き受ける').stdout)
        sub = self.rid(self.cli('submit', *w, '--request', rid, '--reply-to', cid, '--summary', '出した', '--deliverable', 'results/x.md').stdout)
        self.cli('revise', *me, '--request', rid, '--reply-to', sub, '--summary', '式 3 を直す')
        self.cli('handover', *me, '--request', rid, '--role', 'reviewer', '--to', 'claude', '--to-session', self.FIRST, '--summary', '検収所に渡す')
        evs = self.events(rid)                                            # then hands it to a desk; a marked move after that is dropped
        marked = copy.deepcopy(evs[-1])
        marked.update(event_id='20990101T000000Z-claude-ffffff', created_at='2099-01-01T00:00:00Z', target={'agent': 'claude', 'session_id': self.SECOND},
                      actor=dict(marked['actor'], session_id=self.FIRST), details=REQUESTER_HANDOVER_PREFIX + 'abcd1234')
        state = reduce_workflow(evs + [marked], board.view.now_utc())
        self.assertEqual(state['reviewer']['session_id'], self.FIRST)
        self.assertIn('the review had begun', state['errors'][-1])

    def test_readers(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()
        self.move(rid, ok=True)
        evs = self.events(rid)
        old = copy.deepcopy(evs)
        for e in old:   # a reader from before the mark sees the reviewer's own handover
            if REQUESTER_HANDOVER_PREFIX in (e.get('details') or ''):
                e['details'] = ''
        for seen in (evs, old):
            st = reduce_workflow(seen, board.view.now_utc())
            self.assertEqual((st['errors'], st['reviewer']['session_id']), ([], self.SECOND))
        # a marked handover after the review began is dropped by every reader that knows the mark
        h = next(e for e in evs if REQUESTER_HANDOVER_PREFIX in (e.get('details') or ''))
        note = dict(copy.deepcopy(h), kind='note', event_id='20260101T000000Z-claude-000001', summary='読んだ', details='', created_at=h['created_at'])
        note.pop('target'), note.pop('handover_role')
        st = reduce_workflow([*evs[:evs.index(h)], note, h], board.view.now_utc())
        self.assertEqual(st['reviewer']['session_id'], self.FIRST)
        self.assertIn('the review had begun', ' '.join(st['errors']))
        me = dict(copy.deepcopy(h), target={'agent': 'claude', 'session_id': self.ASKER})
        self.assertIn('one reviewer role to another', ' '.join(reduce_workflow([*evs[:evs.index(h)], me], board.view.now_utc())['errors']))

    def test_a_review_that_begins_in_between(self):
        self.desk(self.SECOND, self.DESK2)
        rid = self.work()
        self.move(rid, ok=True)
        evs = self.events()
        h = next(e for e in evs if REQUESTER_HANDOVER_PREFIX in (e.get('details') or ''))
        before = [e for e in evs if e is not h]
        ask = lambda seen, ev=h: move.recheck(seen, ev, board.holder_native, reduce_workflow, board.view.now_utc())
        self.assertEqual(ask(before), '')
        note = dict(copy.deepcopy(h), kind='note', event_id='20260101T000000Z-claude-000001', summary='読んだ', details='')
        note['actor']['task'] = self.DESK1
        self.assertIn('検収が始まっている', ask([*before, note]))
        forged = copy.deepcopy(h)
        forged['actor']['task'] = 'ffff0000 (opus)'
        self.assertIn('書いた窓が違う', ask(before, forged))


if __name__ == '__main__':
    unittest.main()
