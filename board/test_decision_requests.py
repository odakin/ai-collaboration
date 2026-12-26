"""Exercise decision requests through the CLI against a local bare Git remote."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import board
from test_board import chain, event
# These tests act for windows of their own under made-up ids; the id of the window that runs them would make the board refuse
# a reviewer handover as typed by another window (CONTRACT.md#reviewer-window-hands-over).
for _k in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID'):
    os.environ.pop(_k, None)


class DecisionRequests(unittest.TestCase):
    transport = 'fetch'
    with_profile = True
    operator_id = '00000000-0000-4000-8000-000000000011'
    judge_id = '00000000-0000-4000-8000-000000000012'
    worker_id = '00000000-0000-4000-8000-000000000013'


    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.root = self.base / 'board'
        self.peer = self.base / 'peer'
        self.remote = self.base / 'remote.git'
        self.project = self.base / 'example'
        env = {name: value for name, value in os.environ.items() if not name.startswith('AGENT_BOARD_')}
        env.update(AGENT_BOARD_CACHE_DIR=str(self.base / 'cache'), AGENT_BOARD_WORKSPACE=str(self.base),
                   AGENT_BOARD_TRANSPORT=self.transport,
                   AGENT_BOARD_REQUEST_DESK='0', GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                   GIT_ALLOW_PROTOCOL='file', PYTHONDONTWRITEBYTECODE='1',
                   GIT_AUTHOR_NAME='Fixture', GIT_COMMITTER_NAME='Fixture',
                   GIT_AUTHOR_EMAIL='fixture@example.invalid', GIT_COMMITTER_EMAIL='fixture@example.invalid')
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        self.git('init', '--bare', '-q', '-b', 'main', self.remote)
        self.git('init', '-q', '-b', 'main', self.root)
        self.git('init', '-q', self.project)
        self.config = {'board_format': 1, 'audience': 'owner', 'encryption': 'none',
                       'decision_requests': True}
        if self.with_profile:
            self.config['receipt_profiles']={'example':{'normal':{
                'operations':{'agent':'claude','session_id':self.operator_id},
                'judgment':{'agent':'other','session_id':self.judge_id}}}}

        (self.root / 'board.json').write_text(json.dumps(self.config))
        self.git('-C', self.root, 'add', 'board.json')
        self.git('-C', self.root, 'commit', '-qm', 'fixture')
        self.git('-C', self.root, 'remote', 'add', 'origin', self.remote)
        self.git('-C', self.root, 'push', '-qu', 'origin', 'main')
        self.parent, self.claim, self.submission = chain()
        if self.with_profile:
            self.parent['actor']['session_id'] = self.judge_id
            self.parent['receipt_profile'] = 'normal'
            self.parent['initial_reviewer'] = {'agent':'claude','session_id':self.operator_id}
            self.parent['assignee']['session_id'] = self.worker_id
            self.claim['actor']['session_id'] = self.worker_id
            self.submission['actor']['session_id'] = self.worker_id

        for item in (self.parent, self.claim, self.submission):
            board.post(self.root, item)
        self.git('clone', '-q', self.remote, self.peer)

    @staticmethod
    def git(*args):
        return subprocess.check_output(['git', *args], stderr=subprocess.PIPE)

    def args(self, root=None, key='cause', submission=None, actor=None,
             target=None, extra=()):
        actor, target = actor or self.operator_id, target or self.judge_id
        return ['request', '--root', str(root or self.root), '--project', 'example',
                '--source', str(self.project), '--policy', 'ordinary', '--agent', 'claude',
                '--session', actor, '--to', 'other', '--to-session', target,
                '--decision-for', self.parent['event_id'], submission or self.submission['event_id'], key,
                '--summary', 'Identify the cause', '--acceptance', 'Return one decision with evidence',
                '--stage-reason', '5: fixture', '--no-launch', *extra]

    def cli(self, args, *, success=True):
        result = subprocess.run([sys.executable, '-B', str(board.ENGINE / 'board.py'), *args],
                                capture_output=True, text=True, timeout=35)
        self.assertEqual(success, result.returncode == 0, result.stdout + result.stderr)
        return result

    @staticmethod
    def receipt(result, word='posted'):
        return next(line.split()[1] for line in result.stdout.splitlines() if line.startswith(word + ' '))

    def remote_events(self):
        head = self.git('--git-dir', self.remote, 'rev-parse', 'main').decode().strip()
        paths = self.git('--git-dir', self.remote, 'ls-tree', '-r', '--name-only', head, 'events')
        return [json.loads(self.git('--git-dir', self.remote, 'show', head + ':' + path))
                for path in paths.decode().splitlines()]

    def publish_config(self, root, cfg):
        self.git('-C', root, 'pull', '--ff-only', '-q', 'origin', 'main')
        (root / 'board.json').write_text(json.dumps(cfg))
        self.git('-C', root, 'commit', '-qam', 'change fixture configuration')
        self.git('-C', root, 'push', '-q')

    def test_parallel_publish_and_crash_recovery(self):
        # Both observers leave evidence first. Only the ordinary review desk issues
        # the question. The two desk processes publish from separate clones/caches.
        notes = []
        for n, agent in enumerate(('claude', 'codex'), start=4):
            note = event('note', n, agent=agent, reply=self.submission)
            board.post(self.root, note)
            notes.append(note['event_id'])
        harness = """
import os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import board
original = board.post
gate = Path(os.environ['TEST_BARRIER'])
def wait_for_peer(attempt):
    if attempt: return
    (gate / os.environ['TEST_PEER']).touch()
    deadline = time.monotonic() + 15
    while len(list(gate.iterdir())) < 2:
        if time.monotonic() > deadline: raise RuntimeError('peer did not reach the first push')
        time.sleep(.02)
def competing_post(*args, **kw):
    return original(*args, before_push=wait_for_peer, **kw)
board.post = competing_post
board.counterpart_note = lambda *args, **kw: 'fixture reach instruction'
try: board.main()
except board.decisions.JoinedDecision as e: print(f'joined {e.request_id}')
"""
        gate = self.base / 'barrier'
        gate.mkdir()
        with ExitStack() as stack:
            processes = []
            for root, note in zip((self.root, self.peer), notes):
                env = dict(os.environ, AGENT_BOARD_CACHE_DIR=str(self.base / (root.name + '-cache')),
                           TEST_PEER=root.name, TEST_BARRIER=str(gate))
                args = self.args(root, extra=('--reference', note))
                proc = subprocess.Popen([sys.executable, '-B', '-c', harness, str(board.ENGINE), *args],
                                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                stack.callback(proc.wait)
                stack.callback(proc.kill)
                processes.append(proc)
            outputs = []
            for proc in processes:
                stdout, stderr = proc.communicate(timeout=35)
                self.assertEqual(0, proc.returncode, stdout + stderr)
                outputs.append(stdout)
        lines = '\n'.join(outputs).splitlines()
        sent = [s.split()[1] for s in lines if s.startswith('posted ')]
        joined = [s.split()[1] for s in lines if s.startswith('joined ')]
        self.assertEqual(1, len(sent))
        self.assertEqual(sent, joined)
        self.assertEqual(1, lines.count('fixture reach instruction'))
        events = self.remote_events()
        self.assertEqual(sent, [e['event_id'] for e in events if 'decision' in e])
        self.assertTrue(set(notes).issubset({e['event_id'] for e in events}))
        for root, output in zip((self.root, self.peer), outputs):
            saved = next(s.partition('=')[2] for s in output.splitlines() if s.startswith('event_id='))
            head = self.git('--git-dir', self.remote, 'rev-parse', 'main')
            args = ['retry','--root',str(root),'--source',str(self.project),'--policy','ordinary',
                    '--agent','claude','--session',self.operator_id,'--event-id',saved]
            result = self.cli(args)
            verb = 'posted' if saved == sent[0] else 'joined'
            self.assertEqual(sent[0], self.receipt(result, verb))
            self.assertEqual(head, self.git('--git-dir', self.remote, 'rev-parse', 'main'))

    def test_new_version_and_closed_replay(self):
        first = self.receipt(self.cli(self.args()))
        revision = event('revise', 5, reply=self.submission)
        revision['actor']['session_id'] = self.operator_id
        board.post(self.root, revision)
        stale = self.cli(self.args(key='different'), success=False)
        self.assertIn('not awaiting review', stale.stderr)
        new = event('submit', 6, reply=self.claim)
        new['actor']['session_id'] = self.worker_id
        board.post(self.root, new, ack_receipt={'base': self.submission['event_id'], 'ids': []})
        second = self.receipt(self.cli(self.args(submission=new['event_id'])))
        self.assertNotEqual(first, second)
        with self.assertRaisesRegex(ValueError, 'waiting for decision'):
            board.post(self.root, self.review_event('accept',7,new))
        board.post(self.root, self.review_event('revise',7,new))
        final = event('submit', 8, reply=self.claim)
        final['actor']['session_id'] = self.worker_id
        board.post(self.root, final, ack_receipt={'base': new['event_id'], 'ids': []})
        board.post(self.root, self.review_event('accept',9,final))
        self.assertEqual(first, self.receipt(self.cli(self.args()), 'joined'))
        self.assertIn('not awaiting review',
                      self.cli(self.args(submission=new['event_id'], key='different'), success=False).stderr)

    def review_event(self, kind, seq, reply):
        result = event(kind, seq, reply=reply)
        result['actor']['session_id'] = self.operator_id
        return result

    def test_conflict_wrong_sender_and_new_question(self):
        first = self.receipt(self.cli(self.args()))
        for extra in [dict(target='different-desk'), dict(extra=('--reference','unrecorded-evidence'))]:
            result = self.cli(self.args(**extra), success=False)
            self.assertIn('different terms or destination', result.stderr)
        self.assertIn('current reviewer', self.cli(self.args(actor='unrelated'), success=False).stderr)
        second = self.receipt(self.cli(self.args(key='separate-question')))
        self.assertNotEqual(first, second)

    def test_pinned_initial_reviewer_and_old_request(self):
        args = self.args(extra=('--reviewer',self.operator_id))
        child = self.receipt(self.cli(args))
        events = self.remote_events()
        request = next(e for e in events if e['event_id'] == child)
        self.assertEqual({'agent':'claude','session_id':self.operator_id}, request['initial_reviewer'])
        self.assertFalse(any(e['kind']=='handover' and e['request_id']==child for e in events))
        self.assertEqual(request['initial_reviewer'],
                         board.reduce_workflow([request], board.view.now_utc())['reviewer'])
        legacy, _, _ = chain()
        self.assertEqual(legacy['actor']['session_id'],
                         board.reduce_workflow([legacy], board.view.now_utc())['reviewer']['session_id'])
        self.assertIn('no verified native', self.cli(self.args(extra=('--reviewer','unregistered-reviewer')),
                                                    success=False).stderr)
        def move(kind, agent, session, *options, success=True):
            args = [kind, '--root',str(self.root),'--agent',agent,'--session',session,'--source',
                    str(self.project),'--policy','ordinary','--project','example','--request',child,*options]
            return self.cli(args, success=success)
        claim = self.receipt(move('claim','other',self.judge_id,'--summary','Inspect the evidence'))
        submit = self.receipt(move('submit','other',self.judge_id,'--reply-to',claim,
                                   '--summary','Decision reached','--deliverable','answer'))
        options = ['--reply-to',submit,'--summary','Received the decision','--reference','answer']
        wrong = move('accept','claude','claude-session-001',*options,success=False)
        self.assertIn('only designated reviewer', wrong.stderr)
        self.receipt(move('accept','claude',self.operator_id,*options))
        self.assertEqual(child, self.receipt(self.cli(args), 'joined'))
        self.assertEqual(1, sum(e['kind']=='accept' and e['request_id']==child for e in self.remote_events()))

    def test_reader_first_and_disabled_board(self):
        before = self.remote_events()
        self.publish_config(self.root, dict(self.config, decision_requests=False))
        self.assertIn('not enabled', self.cli(self.args(), success=False).stderr)
        self.assertEqual(before, self.remote_events())

    def test_unregistered_initial_reviewer_cannot_publish_from_outbox(self):
        preview = self.cli(self.args(extra=('--preview',))).stdout
        draft, _ = json.JSONDecoder().raw_decode(preview[preview.index('{'):])
        before = self.remote_events()
        draft['initial_reviewer'] = {'agent':'claude','session_id':'role-unregistered-review'}
        with self.assertRaisesRegex(ValueError, 'no verified native'):
            board.post(self.root,draft)
        self.assertEqual(before,self.remote_events())
        self.assertTrue(self.receipt(self.cli(self.args())))

    def test_other_product_cannot_issue_as_unbound_shared_role(self):
        # A pre-cutover parent has a generic role; its old receipt remains
        # readable. Possession of the role string is insufficient for a new referral.
        old = dict(self.config)
        old.pop('receipt_profiles')
        self.publish_config(self.root,old)
        r = event('request',21,thread='legacy-shared-role')
        r['request_id']=r['event_id']
        r['actor']['session_id']=self.operator_id
        r['assignee']['session_id']=self.worker_id
        transfer=event('handover',22,agent='claude',reply=r,thread=r['thread_id'])
        transfer.update(handover_role='reviewer',target={'agent':'claude','session_id':'role-old-review'})
        transfer['actor']['session_id']=self.operator_id
        claim=event('claim',23,thread=r['thread_id'])
        sub=event('submit',24,reply=claim,thread=r['thread_id'])
        for record in (r,transfer,claim,sub):
            record['request_id']=r['event_id']
            if record['kind'] in ('claim','submit'):
                record['actor']['session_id']=self.worker_id
            board.post(self.root,record)
        self.publish_config(self.root,self.config)
        before=self.remote_events()
        args=self.args(actor='role-old-review',submission=sub['event_id'])
        args[args.index('--agent')+1]='codex'
        args[args.index('--decision-for')+1]=r['event_id']
        self.assertIn('no verified native',self.cli(args,success=False).stderr)
        self.assertEqual(before,self.remote_events())
        self.assertTrue(self.receipt(self.cli(self.args())))

    def test_parent_moves_between_validation_and_push(self):
        preview = self.cli(self.args(extra=('--preview',))).stdout
        draft, _ = json.JSONDecoder().raw_decode(preview[preview.index('{'):])
        revision = event('revise', 5, reply=self.submission)
        revision['actor']['session_id'] = self.operator_id
        def revise_first(attempt):
            if attempt == 0:
                board.post(self.peer, revision)
        with self.assertRaisesRegex(ValueError, 'not awaiting review'):
            board.post(self.root, draft, before_push=revise_first)
        self.assertFalse(any('decision' in e for e in self.remote_events()))

    def test_bound_source_cannot_be_referred_without_review_authority(self):
        # Pin the parent receiver to a synthetic native window, then enable
        # product-bound routes. An ordinary request cannot impersonate that seat.
        sid = self.operator_id
        cfg = dict(self.config, review_routes={
            group: {agent: f'role-example-{agent}-{group}' for agent in ('claude','codex')}
            for group in ('desk','owner')})
        self.publish_config(self.root, cfg)
        with patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID':''}):
            refused = self.cli(self.args(actor=sid), success=False)
        self.assertIn('current product window and host must be verified', refused.stderr)
        self.assertFalse(any('decision' in e for e in self.remote_events()))

    def test_disable_between_validation_and_push(self):
        preview = self.cli(self.args(extra=('--preview',))).stdout
        draft, _ = json.JSONDecoder().raw_decode(preview[preview.index('{'):])
        def disable_first(attempt):
            if attempt == 0:
                self.publish_config(self.peer, dict(self.config, decision_requests=False))
        with self.assertRaisesRegex(ValueError, 'not enabled'):
            board.post(self.root, draft, before_push=disable_first)
        self.assertFalse(any('decision' in e for e in self.remote_events()))


class DecisionRequestsClone(DecisionRequests):
    transport = 'clone'


if __name__ == '__main__':
    unittest.main()
