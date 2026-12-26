#!/usr/bin/env python3
"""Behavioral regression tests, including encrypted Git transport and posting races."""
import copy
import datetime as dt
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import board
import board_transport as bt
from board_workflow import reduce_workflow, COARSE
from board_schema import errors, check_schema, history_errors
import os as _os
import sys as _sys
# These tests act for windows of their own under made-up ids; the id of the window that runs them would make the board refuse
# a reviewer handover as typed by another window (CONTRACT.md#reviewer-window-hands-over).
for _k in ('CLAUDE_CODE_SESSION_ID', 'CODEX_THREAD_ID'):
    _os.environ.pop(_k, None)

# The board reads the owner's delegation through the sibling rule guard (delegation_roles); the tests never read the real
# personal layer: a failing command = "the guard cannot answer" = the role check is left to the guard's apply.
_os.environ.setdefault(board.DELEGATION_CMD_ENV, json.dumps(['false']))
# A desktop session running the tests exports CLAUDE_CODE_ENTRYPOINT=claude-desktop, which makes an owner board's request to
# a role deliver in the background (CONTRACT.md#background-delivery); the tests expect the foreground post unless they
# turn it on themselves (BackgroundDelivery), so the result does not depend on where they run.
_os.environ.setdefault(board.BACKGROUND_DELIVERY_ENV, '0')
# Nothing of the real machine: the checks before an approval answer "cannot judge" (test_board_approval_roundtrip.py turns
# them on), and the marks of review windows go to a directory of this run (a session running the tests has a native id).
_os.environ.setdefault(board.APPROVAL_PRECHECK_ENV, json.dumps(['false']))
_os.environ.setdefault(board.REVIEW_DESK_STATE_ENV, tempfile.mkdtemp(prefix='board-desk-marks-'))


def delegation_stub(roles, enabled=True):
    """A JSON argv for board.DELEGATION_CMD_ENV that answers like the rule guard's `delegation --json`."""
    return json.dumps([_sys.executable, '-c',
                       'import json,sys; print(json.dumps({"enabled": sys.argv[2] == "1", "reviewer_roles": json.loads(sys.argv[1]), "why": ""}))',
                       json.dumps(list(roles)), '1' if enabled else '0'])

_os.environ.setdefault(board.POST_WAIT_ENV,'0,0')   # no wait between the pushes a fixture remote rejects
NOW=dt.datetime.now(dt.timezone.utc)
SCHEMA=json.loads(board.SCHEMA_PATH.read_text())

def event(kind, seq, *, agent=None, reply=None, lease=12, thread='2026-09-06-example'):
    agent=agent or ('claude' if kind in {'request','accept','revise','abandoned'} else 'codex')
    t=NOW+dt.timedelta(seconds=seq)
    e,_=board.view.build_template(kind='update',project='example',thread=thread,task='Example',agent=agent,repo='o/example',restricted=False,lease_hours=12,summary='Example '+kind,now=t)
    e.update(schema_version=2,kind=kind,event_id=f'{board.view.compact(t)}-{agent}-{seq:06x}',request_id=f'{board.view.compact(NOW)}-claude-000000')
    e['actor']['instance']=agent+'@fixture'
    e['actor']['session_id']=agent+'-session-001'
    if kind=='request': e.update(assignee={'agent':'codex','session_id':'codex-session-001'},acceptance='Check the result independently.')
    if kind=='claim': e['lease_until']=board.view.iso_z(t+dt.timedelta(hours=lease))
    if reply: e['reply_to']=reply['event_id']
    if kind=='submit': e['deliverables']=['results/example.md']
    if kind=='accept': e['references']=['results/independent-review.md']
    return e

def chain():
    r=event('request',0); c=event('claim',1); sub=event('submit',2,reply=c)
    return r,c,sub

def need_companions(case, *names):
    """Skip a test that reads layer-1 claude-config companions next to this engine when one is absent (a checkout
    without claude-config beside it): without this the test fails with an unrelated message (measured)."""
    missing=[n for n in names if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/n).is_file()]
    if missing: case.skipTest('the claude-config companion is not next to this engine: '+', '.join(missing))


class TargetModel(unittest.TestCase):
    """request/handover print the addressed session's actual model (transcript) and --expect-model can refuse."""
    def _fixture(self):
        td=tempfile.TemporaryDirectory(); root=Path(td.name)
        (root/'sessions').mkdir(); (root/'projects'/'-w-p').mkdir(parents=True)
        sid='0123abcd-0000-4000-8000-000000000001'
        (root/'sessions'/'1.json').write_text(json.dumps({'pid':__import__('os').getpid(),'sessionId':sid,'cwd':'/w/p','name':'fixture session','hostSessionId':'local_fixture','status':'idle'}))
        (root/'projects'/'-w-p'/f'{sid}.jsonl').write_text(json.dumps({'type':'assistant','message':{'role':'assistant','model':'claude-opus-5-5'},'timestamp':'2026-01-01T00:00:00Z'})+'\n')
        return td, sid
    def test_note_and_expect(self):
        import os
        td,sid=self._fixture(); saved={k:os.environ.get(k) for k in ('CLAUDE_SESSIONS_DIR','CLAUDE_PROJECTS_DIR')}
        os.environ['CLAUDE_SESSIONS_DIR']=str(Path(td.name)/'sessions'); os.environ['CLAUDE_PROJECTS_DIR']=str(Path(td.name)/'projects')
        try:
            if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py').is_file():
                self.skipTest('layer-1 session_model.py not installed')
            note=board.target_model_note(sid)
            self.assertIn('claude-opus-5-5',note); self.assertIn('tier opus',note)
            self.assertIn('claude-opus-5-5',board.target_model_note(sid,'opus'))          # tier matches
            self.assertIn('claude-opus-5-5',board.target_model_note(sid,'opus-5-5'))      # substring matches
            with self.assertRaises(ValueError): board.target_model_note(sid,'fable')       # mismatch refuses
            self.assertIn('役割 id',board.target_model_note('role-x-y','fable'))           # a role has no model yet
            self.assertIn('記録に無い',board.target_model_note('ffffffff-0000-4000-8000-000000000009','fable'))  # unknown: reported, not refused
            self.assertIsNone(board.target_model_note(None))
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()


class CounterpartAddress(unittest.TestCase):
    """After a post, the session that must act next gets a SendMessage address when it is alive on this machine,
    whatever config dir it registered in (a session started through an account-pinned server is not reachable by name)."""
    def test_reviewer_and_role_resolve_to_socket_address(self):
        import os
        if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py').is_file():
            self.skipTest('layer-1 session_model.py not installed')
        td=tempfile.TemporaryDirectory(); root=Path(td.name); (root/'sessions').mkdir()
        pid=os.getpid()
        (root/'sessions'/'1.json').write_text(json.dumps({'pid':pid,'sessionId':'claude-session-001','cwd':'/w/p','messagingSocketPath':'/tmp/cc-socks/41.sock'}))
        (root/'sessions'/'2.json').write_text(json.dumps({'pid':pid,'sessionId':'0123abcd-0000-4000-8000-000000000002','cwd':'/w/p','messagingSocketPath':'/tmp/cc-socks/42.sock'}))
        saved=os.environ.get('CLAUDE_SESSIONS_DIR'); os.environ['CLAUDE_SESSIONS_DIR']=str(root/'sessions')
        try:
            r,c,sub=chain()
            note=board.counterpart_note(('codex','codex-session-001'),sub,[r,c])
            self.assertIn('uds:/tmp/cc-socks/41.sock',note)                         # submit → the reviewer
            self.assertIsNone(board.counterpart_note(('claude','claude-session-001'),sub,[r,c]))   # never yourself
            self.assertIsNone(board.counterpart_note(('claude','claude-session-001'),c,[r]))      # claim waits on the codex claimant
            # a role id resolves through the native id prefix the acting session named itself with when it claimed
            r2=event('request',10,thread='2026-09-06-role'); r2['assignee']={'agent':'claude','session_id':'role-example-x'}
            c2=event('claim',11,agent='claude',thread='2026-09-06-role'); c2['actor']['session_id']='role-example-x'
            c2['actor']['task']='0123abcd (opus-5-5)'; c2['request_id']=r2['request_id']
            self.assertEqual(board.live_address('claude','role-example-x',[r2,c2]),'uds:/tmp/cc-socks/42.sock')
            self.assertEqual(board.live_address('claude','role-example-y',[r2,c2]),'')  # no named claim yet → unknown
            self.assertEqual(board.live_address('codex','codex-session-001',[]),'')     # another vendor → unknown
            (root/'sessions'/'1.json').write_text(json.dumps({'pid':2**30,'sessionId':'claude-session-001','messagingSocketPath':'/tmp/cc-socks/41.sock'}))
            self.assertIsNone(board.counterpart_note(('codex','codex-session-001'),sub,[r,c]))  # not alive → nothing
        finally:
            if saved is None: os.environ.pop('CLAUDE_SESSIONS_DIR',None)
            else: os.environ['CLAUDE_SESSIONS_DIR']=saved
            td.cleanup()


class CodexCounterpart(unittest.TestCase):
    """A Codex thread has no SendMessage: after a post the poster gets the `codex queue` command for the Codex thread
    that must act next (alive = its writer lock is held open), and a Codex poster is not told to SendMessage."""
    TID='01a00000-0000-7000-8000-0000000000aa'
    def setUp(self):
        import os, sqlite3
        if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'codex_threads.py').is_file():
            self.skipTest('layer-1 codex_threads.py not installed')
        self.td=tempfile.TemporaryDirectory(); home=Path(self.td.name)
        (home/'thread-writer-locks').mkdir(); self.lock=home/'thread-writer-locks'/f'{self.TID}.lock'; self.lock.write_text('')
        db=sqlite3.connect(home/'state_5.sqlite')
        db.execute('CREATE TABLE threads (id TEXT, cwd TEXT, title TEXT, model TEXT, reasoning_effort TEXT, source TEXT, updated_at INTEGER, archived INTEGER)')
        db.execute('INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)',(self.TID,'/w/p','fixture','codex-model-x','high','vscode',1,0)); db.commit(); db.close()
        exe=home/'codex'; exe.write_text('#!/bin/sh\n'); exe.chmod(0o755)
        self.saved={k:os.environ.get(k) for k in ('CODEX_HOME','CODEX_CLI_PATH','CLAUDE_SESSIONS_DIR')}
        os.environ['CODEX_HOME']=str(home); os.environ['CODEX_CLI_PATH']=str(exe)
        os.environ['CLAUDE_SESSIONS_DIR']=str(home/'no-claude-sessions')
    def tearDown(self):
        import os
        for k,v in self.saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        self.td.cleanup()
    def request_to(self, session):
        r=event('request',0); r['assignee']={'agent':'codex','session_id':session}; return r
    def test_queue_command_for_the_codex_thread(self):
        r=self.request_to(self.TID)
        note=board.counterpart_note(('claude','claude-session-001'),r,[])
        self.assertIn(f'queue --thread {self.TID}',note); self.assertIn('今は開いていない',note)   # lock not held
        self.assertIn('--sync',note)                                                               # the line says how to read
        with open(self.lock):                                                                      # a client holds the lock
            if board._codex_threads().held_lock_ids() is None: self.skipTest('lsof unavailable')
            self.assertIn('生きている',board.counterpart_note(('claude','claude-session-001'),r,[]))
    def test_role_resolves_through_the_claimant_name(self):
        r=self.request_to('role-example-codex'); c=event('claim',1); c['actor']['session_id']='role-example-codex'
        c['actor']['task']=self.TID[:8]+' (codex-model-x)'; c['request_id']=r['request_id']
        blk=event('blocker',2,reply=c); blk['actor']['session_id']='role-example-codex'
        ans=event('update',3,agent='claude',reply=blk)
        note=board.counterpart_note(('claude','claude-session-001'),ans,[r,c,blk])
        self.assertIn(f'queue --thread {self.TID}',note); self.assertIn('--session role-example-codex',note)
    def test_native_worker_assignment_receives_literal_sync_command(self):
        import shlex
        r=self.request_to(self.TID)
        root=Path(self.td.name)/'board with spaces'
        r['summary']='Payload must not become a shell argument; $(false)'
        note=board.counterpart_note(('claude','claude-session-001'),r,[],root=root)
        argv=shlex.split(note.split(': ',1)[1])
        self.assertEqual(argv[-4:-1],['--thread',self.TID,'--message'])
        self.assertNotIn(r['summary'],argv[-1])
        self.assertEqual(shlex.split(argv[-1].split('`')[1]),
                         ['python3',str((board.ENGINE/'board.py').resolve()),'show','--root',str(root.resolve()),
                          '--agent','codex','--session',self.TID,'--request',r['event_id'],'--sync'])
        self.assertIn('今回の依頼の Git 担当',argv[-1])
        n=event('note',1,agent='claude',reply=r)
        note=board.counterpart_note(('claude','claude-session-001'),n,[r],root=root)
        self.assertIn(r['event_id'],note)
        self.assertNotIn(n['event_id'],note)
        unsafe_root=Path(self.td.name)/'board`path'
        note=board.counterpart_note(('claude','claude-session-001'),r,[],root=unsafe_root)
        self.assertNotIn('show --root',note)
    def test_queue_sync_command_does_not_change_role_reviewer_or_restricted_handoff(self):
        root=Path(self.td.name)/'board'
        r=self.request_to('role-example-codex'); c=event('claim',1)
        c['actor'].update(session_id='role-example-codex',task=self.TID[:8]+' (codex-model-x)')
        n=event('note',2,agent='claude',reply=r)
        note=board.counterpart_note(('claude','claude-session-001'),n,[r,c],root=root)
        self.assertIn('--session role-example-codex',note)
        self.assertNotIn('show --root',note)

        r,c,sub=chain()
        r['actor'].update(agent='codex',session_id=self.TID)
        note=board.counterpart_note(('codex','codex-session-001'),sub,[r,c],root=root)
        self.assertIn(f'queue --thread {self.TID}',note)
        self.assertNotIn('show --root',note)

        r=self.request_to(self.TID); r['source_policy']='encrypted-metadata-only'
        note=board.counterpart_note(('claude','claude-session-001'),r,[],root=root)
        self.assertIn(f'queue --thread {self.TID}',note)
        self.assertNotIn('show --root',note)
    def test_role_addressed_to_claude_but_claimed_by_codex_reaches_the_codex_thread(self):
        # a role is not one vendor (CONTRACT#role-any-agent): the line follows the vendor that acts under it
        r=event('request',0); r['assignee']={'agent':'claude','session_id':'role-example-partner'}
        c=event('claim',1); c['actor']['session_id']='role-example-partner'; c['actor']['task']=self.TID[:8]+' (codex-model-x)'
        blk=event('blocker',2,reply=c); blk['actor']['session_id']='role-example-partner'
        ans=event('update',3,agent='claude',reply=blk)
        note=board.counterpart_note(('claude','claude-session-001'),ans,[r,c,blk])
        self.assertIn(f'queue --thread {self.TID}',note); self.assertIn('--session role-example-partner',note)
    def test_note_inside_a_request_reaches_the_other_participant(self):
        # measured: the requester's note answering a blocker printed no line, and the worker was not told
        r=self.request_to(self.TID); c=event('claim',1); c['actor']['session_id']=self.TID
        blk=event('blocker',2,reply=c); blk['actor']['session_id']=self.TID
        n=event('note',3,agent='claude',reply=blk)
        note=board.counterpart_note(('claude','claude-session-001'),n,[r,c,blk])
        self.assertIn(f'queue --thread {self.TID}',note); self.assertIn('相手の',note)
    def test_independent_accept_points_to_the_original_codex_requester(self):
        r,c,sub=chain()
        r['actor'].update(agent='codex',session_id=self.TID,instance=f'codex@{board.this_host()}')
        reviewer='role-example-reviewer'
        handover=event('handover',3,agent='codex',reply=r)
        handover['actor']['session_id']=self.TID
        handover.update(handover_role='reviewer',target={'agent':'codex','session_id':reviewer})
        receipt=event('accept',4,agent='codex',reply=sub)
        receipt['actor']['session_id']=reviewer
        rows=[r,c,sub,handover]
        note=board.counterpart_note(('codex',reviewer),receipt,rows)
        self.assertIn(f'queue --thread {self.TID}',note)
        self.assertIn(f"show --request {r['event_id']} --sync",note)
        self.assertIn(receipt['event_id'],note)
        with self.subTest('review was written from the parent under its role'):
            receipt['actor']['task']=self.TID[:8]+' (fixture)'
            self.assertIsNone(board.counterpart_note(('codex',reviewer),receipt,rows))
            receipt['actor']['task']='fixture'
        with self.subTest('wrong host'):
            r['actor']['instance']='codex@another-host'
            self.assertIsNone(board.counterpart_note(('codex',reviewer),receipt,rows))
            r['actor']['instance']=f'codex@{board.this_host()}'
        with self.subTest('restricted source'):
            receipt['source_policy']='encrypted-metadata-only'
            self.assertIsNone(board.counterpart_note(('codex',reviewer),receipt,rows))
            receipt['source_policy']='ordinary'
        with self.subTest('wrong submission'):
            receipt['reply_to']=c['event_id']
            self.assertIsNone(board.counterpart_note(('codex',reviewer),receipt,rows))
    def test_unknown_thread_is_silent(self):
        r=self.request_to('01a00000-0000-7000-8000-0000000000bb')   # not in this machine's state, no lock
        self.assertIsNone(board.counterpart_note(('claude','claude-session-001'),r,[],root=Path(self.td.name)))
        self.assertIsNone(board.counterpart_note(('claude','claude-session-001'),self.request_to('codex-session-001'),[]))
    def test_codex_poster_is_not_told_to_sendmessage(self):
        import os
        sess=Path(self.td.name)/'claude-sessions'; sess.mkdir()
        (sess/'1.json').write_text(json.dumps({'pid':os.getpid(),'sessionId':'claude-session-001','cwd':'/w/p','messagingSocketPath':'/tmp/cc-socks/41.sock'}))
        os.environ['CLAUDE_SESSIONS_DIR']=str(sess)
        if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py').is_file():
            self.skipTest('layer-1 session_model.py not installed')
        r,c,sub=chain()
        note=board.counterpart_note(('codex','codex-session-001'),sub,[r,c])
        self.assertIn('uds:/tmp/cc-socks/41.sock',note); self.assertIn('SendMessage が無い',note)
        self.assertNotIn('SendMessage の to',note)
    def test_target_model_of_a_codex_thread(self):
        self.assertIn('codex-model-x effort high',board.target_model_note(self.TID,None,'codex'))
        self.assertIn('codex-model-x',board.target_model_note(self.TID,'model-x','codex'))
        with self.assertRaises(ValueError): board.target_model_note(self.TID,'fable','codex')
        self.assertIn('記録に無い',board.target_model_note('01a00000-0000-7000-8000-0000000000bb','fable','codex'))


class Workflow(unittest.TestCase):
    def state(self,events,now=None): return reduce_workflow(events,now or NOW+dt.timedelta(seconds=30))
    def test_delivery_receipt_and_revision(self):
        r,c,sub=chain()
        for events,status,who in [([r],'requested','codex'),([r,c],'working','codex'),([r,c,sub],'submitted','claude')]:
            s=self.state(events); self.assertFalse(s['errors']); self.assertEqual((s['status'],s['waiting_on']['agent']),(status,who))
        rev=event('revise',3,reply=sub); sub2=event('submit',4,reply=c); acc=event('accept',5,reply=sub2)
        self.assertEqual(self.state([r,c,sub,rev])['status'],'revision')
        s=self.state([r,c,sub,rev,sub2,acc]); self.assertFalse(s['errors']); self.assertEqual(s['status'],'accepted'); self.assertIsNone(s['waiting_on'])
    def test_self_accept_wrong_reference_and_legacy_done(self):
        r,c,sub=chain()
        for bad in [event('accept',3,agent='codex',reply=sub),event('accept',3,reply=c),event('done',3)]:
            s=self.state([r,c,sub,bad]); self.assertTrue(s['errors']); self.assertEqual(s['status'],'submitted')
        bad=event('done',3); bad['schema_version']=1
        s=self.state([r,c,sub,bad]); self.assertTrue(s['errors']); self.assertEqual(s['waiting_on']['agent'],'claude')
    def test_claim_race_expiry_and_release(self):
        r,c,sub=chain(); c2=event('claim',3); c2['actor']['session_id']='codex-session-002'
        self.assertTrue(self.state([r,c,c2])['errors'])
        self.assertEqual(self.state([r,c],NOW+dt.timedelta(days=1))['status'],'stale')
        rel=event('release',2,reply=c)
        c2['actor']['session_id']='codex-session-001'
        self.assertFalse(self.state([r,c,rel,c2])['errors'])
        late=event('submit',24*3600,reply=c)
        self.assertTrue(self.state([r,c,late],NOW+dt.timedelta(days=2))['errors'])
        self.assertEqual(self.state([r,c,sub],NOW+dt.timedelta(days=2))['status'],'submitted')
    def test_blocker_return(self):
        r,c,_=chain(); b=event('blocker',2); response=event('update',3,agent='claude',reply=b)
        self.assertEqual(self.state([r,c,b])['waiting_on']['agent'],'claude')
        self.assertEqual(self.state([r,c,b,response])['status'],'working')

    def test_answer_to_an_answered_blocker_names_the_open_one(self):
        # measured: the requester answered the first (already answered) blocker while a second one was open
        r,c,_=chain(); b1=event('blocker',2,reply=c); a1=event('update',3,agent='claude',reply=b1)
        b2=event('blocker',4,reply=c); stale=event('update',5,agent='claude',reply=b1)
        errs=self.state([r,c,b1,a1,b2,stale])['errors']
        self.assertEqual(len(errs),1); self.assertIn('the open blocker is '+b2['event_id'],errs[0])
        self.assertIn('update --reply-to '+b2['event_id'],errs[0])

    def test_expired_worker_lease_keeps_unanswered_question_with_reviewer(self):
        r,c,_=chain(); q=event('blocker',2)
        late=NOW+dt.timedelta(days=2)
        w=self.state([r,c,q],late)
        self.assertEqual(w['status'],'blocked')
        self.assertTrue(w['claim_expired'])
        self.assertEqual(w['waiting_on'],{'agent':'claude','session_id':'claude-session-001'})
        t=board.view.derive([r,c,q],late)['example',r['thread_id']]
        self.assertEqual(t['active_claims'],[])
        self.assertEqual(t['stale_claims'],[c])
        row=board.view.workflow_row('example',r['thread_id'],t,reader=w['waiting_on'])
        self.assertTrue(row['actionable'])
        self.assertTrue(row['claim_expired'])
        self.assertEqual(row['reply_to'],q['event_id'])
        self.assertEqual(row['lease_until'],c['lease_until'])

    def test_reclaim_cannot_answer_or_bypass_an_open_question(self):
        r,c,_=chain(); q=event('blocker',2)
        renewed=event('claim',2*86400)
        w=self.state([r,c,q,renewed],NOW+dt.timedelta(days=2,seconds=10))
        self.assertFalse(w['errors'])
        self.assertFalse(w['claim_expired'])
        self.assertEqual(w['status'],'blocked')
        self.assertEqual(w['blocker'],q)
        self.assertIsNone(w['answer'])
        bad=event('submit',2*86400+1,reply=renewed)
        w=self.state([r,c,q,renewed,bad],NOW+dt.timedelta(days=2,seconds=10))
        self.assertTrue(w['errors'])
        self.assertIsNone(w['submission'])
        self.assertEqual(w['status'],'blocked')

    def test_release_and_handover_preserve_question_until_explicit_reply(self):
        r,c,_=chain(); q=event('blocker',2)
        released=event('release',3,reply=c)
        w=self.state([r,c,q,released])
        self.assertFalse(w['errors']); self.assertIsNone(w['claim'])
        self.assertEqual(w['status'],'blocked'); self.assertEqual(w['blocker'],q)
        answer=event('update',4,agent='claude',reply=q)
        w=self.state([r,c,q,released,answer])
        self.assertEqual(w['status'],'requested'); self.assertEqual(w['answer'],answer)
        hand=event('handover',3,agent='claude',reply=r)
        hand.update(handover_role='assignee',target={'agent':'codex','session_id':'codex-replacement'})
        w=self.state([r,c,q,hand])
        self.assertEqual(w['status'],'blocked'); self.assertEqual(w['blocker'],q)
        self.assertEqual(w['waiting_on']['session_id'],'claude-session-001')
        w=self.state([r,c,q,hand,answer])
        self.assertFalse(w['errors']); self.assertEqual(w['status'],'requested')
        self.assertEqual(w['waiting_on']['session_id'],'codex-replacement')

    def test_late_answer_requires_reclaim_but_late_receipt_does_not(self):
        r,c,sub=chain(); q=event('blocker',2)
        hand=event('handover',3,agent='claude',reply=r)
        hand.update(handover_role='reviewer',target={'agent':'claude','session_id':'claude-new-reviewer'})
        late=NOW+dt.timedelta(days=2,seconds=10)
        w=self.state([r,c,q,hand],late)
        self.assertEqual(w['status'],'blocked')
        self.assertEqual(w['waiting_on']['session_id'],'claude-new-reviewer')
        answer=event('update',2*86400,agent='claude',reply=q)
        answer['actor']['session_id']='claude-new-reviewer'
        w=self.state([r,c,q,hand,answer],late)
        self.assertFalse(w['errors']); self.assertEqual(w['status'],'stale')
        self.assertEqual(w['waiting_on']['agent'],'codex'); self.assertEqual(w['answer'],answer)
        renewed=event('claim',2*86400+1)
        submitted=event('submit',2*86400+2,reply=renewed)
        w=self.state([r,c,q,hand,answer,renewed,submitted],late)
        self.assertFalse(w['errors']); self.assertEqual(w['status'],'submitted')
        # A result submitted under a live claim still awaits receipt after expiry.
        w=self.state([r,c,sub],late)
        self.assertEqual(w['status'],'submitted'); self.assertTrue(w['claim_expired'])
        self.assertEqual(w['waiting_on']['agent'],'claude')
        self.assertEqual(self.state([r,c,sub,event('accept',2*86400,reply=sub)],late)['status'],'accepted')

    def test_handoff_packet_retains_question_answer_and_submission_evidence(self):
        r,c,_=chain(); sub=event('submit',4,reply=c)
        r['references']=['spec.md']; sub['references']=['commit/worker-result']
        sub['summary']='Correction: draft is not author approval.'
        b=event('blocker',2); b['summary']='Is conditional probability assumed?'
        answer=event('update',3,agent='claude',reply=b); answer['summary']='Explain it in the coin example.'
        def row(events):
            state=board.view.derive(events,NOW+dt.timedelta(seconds=30))['example',r['thread_id']]
            return board.view.workflow_row('example',r['thread_id'],state,
                reader={'agent':'claude','session_id':'claude-session-001'})
        blocked=row([r,c,b])
        self.assertEqual(blocked['question']['summary'],b['summary'])
        self.assertIsNone(blocked['answer'])
        answered=row([r,c,b,answer])
        self.assertEqual(answered['answer']['summary'],answer['summary'])
        self.assertEqual(answered['answer']['reply_to'],b['event_id'])
        submitted=row([r,c,b,answer,sub])
        self.assertEqual(submitted['submission']['references'],['commit/worker-result'])
        self.assertEqual(submitted['references'],['spec.md'])
        self.assertEqual(submitted['submission']['summary'],sub['summary'])
        self.assertTrue(submitted['actionable'])
        # An inert note cannot replace a question's actual answer or a submission.
        n=event('note',6,agent='claude'); n['summary']='An unrelated status note.'
        noted=row([r,c,b,answer,sub,n])
        self.assertEqual(noted['answer'],submitted['answer'])
        self.assertEqual(noted['submission'],submitted['submission'])
        self.assertIn(answer['summary'],'\n'.join(board.view.handoff_lines(noted)))

    def test_resubmission_keeps_review_target_and_ignores_fake_receipt(self):
        r,c,sub=chain(); rev=event('revise',3,reply=sub)
        rev['summary']='Clarify the assumptions.'; rev['references']=['review/first']
        sub2=event('submit',4,reply=c); sub2['references']=['commit/second']; sub2['deliverables']=['results/second.md']
        events=[r,c,sub,rev,sub2]
        def state(): return board.view.derive(events,NOW+dt.timedelta(seconds=30))['example',r['thread_id']]
        w=state()['workflow']
        self.assertEqual(w['status'],'submitted')
        self.assertEqual(w['submission']['event_id'],sub2['event_id'])
        self.assertEqual(w['review']['reply_to'],sub['event_id'])
        acc=event('accept',5,reply=sub2); events.append(acc)
        w=state()['workflow']
        self.assertEqual(w['review']['event_id'],acc['event_id'])
        self.assertEqual(w['review']['reply_to'],sub2['event_id'])
        bad=event('accept',6,agent='codex',reply=sub2); events.append(bad)
        broken=state()
        self.assertEqual(broken['workflow']['status'],'invalid')
        self.assertEqual(broken['workflow']['review']['event_id'],acc['event_id'])
        self.assertFalse(board.view.workflow_row('example',r['thread_id'],broken,
            reader={'agent':'codex','session_id':'codex-session-001'})['actionable'])
    def test_sessions_not_vendor_and_explicit_handover(self):
        r,c,sub=chain()
        wrong=event('accept',3,reply=sub); wrong['actor']['session_id']='claude-another-session'
        s=self.state([r,c,sub,wrong]); self.assertTrue(s['errors']); self.assertEqual(s['status'],'submitted')
        hand=event('handover',4,agent='claude',reply=r)
        hand.update(handover_role='reviewer',target={'agent':'claude','session_id':'claude-another-session'})
        s=self.state([r,c,sub,hand]); self.assertFalse(s['errors']); self.assertEqual(s['waiting_on']['session_id'],'claude-another-session')
        accepted=event('accept',5,reply=sub); accepted['actor']['session_id']='claude-another-session'
        self.assertEqual(self.state([r,c,sub,hand,accepted])['status'],'accepted')
        # Different sessions of the same vendor are legitimate participants.
        same_vendor=copy.deepcopy(r); same_vendor['assignee']={'agent':'claude','session_id':'claude-worker-session'}
        worker=event('claim',1,agent='claude'); worker['actor']['session_id']='claude-worker-session'
        self.assertFalse(self.state([same_vendor,worker])['errors'])
        takeover=event('claim',2,agent='claude'); takeover['actor']['session_id']='claude-third-session'
        self.assertTrue(self.state([same_vendor,worker,takeover])['errors'])
        # Owner can recover an unavailable reviewer, explicitly and visibly.
        owner=copy.deepcopy(hand); owner['actor'].update(agent='human',session_id='owner-session')
        self.assertFalse(self.state([r,c,sub,owner])['errors'])
        # Same session can continue on a different host/surface.
        moved=copy.deepcopy(sub); moved['actor']['instance']='codex@another-host'
        self.assertFalse(self.state([r,c,moved])['errors'])
        # Handing the work to another session revokes the former claim.
        transfer=event('handover',2,agent='claude',reply=r)
        transfer.update(handover_role='assignee',target={'agent':'codex','session_id':'codex-replacement'})
        self.assertEqual(self.state([r,c,transfer])['waiting_on']['session_id'],'codex-replacement')
        self.assertTrue(self.state([r,c,transfer,sub])['errors'])

    def test_role_address_is_not_one_vendor(self):
        # measured: requests to `claude` + a role went unclaimed while the session working under it was a Codex
        # session, whose inbox and claim also compared the agent. A role id names whichever session opens under it.
        r=event('request',0); r['assignee']={'agent':'claude','session_id':'role-example-partner'}
        c=event('claim',1); c['actor']['session_id']='role-example-partner'
        sub=event('submit',2,reply=c); sub['actor']['session_id']='role-example-partner'
        s=self.state([r,c,sub]); self.assertFalse(s['errors']); self.assertEqual(s['status'],'submitted')
        self.assertEqual(self.state([r,c,sub,event('accept',3,reply=sub)])['status'],'accepted')
        # one role, one claim: a Claude session under the same role cannot take over a live Codex claim
        other=event('claim',2,agent='claude'); other['actor']['session_id']='role-example-partner'
        self.assertTrue(self.state([r,c,other])['errors'])
        # a reviewer role answers from either vendor
        rv=copy.deepcopy(r); rv['assignee']={'agent':'codex','session_id':'codex-session-001'}
        hand=event('handover',1,agent='claude',reply=rv); hand.update(handover_role='reviewer',target={'agent':'claude','session_id':'role-example-review'})
        c2=event('claim',2); sub2=event('submit',3,reply=c2)
        acc=event('accept',4,agent='codex',reply=sub2); acc['actor']['session_id']='role-example-review'
        self.assertEqual(self.state([rv,hand,c2,sub2,acc])['status'],'accepted')
        # a native id still names one vendor's session
        n=copy.deepcopy(r); n['assignee']={'agent':'claude','session_id':'shared-native-id'}
        nc=event('claim',1); nc['actor']['session_id']='shared-native-id'
        self.assertTrue(self.state([n,nc])['errors'])
        # requester and assignee cannot be one role across vendors
        selfreq=copy.deepcopy(r); selfreq['actor'].update(agent='codex',session_id='role-example-partner')
        self.assertTrue(self.state([selfreq])['errors'])

    def test_schema_privacy_and_required_fields(self):
        check_schema(SCHEMA)
        for e in chain(): self.assertEqual(errors(e,SCHEMA),[])
        e=event('request',0); del e['acceptance']; self.assertTrue(errors(e,SCHEMA))
        e=event('request',0); e.update(source_policy='encrypted-metadata-only',summary=COARSE['request'],acceptance='Confirm completion in source.')
        e['project']={'key':'restricted','repo':None}; e['actor']['task']='restricted-task'; e.pop('details')
        self.assertEqual(errors(e,SCHEMA),[])
        e['deliverables']=['secret/path']; self.assertTrue(errors(e,SCHEMA))
        _,_,sub=chain(); accept=event('accept',3,reply=sub); accept['references']=[]
        self.assertTrue(errors(accept,SCHEMA))
        accept.update(source_policy='encrypted-metadata-only',summary=COARSE['accept'])
        accept['project']={'key':'restricted','repo':None}; accept['actor']['task']='restricted-task'
        accept.pop('details')
        self.assertEqual(errors(accept,SCHEMA),[])
    def test_thread_isolation(self):
        r,c,sub=chain(); other=event('request',0,thread='2026-09-06-other'); other['event_id']='20260906T010000Z-claude-aaaaaa'; other['request_id']=other['event_id']
        t=board.view.derive([r,c,sub,other],NOW+dt.timedelta(seconds=30))
        self.assertFalse(t['example','2026-09-06-example']['closed'])
        self.assertEqual(t['example','2026-09-06-other']['workflow']['status'],'requested')

class Pickup(unittest.TestCase):
    def note(self, seq, session, when=None):
        e=event('note',seq,agent='claude'); e['actor']['session_id']=session; e['summary']=f'{board.PICKUP} 受け持つ'
        if when: e['created_at']=board.view.iso_z(when)
        return e
    def test_first_after_the_last_transition_holds(self):
        r,c,sub=chain(); rid=r['request_id']
        a=self.note(3,'a'); b=self.note(4,'b')
        self.assertIsNone(board.live_pickup([r,c,sub],rid))
        self.assertEqual(board.live_pickup([r,c,sub,a,b],rid)['actor']['session_id'],'a')
        self.assertIsNone(board.live_pickup([r,c,a,sub],rid))   # the submission moved it on
    def test_expires(self):
        r,c,sub=chain(); old=self.note(3,'a',NOW-dt.timedelta(hours=board.PICKUP_HOLD_H,minutes=1))
        self.assertIsNone(board.live_pickup([r,c,sub,old],r['request_id']))
        self.assertIsNone(board.pickup_problem([r,c,sub,old],self.note(4,'b')))
    def test_problem(self):
        r,c,sub=chain()
        self.assertIn('引き受けられない',board.pickup_problem([r,c],self.note(2,'b')))   # a worker is on it
        self.assertIsNone(board.pickup_problem([r],self.note(1,'a')))
        self.assertIsNone(board.pickup_problem([r,self.note(1,'a')],self.note(2,'a')))     # the same session again
        self.assertIn('引き受け済み',board.pickup_problem([r,self.note(1,'a')],self.note(2,'b')))

class HandoffWaiting(unittest.TestCase):
    """board-serve's GET /due rows name the native session behind the role whose move it is and the submission's author."""
    def setUp(self):
        spec=importlib.util.spec_from_file_location('board_serve',Path(__file__).with_name('board-serve.py'))
        self.serve=importlib.util.module_from_spec(spec); spec.loader.exec_module(self.serve)
    def row(self, events, status='submitted', waiting='role-p-owner-review'):
        payload={'threads':[{'project':'p','thread_id':'t','closed':False,'events':events,
                             'workflow':{'status':status,'request_id':'R1','waiting_on':{'agent':'claude','session_id':waiting}}}]}
        return self.serve.handoff_waiting(payload).get('R1')
    def ev(self, kind, sid, task=''):
        return {'kind':kind,'request_id':'R1','created_at':'2026-11-02T00:00:00Z','actor':{'agent':'claude','session_id':sid,'task':task}}
    def test_role_and_submitter(self):
        evs=[self.ev('request','6fa02cac'),self.ev('claim','role-p-w','855058cc (opus)'),self.ev('submit','role-p-w','855058cc (opus)'),
             self.ev('revise','role-p-owner-review','abcdef12 (opus)'),self.ev('submit','role-p-w','855058cc (opus)')]
        r=self.row(evs)
        self.assertEqual((r['waiting_native'],r['submitter_native']),('abcdef12','855058cc'))
    def test_unnamed_role_and_no_submission(self):
        r=self.row([self.ev('request','6fa02cac')],status='requested',waiting='role-p-w')
        self.assertEqual((r['waiting_native'],r['submitter_native']),(None,None))   # nobody has acted as the role yet
    def test_waiting_event_is_the_last_transition(self):
        # a consumer that leaves the row to a live session still needs how long it has waited and who wrote it
        evs=[dict(self.ev('request','6fa02cac'),event_id='E0'),dict(self.ev('claim','role-p-w','855058cc (opus)'),event_id='E1'),
             dict(self.ev('blocker','role-p-w','855058cc (opus)'),event_id='E2',created_at='2026-11-02T01:00:00Z'),
             dict(self.ev('note','role-p-w','855058cc (opus)'),event_id='E3')]
        evs[2]['actor']['agent']='codex'
        r=self.row(evs,status='blocked')
        self.assertEqual(r['waiting_event'],{'event_id':'E2','created_at':'2026-11-02T01:00:00Z','agent':'codex'})   # a note does not move it


class Turns(unittest.TestCase):
    """turn_rows / turns_for: the open requests whose next move waits on one Claude session (the requester's end-of-turn
    check reads them; measured: a Codex worker's question waited about 85 minutes for a requester that had stopped watching)."""
    ME='claude-session-001'
    def test_question_and_submission_wait_on_the_requester(self):
        r,c,sub=chain(); b1=event('blocker',2,reply=c); a1=event('update',3,agent='claude',reply=b1); b2=event('blocker',4,reply=c)
        self.assertEqual(board.turns_for([r,c],self.ME),[])                       # the worker is on it
        got=board.turns_for([r,c,b1],self.ME)
        self.assertEqual([(x['status'],x['event_id'],x['by']) for x in got],[('blocked',b1['event_id'],'codex')])
        self.assertEqual(board.turns_for([r,c,b1,a1],self.ME),[])                 # answered = the worker's again
        self.assertEqual(board.turns_for([r,c,b1,a1,b2],self.ME)[0]['event_id'],b2['event_id'])   # the second question is a new event
        self.assertEqual(board.turns_for([r,c,sub],self.ME)[0]['status'],'submitted')
        self.assertEqual(board.turns_for([r,c,sub],self.ME[:8]+'-other'),[])      # another session
        self.assertEqual(board.turns_for([r,c,b1],'claude-s'),board.turns_for([r,c,b1],self.ME))   # an 8-character prefix names it too
    def test_role_reviewer_named_or_not(self):
        r,c,sub=chain()
        h=event('handover',0,agent='claude',reply=r); h.update(handover_role='reviewer',target={'agent':'claude','session_id':'role-example-owner-review'})
        h['event_id']=r['event_id'][:-6]+'00000f'
        self.assertEqual(board.turns_for([r,h,c,sub],self.ME)[0]['native'],self.ME)   # nobody acted as the role yet = the requester's
        rv=event('revise',3,agent='claude',reply=sub); rv['actor'].update(session_id='role-example-owner-review',task='abcdef12 (opus)')
        sub2=event('submit',5,reply=c)
        self.assertEqual(board.turns_for([r,h,c,sub,rv,sub2],self.ME),[])          # a named session acts as the role now
        self.assertEqual(board.turns_for([r,h,c,sub,rv,sub2],'abcdef12-0000-4000-8000-000000000000')[0]['event_id'],sub2['event_id'])
    def test_worker_side_and_codex_addresses(self):
        r,c,sub=chain(); rv=event('revise',3,reply=sub)
        self.assertEqual([x['native'] for x in board.turn_rows([r,c,sub,rv])],[None])   # a revision waits on the Codex worker
        self.assertEqual([(x['status'],x['native']) for x in board.turn_rows([r])],[('requested',None)])   # a request to Codex: no Claude session


class AfterStartFix(unittest.TestCase):
    """The requester's line after start_session: a capped effort is set at once, before the worker's first turn begins
    (measured: raised then, the first turn ran at the asked effort; raised after it, the worker stopped at step 0); a
    model is set after the first turn (a switch before it did not reach it, measured); the watch reads either outcome."""
    def test_effort_first_model_after_the_first_turn(self):
        t=board.after_start_fix({'model':'claude-opus-5-5','effort':'max'})
        self.assertLess(t.index('effort だけが違う = 同じ turn にすぐ set_session_effort'),t.index('--wait-first-turn'))
        self.assertIn('--wait-first-turn <返りの local_…> --model claude-opus-5-5 --effort max',t)
        self.assertIn('最初の turn の後に set_session_model → set_session_effort',t)
        self.assertIn('claim した = go は要らない',t)


class EffortCapNote(unittest.TestCase):
    """A desktop request asking an effort above the requester's own says so when it is posted: start_session takes an
    effort at or below the caller's and starts the worker on the caller's effort without a word (measured)."""
    def test_above_the_requesters_effort(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ,{'CLAUDE_EFFORT':'xhigh'}):
            t=board.effort_cap_note('max')
            self.assertIn('effort max は、 依頼元 (この session) の effort xhigh より高い',t)
            self.assertIn('set_session_effort(session_id=<返りの local_…>, effort=max)',t)
            self.assertEqual([board.effort_cap_note(x) for x in ('xhigh','high',None,'')],['']*4)
    def test_unknown_requester_effort_says_nothing(self):
        import os
        from unittest import mock
        env={k:v for k,v in os.environ.items() if k not in ('CLAUDE_EFFORT','CLAUDE_CODE_SESSION_ID')}
        with mock.patch.dict(os.environ,env,clear=True):
            self.assertEqual(board.effort_cap_note('max'),'')

class PickupRelease(unittest.TestCase):
    """CONTRACT.md#pickup-release: a pickup ends early only by a release note that names it, posted by its own window,
    by the holder's machine once that window has ended there, or on the owner's words. A live window's pickup stays."""
    HOLDER='0123abcd-0000-4000-8000-00000000000a'   # the window that picked up (native id) on host-a
    def pick(self, seq, session, instance, minutes_ago):
        e=event('note',seq,agent='claude'); e['actor'].update(session_id=session,instance=instance,task='coordinator')
        e['summary']=f'{board.PICKUP} 受け持つ'; e['created_at']=board.view.iso_z(NOW-dt.timedelta(minutes=minutes_ago))
        return e
    def rel(self, seq, pid, basis, session, instance, *extra):
        e=event('note',seq,agent='claude'); e['actor'].update(session_id=session,instance=instance,task='release')
        e['summary']=f'{board.PICKUP_RELEASE} {pid} (test)'
        e['details']='\n'.join(('release-basis: '+basis,)+extra)
        return e
    def why(self, *a): return board.pickup_release_problem(*a) or ''      # a mutated check returns None: FAIL, not ERROR
    def why_pickup(self, *a): return board.pickup_problem(*a) or ''
    def states(self, mapping):
        from unittest import mock
        return mock.patch.object(board,'session_state',side_effect=lambda agent,sid: mapping.get((sid or '')[:8],'unknown'))
    def test_self_release_ends_only_its_own_pickup(self):
        r,c,sub=chain(); rid=r['request_id']
        p=self.pick(3,'a-session','claude@host-a',5)
        mine=self.rel(4,p['event_id'],'self','a-session','claude@host-a')
        other=self.rel(4,p['event_id'],'self','b-session','claude@host-a')
        self.assertIsNone(board.pickup_release_problem([r,c,sub,p],[r,c,sub,p],mine))
        self.assertIn('自分の印でない',self.why([r,c,sub,p],[r,c,sub,p],other))
        self.assertIsNone(board.live_pickup([r,c,sub,p,mine],rid))
        self.assertIsNone(board.pickup_problem([r,c,sub,p,mine],self.pick(5,'b-session','claude@host-b',0)))
        # a release names one pickup: a pickup written after it holds again (the holder's own included)
        again=self.pick(6,'a-session','claude@host-a',0)
        self.assertEqual(board.live_pickup([r,c,sub,p,mine,again],rid)['event_id'],again['event_id'])
    def test_release_must_name_the_current_pickup(self):
        r,c,sub=chain()
        p=self.pick(3,'a-session','claude@host-a',5)
        stale=self.rel(4,'20990101T000000Z-claude-ffffff','self','a-session','claude@host-a')
        self.assertIn('今この依頼を持つ印でない',self.why([r,c,sub,p],[r,c,sub,p],stale))
        odd=self.rel(4,p['event_id'],'whatever','a-session','claude@host-a')
        self.assertIn('release-basis',self.why([r,c,sub,p],[r,c,sub,p],odd))
    def test_ended_release_only_on_the_holders_machine(self):
        r,c,sub=chain(); same=[r,c,sub]
        p=self.pick(3,self.HOLDER,'claude@host-a',45)
        here=self.rel(4,p['event_id'],'ended','board-janitor','claude@host-a')
        there=self.rel(4,p['event_id'],'ended','board-janitor','claude@host-b')
        with self.states({self.HOLDER[:8]:'ended'}):
            self.assertIsNone(board.pickup_release_problem(same+[p],same+[p],here))
            self.assertIn('その機械だけ',self.why(same+[p],same+[p],there))
        # a role post names its window in the session name: read the same way
        role=self.pick(3,'role-example-desk','claude@host-a',45); role['actor']['task']=self.HOLDER[:8]+' (opus)'
        with self.states({self.HOLDER[:8]:'ended'}):
            rel=self.rel(4,role['event_id'],'ended','board-janitor','claude@host-a')
            self.assertIsNone(board.pickup_release_problem(same+[role],same+[role],rel))
    def test_live_or_unknown_window_keeps_its_pickup(self):
        # 生きている窓の印を奪わない: the holder's machine reads it live, or cannot tell (unknown) = no release
        r,c,sub=chain(); same=[r,c,sub]
        p=self.pick(3,self.HOLDER,'claude@host-a',45)
        here=self.rel(4,p['event_id'],'ended','board-janitor','claude@host-a')
        for st in ('live','unknown'):
            with self.states({self.HOLDER[:8]:st}):
                self.assertIn('終わったと確かめられない',self.why(same+[p],same+[p],here))
                self.assertEqual(board.live_pickup(same+[p],r['request_id'])['event_id'],p['event_id'])
        # a recent post under that window's name (its background job still writing) waits SESSION_ENDED_QUIET_S
        fresh=self.pick(3,self.HOLDER,'claude@host-a',10)
        with self.states({self.HOLDER[:8]:'ended'}):
            rel=self.rel(4,fresh['event_id'],'ended','board-janitor','claude@host-a')
            self.assertIn('分たってから',self.why(same+[fresh],same+[fresh],rel))
    def test_owner_words_take_over_a_window_this_machine_cannot_see(self):
        from unittest import mock
        r,c,sub=chain(); same=[r,c,sub]
        p=self.pick(3,self.HOLDER,'claude@host-a',20)
        quote='前の窓はもう閉じている'
        take=self.rel(4,p['event_id'],'owner','desk-session','claude@host-b','owner-quote: '+quote)
        short=self.rel(4,p['event_id'],'owner','desk-session','claude@host-b','owner-quote: はい')
        with self.states({}), mock.patch.object(board,'owner_quote_found',return_value=True) as found:
            self.assertIsNone(board.pickup_release_problem(same+[p],same+[p],take))
            self.assertTrue(found.called)                       # the words were checked at all
            self.assertEqual(found.call_args[0][1],quote)
            self.assertIn('短い',self.why(same+[p],same+[p],short))
        with self.states({}), mock.patch.object(board,'owner_quote_found',return_value=False):
            self.assertIn('確かめられない',self.why(same+[p],same+[p],take))
        with self.states({self.HOLDER[:8]:'live'}), mock.patch.object(board,'owner_quote_found',return_value=True):
            self.assertIn('生きている',self.why(same+[p],same+[p],take))
    def test_closed_window_case_passes_after_release(self):
        # The measured case: a coordinator window on host-a picked up a submission and stopped; the review desk on
        # host-b was refused until the two hours ran out. With host-a's release, the desk's pickup goes through.
        r,c,sub=chain(); same=[r,c,sub]
        p=self.pick(3,self.HOLDER,'claude@host-a',40)
        desk=self.pick(5,'role-example-desk','claude@host-b',0); desk['actor']['task']='89abcdef (opus)'
        self.assertIn('引き受け済み',self.why_pickup(same+[p],desk))
        here=self.rel(4,p['event_id'],'ended','board-janitor','claude@host-a')
        with self.states({self.HOLDER[:8]:'ended'}):
            self.assertIsNone(board.pickup_release_problem(same+[p],same+[p],here))
        self.assertIsNone(board.pickup_problem(same+[p,here],desk))
    def test_ended_poster(self):
        import argparse, os
        from unittest import mock
        def ns(session, name=None): return argparse.Namespace(agent='claude',session=session,session_name=name)
        env={k:v for k,v in os.environ.items() if k!='CLAUDE_CODE_SESSION_ID'}
        with mock.patch.dict(os.environ,env,clear=True), self.states({self.HOLDER[:8]:'ended','89abcdef':'live'}):
            self.assertEqual(board.ended_poster(ns(self.HOLDER)),self.HOLDER)
            self.assertEqual(board.ended_poster(ns('role-example-desk',self.HOLDER[:8]+' (opus)')),self.HOLDER[:8])
            self.assertEqual(board.ended_poster(ns('89abcdef-0000-4000-8000-000000000001')),'')
            self.assertEqual(board.ended_poster(argparse.Namespace(agent='codex',session=self.HOLDER,session_name=None)),'')
        with mock.patch.dict(os.environ,dict(env,CLAUDE_CODE_SESSION_ID=self.HOLDER),clear=True), self.states({self.HOLDER[:8]:'ended'}):
            self.assertEqual(board.ended_poster(ns('role-example-desk','worker')),self.HOLDER)   # a background job of the ended window

class PickupReleaseCLI(unittest.TestCase):
    """release-ended, pickup --release / --takeover and the ended-window refusal, through the CLI on a pushed board
    with a fixture session registry (CLAUDE_SESSIONS_DIR / CLAUDE_PROJECTS_DIR, as in SessionState)."""
    ENDED='4567cdef-0000-4000-8000-000000000002'; LIVE='0123abcd-0000-4000-8000-000000000001'
    def setUp(self):
        import os, sys, time
        lib=os.environ.get(board.SESSION_MODEL_LIB_ENV) or board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py'
        if not Path(lib).is_file():
            self.skipTest('layer-1 session_model.py not installed')
        self.sys=sys
        self.tmp=tempfile.TemporaryDirectory(prefix='board-release-'); base=Path(self.tmp.name)
        self.root=base/'board'; remote=base/'remote.git'
        subprocess.run(['git','init','--bare','-q','-b','main',str(remote)],check=True)
        subprocess.run(['git','init','-q','-b','main',str(self.root)],check=True)
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(self.root,'config',k,v)
        (self.root/'board.json').write_text(json.dumps({'board_format':1,'audience':'owner','encryption':'none'}))
        board.run(self.root,'add','board.json'); board.run(self.root,'commit','-q','-m','init')
        board.run(self.root,'remote','add','origin',str(remote)); board.run(self.root,'push','-q','-u','origin','main')
        reg=base/'reg'; (reg/'sessions').mkdir(parents=True); (reg/'projects'/'-w-p').mkdir(parents=True)
        (reg/'sessions'/'1.json').write_text(json.dumps({'pid':os.getpid(),'sessionId':self.LIVE,'cwd':'/w/p'}))
        for sid in (self.LIVE,self.ENDED): (reg/'projects'/'-w-p'/f'{sid}.jsonl').write_text('{}\n')
        os.utime(reg/'projects'/'-w-p'/f'{self.ENDED}.jsonl',(time.time()-7200,time.time()-7200))
        keys=('CLAUDE_SESSIONS_DIR','CLAUDE_PROJECTS_DIR','AGENT_BOARD_CACHE_DIR','CLAUDE_CODE_SESSION_ID',board.REQUESTER_TRANSCRIPT_ENV)
        self.saved={k:os.environ.get(k) for k in keys}
        os.environ.update(CLAUDE_SESSIONS_DIR=str(reg/'sessions'),CLAUDE_PROJECTS_DIR=str(reg/'projects'),AGENT_BOARD_CACHE_DIR=str(base/'cache'))
        for k in ('CLAUDE_CODE_SESSION_ID',board.REQUESTER_TRANSCRIPT_ENV): os.environ.pop(k,None)
        self.base=base
        r,c,sub=chain(); self.rid=r['request_id']
        for e in (r,c,sub): board.post(self.root,e)
    def tearDown(self):
        import os
        for k,v in self.saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        self.tmp.cleanup()
    def pick(self, seq, session, minutes_ago, instance='claude@host-a'):
        e=event('note',seq,agent='claude'); e['actor'].update(session_id=session,instance=instance,task='coordinator')
        e['summary']=f'{board.PICKUP} 受け持つ'; e['created_at']=board.view.iso_z(NOW-dt.timedelta(minutes=minutes_ago))
        board.post(self.root,e); return e
    def cli(self, *args, env=None):
        import os
        return subprocess.run([self.sys.executable,str(board.ENGINE/'board.py'),*args,'--root',str(self.root)],
                              capture_output=True,text=True,env=dict(os.environ,**(env or {})))
    def held(self):
        with board.snapshot(self.root,fresh=True) as snap:
            return board.live_pickup(board.read(snap),self.rid)
    def log(self):
        p=self.root/'.local'/board.RELEASE_ENDED_LOG
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []
    def test_release_ended_records_first_then_writes_and_spares_live_windows(self):
        dead=self.pick(3,self.ENDED,45)
        out=self.cli('release-ended','--instance','claude@host-a')
        self.assertEqual(out.returncode,0,out.stderr); self.assertIn('記録だけ',out.stdout)
        self.assertEqual((self.held() or {}).get('event_id'),dead['event_id'])                       # nothing posted yet
        self.assertEqual([x.get('action') for x in self.log() if 'pickup' in x],['record-only'])
        later=board.view.iso_z(NOW+dt.timedelta(days=3))
        self.assertIn('記録だけ',self.cli('release-ended','--instance','claude@host-a','--write-after',later).stdout)
        self.assertEqual((self.held() or {}).get('event_id'),dead['event_id'])
        other=self.cli('release-ended','--instance','claude@host-b','--write-after','2000-01-01T00:00:00Z')
        self.assertIn('候補 0 件',other.stdout); self.assertEqual((self.held() or {}).get('event_id'),dead['event_id'])   # another machine never releases it
        done=self.cli('release-ended','--instance','claude@host-a','--write-after','2000-01-01T00:00:00Z')
        self.assertEqual(done.returncode,0,done.stderr); self.assertIn('released',done.stdout)
        self.assertIsNone(self.held())
        # a live window's pickup is left alone by the same run
        live=self.pick(9,self.LIVE,45)
        again=self.cli('release-ended','--instance','claude@host-a','--write-after','2000-01-01T00:00:00Z')
        self.assertIn('候補 0 件',again.stdout); self.assertEqual((self.held() or {}).get('event_id'),live['event_id'])
    def test_pickup_release_and_takeover(self):
        self.pick(3,'a-session',5,instance='claude@host-b')
        refused=self.cli('pickup','--agent','claude','--session','b-session','--request',self.rid,'--release')
        self.assertEqual(refused.returncode,2); self.assertIn('自分の印でない',refused.stdout)
        ok=self.cli('pickup','--agent','claude','--session','a-session','--request',self.rid,'--release','--summary','渡した')
        self.assertEqual(ok.returncode,0,ok.stdout+ok.stderr); self.assertIsNone(self.held())
        far=self.pick(5,'cafe0000-0000-4000-8000-00000000000f',5,instance='claude@host-z')   # a window on a machine this one cannot see
        nope=self.cli('pickup','--agent','claude','--session','c-session','--request',self.rid)
        self.assertEqual(nope.returncode,2); self.assertIn('引き受け済み',nope.stdout)
        nowords=self.cli('pickup','--agent','claude','--session','c-session','--request',self.rid,'--takeover',far['event_id'])
        self.assertNotEqual(nowords.returncode,0)
        tr=self.base/'owner.jsonl'
        tr.write_text(json.dumps({'type':'user','message':{'role':'user','content':'前の窓もう閉じてるのでこっちで受けて'},'timestamp':board.view.iso_z(NOW)})+'\n')
        wrong=self.cli('pickup','--agent','claude','--session','c-session','--request',self.rid,'--takeover',far['event_id'],
                       '--owner-quote','言っていない別の文です',env={board.REQUESTER_TRANSCRIPT_ENV:str(tr)})
        self.assertEqual(wrong.returncode,2); self.assertIn('確かめられない',wrong.stdout)
        took=self.cli('pickup','--agent','claude','--session','c-session','--request',self.rid,'--takeover',far['event_id'],
                      '--owner-quote','前の窓もう閉じてる',env={board.REQUESTER_TRANSCRIPT_ENV:str(tr)})
        self.assertEqual(took.returncode,0,took.stdout+took.stderr)
        self.assertEqual(((self.held() or {}).get('actor') or {}).get('session_id'),'c-session')
    def test_ended_window_cannot_write_new_marks(self):
        env={'CLAUDE_CODE_SESSION_ID':self.ENDED}
        p=self.cli('pickup','--agent','claude','--session',self.ENDED,'--request',self.rid,env=env)
        self.assertEqual(p.returncode,2); self.assertIn('終わった窓の名前では印を書かない',p.stdout)
        self.assertIsNone(self.held())
        c=self.cli('claim','--agent','claude','--session','role-example-w','--session-name',self.ENDED[:8]+' (opus)','--request',self.rid,
                   '--source',str(self.root),'--policy','ordinary',env=env)
        self.assertEqual(c.returncode,2); self.assertIn('終わった窓の名前では claim を書かない',c.stderr)
        ok=self.cli('pickup','--agent','claude','--session',self.LIVE,'--request',self.rid,env={'CLAUDE_CODE_SESSION_ID':self.LIVE})
        self.assertEqual(ok.returncode,0,ok.stdout+ok.stderr)

class RequestSession(unittest.TestCase):
    """CONTRACT.md#request-session: a request's 8-hex --session becomes this window's full id, another window's head
    is refused, and everything else is left as given."""
    WIN='bbbbbbbb-1111-2222-3333-444444444444'
    def ns(self, session, agent='claude'):
        import argparse
        return argparse.Namespace(agent=agent,session=session,command='request')
    def test_forms(self):
        import os
        from unittest import mock
        with mock.patch.dict(os.environ,{'CLAUDE_CODE_SESSION_ID':self.WIN}):
            self.assertEqual(board.request_session(self.ns('bbbbbbbb')),self.WIN)          # this window's head = its full id
            with self.assertRaises(ValueError) as cm: board.request_session(self.ns('cccccccc'))
            self.assertIn('別の窓',str(cm.exception))                                        # another window's head
            self.assertEqual(board.request_session(self.ns(self.WIN)),self.WIN)
            self.assertEqual(board.request_session(self.ns('role-example-desk')),'role-example-desk')
            self.assertEqual(board.request_session(self.ns('cccccccc',agent='codex')),'cccccccc')
        env={k:v for k,v in os.environ.items() if k!='CLAUDE_CODE_SESSION_ID'}
        with mock.patch.dict(os.environ,env,clear=True):
            self.assertEqual(board.request_session(self.ns('cccccccc')),'cccccccc')      # an unattended run: left as given
    def test_cli_refuses_another_windows_head(self):
        import os, sys
        with tempfile.TemporaryDirectory() as td:
            p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'request','--root',td,'--agent','claude','--session','cccccccc',
                              '--project','example','--thread','t','--to','claude','--to-session','role-x','--acceptance','x','--summary','s'],
                             capture_output=True,text=True,env=dict(os.environ,CLAUDE_CODE_SESSION_ID=self.WIN))
        self.assertEqual(p.returncode,2,p.stdout+p.stderr); self.assertIn('別の窓',p.stderr)   # before anything is read or posted
    def test_native8_reads_exactly_eight_hex(self):
        self.assertEqual(board._native8({'session_id':'cccccccc','task':'workflow'}),'cccccccc')
        for sid in ('cccccccz','cccccccc0','ccccccc','role-cccccccc'):
            self.assertEqual(board._native8({'session_id':sid,'task':'workflow'}),'',sid)

class SessionState(unittest.TestCase):
    def test_states(self):
        import os, time
        if not (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py').is_file():
            self.skipTest('layer-1 session_model.py not installed')
        td=tempfile.TemporaryDirectory(); root=Path(td.name)
        (root/'sessions').mkdir(); (root/'projects'/'-w-p').mkdir(parents=True)
        live='0123abcd-0000-4000-8000-000000000001'; old='4567cdef-0000-4000-8000-000000000002'; fresh='89abef01-0000-4000-8000-000000000003'
        (root/'sessions'/'1.json').write_text(json.dumps({'pid':os.getpid(),'sessionId':live,'cwd':'/w/p'}))
        for sid in (live,old,fresh): (root/'projects'/'-w-p'/f'{sid}.jsonl').write_text('{}\n')
        os.utime(root/'projects'/'-w-p'/f'{old}.jsonl',(time.time()-7200,time.time()-7200))
        saved={k:os.environ.get(k) for k in ('CLAUDE_SESSIONS_DIR','CLAUDE_PROJECTS_DIR')}
        os.environ['CLAUDE_SESSIONS_DIR']=str(root/'sessions'); os.environ['CLAUDE_PROJECTS_DIR']=str(root/'projects')
        try:
            self.assertEqual(board.session_state('claude',live),'live')
            self.assertEqual(board.session_state('claude',old),'ended')
            self.assertEqual(board.session_state('claude',old[:8]),'ended')                     # an 8-character address
            self.assertEqual(board.session_state('claude',fresh),'unknown')                     # just quiet: an app restart is not an end
            self.assertEqual(board.session_state('claude','ffffffff-0000-4000-8000-000000000009'),'unknown')   # no transcript here = another machine's
            self.assertEqual(board.session_state('claude','role-p-x'),'unknown')
            self.assertEqual(board.session_state('codex',old),'unknown')
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()

class Note(unittest.TestCase):
    def test_note_is_inert_in_request_thread(self):
        r,c,sub=chain(); n=event('note',5,agent='codex')
        w=reduce_workflow([r,c,n],NOW+dt.timedelta(seconds=30))
        self.assertEqual(w['errors'],[]); self.assertEqual(w['status'],'working'); self.assertIn(n['event_id'],w['accepted_ids'])
        w2=reduce_workflow([r,c,sub,n],NOW+dt.timedelta(seconds=30)); self.assertEqual(w2['status'],'submitted')
    def test_note_only_thread_is_open_not_invalid(self):
        n=event('note',0,agent='codex',thread='2026-09-07-status'); n['request_id']=n['event_id']
        self.assertEqual(errors(n,SCHEMA),[])
        w=reduce_workflow([n],NOW); self.assertEqual(w['errors'],[]); self.assertIsNone(w['request'])
        threads=board.view.derive([n],NOW); t=threads[('example','2026-09-07-status')]
        self.assertNotIn('workflow',t); self.assertFalse(t['closed']); self.assertEqual(t['live'],[n])
        self.assertNotIn('要確認',board.view.render(threads,[],surface=False,project=None,now=NOW,locked=False))
    def test_note_joins_legacy_status_thread_without_invalidating_it(self):
        legacy,_=board.view.build_template(kind='update',project='example',thread='2026-09-07-legacy',task='t',agent='codex',repo='o/example',restricted=False,lease_hours=12,summary='legacy status',now=NOW)
        n=event('note',1,agent='claude',thread='2026-09-07-legacy'); n['request_id']=n['event_id']
        w=reduce_workflow([legacy,n],NOW+dt.timedelta(seconds=5)); self.assertEqual(w['errors'],[]); self.assertIsNone(w['request'])
        t=board.view.derive([legacy,n],NOW+dt.timedelta(seconds=5))[('example','2026-09-07-legacy')]
        self.assertNotIn('workflow',t); self.assertEqual(len(t['live']),2)
        # but a legacy 'done' still cannot close a v2 request
        r,c,sub=chain(); done,_=board.view.build_template(kind='done',project='example',thread='2026-09-06-example',task='t',agent='codex',repo='o/example',restricted=False,lease_hours=12,summary='done',now=NOW+dt.timedelta(seconds=9))
        w2=reduce_workflow([r,c,sub,done],NOW+dt.timedelta(seconds=30)); self.assertEqual(w2['status'],'submitted'); self.assertTrue(w2['errors'])
    def _notes_state(self, events):
        r=events[0]
        return board.view.derive(events,NOW+dt.timedelta(seconds=60))['example',r['thread_id']]
    def test_notes_after_the_request_reach_inbox_show_and_json(self):
        # A requester's note that adds an item after the claim reaches the worker's inbox and show (measured: neither
        # printed it and the worker read events/ by hand); engine marks (pickup, touch) are a count, and nothing moves.
        r,c,_=chain()
        added=event('note',2,agent='claude'); added['summary']='Add one item: check the second domain condition.'
        pick=event('note',3,agent='codex'); pick['summary']='引き受けた: 検収する'
        touch=event('note',4,agent='codex'); touch['summary']='触る: example/x.py'; touch['touches']=['example/x.py']
        t=self._notes_state([r,c,added,pick,touch]); w=t['workflow']
        self.assertEqual(w['status'],'working')
        inbox='\n'.join(board.view.handoff_lines(w)); show='\n'.join(board.view.handoff_lines(w,notes='all'))
        for text in (inbox,show):
            self.assertIn(added['summary'],text); self.assertIn(added['event_id'],text)
            self.assertNotIn('引き受けた: 検収する',text); self.assertIn('道具の印の note 2 本',text)
        rendered=board.view.render({('example',r['thread_id']):t},[],surface=True,project=None,now=NOW,locked=False)
        self.assertIn(added['summary'],rendered)
        row=board.view.workflow_row('example',r['thread_id'],t,reader={'agent':'codex','session_id':'codex-session-001'})
        self.assertEqual([(n['event_id'],n['tool']) for n in row['notes']],[(added['event_id'],False),(pick['event_id'],True),(touch['event_id'],True)])
    def test_inbox_lists_requester_side_and_post_claim_notes_newest_first_up_to_five(self):
        r=event('request',0)
        early=event('note',1,agent='other'); early['actor']['session_id']='other-session-009'; early['summary']='An unrelated remark before the claim.'
        c=event('claim',2)
        req=[]
        for i in range(7):
            n=event('note',3+i,agent='claude'); n['summary']=f'Requester note {i}.'; req.append(n)
        t=self._notes_state([r,early,c,*req]); w=t['workflow']
        inbox=board.view.handoff_lines(w); show=board.view.handoff_lines(w,notes='all')
        listed=[l for l in inbox if l.startswith('    依頼の後の note')]
        self.assertEqual(len(listed),5)
        self.assertIn('Requester note 6.',listed[0]); self.assertIn('Requester note 2.',listed[-1])   # newest first
        self.assertNotIn('An unrelated remark before the claim.','\n'.join(inbox))
        self.assertIn('ほかの note 3 本 = show --request '+r['event_id'],'\n'.join(inbox))
        shown=[l for l in show if l.startswith('    依頼の後の note')]
        self.assertEqual(len(shown),8); self.assertIn('An unrelated remark before the claim.',shown[0])   # all, oldest first
        self.assertFalse([l for l in show if 'ほかの note' in l])
        # a third party's note after the claim is listed too
        late=event('note',20,agent='other'); late['actor']['session_id']='other-session-009'; late['summary']='A late remark.'
        w2=self._notes_state([r,early,c,*req,late])['workflow']
        listed2=[l for l in board.view.handoff_lines(w2) if l.startswith('    依頼の後の note')]
        self.assertIn('A late remark.',listed2[0])
    def test_empty_backticks_in_summary_are_refused(self):
        import argparse
        a=argparse.Namespace(command='note',policy='ordinary',source=Path('/nonexistent/example'),project='example',thread='2026-09-07-x',repo='o/example',
            request=None,summary='thread `` vanished',acceptance=None,agent='claude',session='s1',session_name=None,instance=None,event_id=None,
            reply_to=None,lease_hours=12,reference=[],deliverable=[],to=None,to_session=None,role=None)
        with self.assertRaises(ValueError) as cm: board.event_from(a,[])
        self.assertIn('backticks',str(cm.exception))
    def test_accept_without_reference_is_refused_before_posting(self):
        # The schema needs >= 1 reference on an ordinary accept; without this check the post died with the bare
        # "$.references: too few items" after the summary had been written (measured).
        import argparse
        r,c,sub=chain()
        a=argparse.Namespace(command='accept',policy='ordinary',source=Path('/nonexistent/example'),project=None,thread=None,repo=None,
            request=r['event_id'],summary='checked',acceptance=None,agent='claude',session='claude-session-001',session_name=None,instance=None,
            event_id=None,reply_to=sub['event_id'],lease_hours=12,reference=[],deliverable=[],to=None,to_session=None,role=None)
        with self.assertRaises(ValueError) as cm: board.event_from(a,[r,c,sub])
        self.assertIn('--reference',str(cm.exception))
        a.reference=['results/independent-review.md']
        self.assertEqual(board.event_from(a,[r,c,sub])['references'],['results/independent-review.md'])
    def test_accept_without_reply_to_names_the_latest_submission(self):
        # Without this the post died with the schema's bare "$: missing reply_to" (measured).
        import argparse
        r,c,sub=chain()
        a=argparse.Namespace(command='accept',policy='ordinary',source=Path('/nonexistent/example'),project=None,thread=None,repo=None,
            request=r['event_id'],summary='checked',acceptance=None,agent='claude',session='claude-session-001',session_name=None,instance=None,
            event_id=None,reply_to=None,lease_hours=12,reference=['results/independent-review.md'],deliverable=[],to=None,to_session=None,role=None)
        with self.assertRaises(ValueError) as cm: board.event_from(a,[r,c,sub])
        self.assertIn(f"the latest submission is {sub['event_id']}",str(cm.exception))
        a.reply_to=sub['event_id']
        self.assertEqual(board.event_from(a,[r,c,sub])['reply_to'],sub['event_id'])
    def _review_args(self, kind, r, sub, ack=()):
        import argparse
        return argparse.Namespace(command=kind,policy='ordinary',source=Path('/nonexistent/example'),project=None,thread=None,
            repo=None,request=r['event_id'],summary='checked',acceptance=None,agent='claude',session='claude-session-001',
            session_name=None,instance=None,event_id=None,reply_to=sub['event_id'],lease_hours=12,
            reference=['results/independent-review.md'],deliverable=[],to=None,to_session=None,role=None,ack_newer=list(ack))
    def test_accept_names_every_post_written_after_the_submission(self):
        # CONTRACT.md#accept-ack-newer. Measured: a review desk's note withdrawing its go-ahead was already on the board
        # when the requester accepted; the requester read the thread through a filter that dropped it.
        r,c,sub=chain()
        before=event('note',1,agent='other'); before['actor']['session_id']='other-session-009'; before['summary']='Before the submission.'
        desk=event('note',3,agent='other'); desk['actor']['session_id']='other-session-009'; desk['summary']='Withdraw the go-ahead: line 3 is wrong.'
        mine=event('note',4,agent='claude'); mine['summary']="The reviewer's own note."
        pick=event('note',5,agent='other'); pick['actor']['session_id']='other-session-009'; pick['summary']='引き受けた: 検収する'
        touch=event('note',6,agent='codex'); touch['summary']='触る: example/x.py'; touch['touches']=['example/x.py']
        worker=event('update',7,agent='codex'); worker['summary']='Correction: the second file is results/b.md.'
        evs=[r,before,c,sub,desk,mine,pick,touch,worker]
        for kind in ('accept','revise'):
            with self.assertRaises(ValueError) as cm: board.event_from(self._review_args(kind,r,sub),evs)
            msg=str(cm.exception)
            self.assertIn(desk['event_id'],msg); self.assertIn('Withdraw the go-ahead',msg); self.assertIn(worker['event_id'],msg)
            for e in (before,mine,pick,touch): self.assertNotIn(e['event_id'],msg)
            with self.assertRaises(ValueError) as cm2: board.event_from(self._review_args(kind,r,sub,[desk['event_id']]),evs)
            self.assertIn(worker['event_id'],str(cm2.exception)); self.assertNotIn('not named: '+desk['event_id'],str(cm2.exception))
            ev=board.event_from(self._review_args(kind,r,sub,[desk['event_id'],worker['event_id']]),evs)
            self.assertIn(f"ack-newer: {desk['event_id']} (note, other-session-009): Withdraw the go-ahead",ev['details'])
            self.assertIn(f"ack-newer: {worker['event_id']} (update, codex-session-001)",ev['details'])
            self.assertEqual(errors(ev,SCHEMA),[])
        with self.assertRaises(ValueError) as cm3:
            board.event_from(self._review_args('accept',r,sub,[desk['event_id'],worker['event_id'],before['event_id']]),evs)
        self.assertIn('named but not a post after the submission by someone else: '+before['event_id'],str(cm3.exception))
    def test_accept_with_no_newer_post_needs_no_ack(self):
        r,c,sub=chain()
        mine=event('note',3,agent='claude'); mine['summary']="The reviewer's own note."
        ev=board.event_from(self._review_args('accept',r,sub),[r,c,sub,mine])
        self.assertNotIn('ack-newer',ev.get('details') or '')
        with self.assertRaises(ValueError) as cm: board.event_from(self._review_args('accept',r,sub,['20990101T000000Z-x-000001']),[r,c,sub])
        self.assertIn('leave --ack-newer off',str(cm.exception))
    def test_submit_without_reply_to_names_the_current_claim(self):
        # The worker side of the test above: a bare "$: missing reply_to", then the request id was tried and refused (measured).
        import argparse
        r,c,sub=chain()
        a=argparse.Namespace(command='submit',policy='ordinary',source=Path('/nonexistent/example'),project=None,thread=None,repo=None,
            request=r['event_id'],summary='done',acceptance=None,agent='codex',session='codex-session-001',session_name=None,instance=None,
            event_id=None,reply_to=None,lease_hours=12,reference=[],deliverable=['results/check.md'],to=None,to_session=None,role=None)
        with self.assertRaises(ValueError) as cm: board.event_from(a,[r,c])
        self.assertIn(f"the latest claim is {c['event_id']}",str(cm.exception))
        self.assertIn('not the request',str(cm.exception))
        a.reply_to=c['event_id']
        self.assertEqual(board.event_from(a,[r,c])['reply_to'],c['event_id'])
    def test_non_participant_update_names_the_sessions_to_post_as(self):
        # The bare "not a workflow participant" did not say which --session to use (measured: the requester's own id was refused).
        r,c,sub=chain()
        stray=event('update',3,agent='claude'); stray['actor']['session_id']='claude-stray-session'
        errs=' '.join(str(x) for x in reduce_workflow([r,c,stray],NOW+dt.timedelta(seconds=30))['errors'])
        self.assertIn('--session claude-session-001',errs); self.assertIn('--session codex-session-001',errs)
    def test_actor_task_is_session_name_not_summary(self):
        import argparse
        base=dict(command='note',policy='ordinary',source=Path('/nonexistent/example'),project='example',thread='2026-09-07-x',repo='o/example',
            request=None,summary='a long status summary that must not become the session name',acceptance=None,agent='claude',session='s1',
            instance=None,event_id=None,reply_to=None,lease_hours=12,reference=[],deliverable=[],to=None,to_session=None,role=None)
        ev=board.event_from(argparse.Namespace(session_name=None,**base),[]); self.assertEqual(ev['actor']['task'],'workflow')
        ev=board.event_from(argparse.Namespace(session_name='notation audit (codex)',**base),[]); self.assertEqual(ev['actor']['task'],'notation audit (codex)')
    def test_review_request_needs_a_referee_copy_or_not_blind(self):
        # A deny list in the spec did not stop a header comment of the target that recorded the previous round's
        # verdict (measured): a request that reads like a review names a comment-free copy, or says --not-blind.
        if not board.REVIEW_TARGET_CHECK.is_file():
            self.skipTest(f'companion {board.REVIEW_TARGET_CHECK.name} is not next to this engine (a copy outside the repository; run in a worktree)')
        import argparse
        with tempfile.TemporaryDirectory() as td:
            raw=Path(td)/'note.tex'; raw.write_text('% Blind review: verdict incorrect; see plans/x-results.md\n\\section{A}\n')
            clean=Path(td)/'note-referee.tex'; clean.write_text('\\section{A} %\ntext\n')
            def ns(**kw):
                base=dict(command='request',policy='ordinary',source=Path('/nonexistent/example'),project='example',
                    thread='2026-09-06-target',repo='o/example',request=None,summary='査読: note の盲検 (第 1 段は自分の目で)',
                    acceptance='ok',agent='claude',session='s1',session_name=None,instance=None,event_id=None,reply_to=None,
                    lease_hours=12,reference=['spec.md'],deliverable=[],to='codex',to_session='x-1',role=None,
                    review_target=[],not_blind=False)
                base.update(kw); return argparse.Namespace(**base)
            with self.assertRaises(ValueError) as cm: board.event_from(ns(),[])
            self.assertIn('--review-target',str(cm.exception))
            with self.assertRaises(ValueError) as cm: board.event_from(ns(review_target=[str(raw)]),[])
            self.assertIn('referee copy',str(cm.exception)); self.assertNotIn('incorrect',str(cm.exception))
            ev=board.event_from(ns(review_target=[str(clean)]),[])
            self.assertEqual(ev['references'],['spec.md',str(clean)])
            self.assertEqual(board.event_from(ns(not_blind=True),[])['references'],['spec.md'])
            with self.assertRaises(ValueError): board.event_from(ns(summary='Please review the hook'),[])
            board.event_from(ns(summary='CI を直す'),[])                                    # not a review: no gate
            board.event_from(ns(agent='human',session='discord:1'),[])                     # a person's chat request
            board.event_from(ns(policy='encrypted-metadata-only',project=None,thread='r-0123456789ab',repo=None,
                                summary=None,acceptance=None,reference=[]),[])   # restricted: coarse summary, no gate
            # Namespaces built before the gate existed (other callers, older tests) still post non-review requests
            old=argparse.Namespace(**{k:v for k,v in vars(ns(summary='CI を直す')).items() if k not in ('review_target','not_blind')})
            board.event_from(old,[])
    def test_restricted_note_summary_allowed(self):
        n=event('note',0,agent='codex',thread='r-0123456789ab'); n['request_id']=n['event_id']
        n.update(source_policy='encrypted-metadata-only',summary=COARSE['note'],project={'key':'restricted','repo':None},touches=[],references=[])
        n['actor']['task']='restricted-task'; n.pop('details',None)
        self.assertEqual(errors(n,SCHEMA),[])

class Touches(unittest.TestCase):
    """touch / untouch / touching: the first session to declare a file holds it; the others queue behind it."""
    def tn(self, seq, sid, paths, *, thread='2026-10-03-wrap', hours_ago=0):
        e=event('note',seq,agent='claude',thread=thread); e['request_id']=e['event_id']
        e['actor']['session_id']=sid; e['actor']['task']=sid+' name'; e['touches']=paths
        if hours_ago: e['created_at']=board.view.iso_z(board.view.parse_ts(e['created_at'])-dt.timedelta(hours=hours_ago))
        return e
    def test_overlap_rules(self):
        self.assertTrue(board.touch_overlaps('r/a.md','r/a.md'))
        self.assertTrue(board.touch_overlaps('r/docs','r/docs/a.md'))       # a directory covers its files
        self.assertFalse(board.touch_overlaps('r/doc','r/docs/a.md'))       # a prefix of a name is not a parent
        self.assertFalse(board.touch_overlaps('h:abc','h:abd'))             # hashed paths collide only exactly
    def test_first_declarer_holds_and_queue_moves_on_release(self):
        A,B=('claude','sA'),('claude','sB')
        ev=[self.tn(0,'sA',['r/x.md']),self.tn(1,'sB',['r/x.md','r/y.md'])]
        st=board.touch_state(ev,NOW+dt.timedelta(seconds=30),12)
        self.assertEqual(board.touch_owner(st,'r/x.md')['who'],A)
        self.assertEqual(board.touch_owner(st,'r/y.md')['who'],B)
        lines,blocked=board.touch_verdict(st,B,['r/x.md','r/y.md'])
        self.assertTrue(blocked); self.assertTrue(lines[0].startswith('🔴')); self.assertTrue(lines[1].startswith('🟢'))
        ev.append(self.tn(2,'sA',[board.NONE_TOUCH]))                       # A releases everything
        st=board.touch_state(ev,NOW+dt.timedelta(seconds=30),12)
        self.assertEqual(board.touch_owner(st,'r/x.md')['who'],B)
        self.assertNotIn(A,st)
    def test_restated_set_keeps_since_and_plain_note_is_inert(self):
        ev=[self.tn(0,'sA',['r/x.md']),self.tn(1,'sB',['r/x.md']),self.tn(2,'sA',['r/x.md','r/z.md'])]
        plain=self.tn(3,'sA',[]); ev.append(plain)                           # an ordinary note releases nothing
        st=board.touch_state(ev,NOW+dt.timedelta(seconds=30),12)
        self.assertEqual(board.touch_owner(st,'r/x.md')['who'],('claude','sA'))  # re-stating does not lose the place
    def test_stale_declaration_does_not_hold(self):
        ev=[self.tn(0,'sA',['r/x.md'],hours_ago=13),self.tn(1,'sB',['r/x.md'])]
        st=board.touch_state(ev,NOW+dt.timedelta(seconds=30),12)
        self.assertEqual(board.touch_owner(st,'r/x.md')['who'],('claude','sB'))
    def test_thread_arg_drops_own_project_prefix_and_refuses_other_slashes(self):
        self.assertEqual(board.thread_id_arg('2026-10-03-wrap','example'),'2026-10-03-wrap')
        self.assertEqual(board.thread_id_arg('example/2026-10-03-wrap','example'),'2026-10-03-wrap')   # as the output shows it
        for bad,proj in (('other/2026-10-03-wrap','example'),('example/a/b','example'),('example/2026-10-03-wrap',None)):
            with self.assertRaises(ValueError): board.thread_id_arg(bad,proj)
    def test_thread_filter_narrows_listing_only(self):
        ev=[self.tn(0,'sA',['r/x.md'],thread='2026-10-02-other'),self.tn(1,'sB',['r/y.md'])]
        self.assertEqual(set(board.touch_state(ev,NOW+dt.timedelta(seconds=30),12,thread='2026-10-03-wrap')),{('claude','sB')})
        self.assertEqual(len(board.touch_state(ev,NOW+dt.timedelta(seconds=30),12)),2)
    def test_norm_touch_names_one_file_and_keeps_no_post_off_the_board(self):
        import os
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)/'Claude'; repo=base/'r'; (repo/'secret').mkdir(parents=True); (base/'secrets-config').mkdir()
            subprocess.run(['git','init','-q',str(repo)],check=True)
            (repo/'.gitattributes').write_text('secret/** filter=git-crypt diff=git-crypt\n')
            (repo/'CLAUDE.md').write_text('x'); (base/'CLAUDE.md').symlink_to(repo/'CLAUDE.md')
            saved=os.environ.get('AGENT_BOARD_PATH_BASE'); os.environ['AGENT_BOARD_PATH_BASE']=str(base)
            try:
                self.assertEqual(board.norm_touch('r/a.md'),'r/a.md')
                self.assertEqual(board.norm_touch(str(repo/'a.md')),'r/a.md')
                self.assertEqual(board.norm_touch('CLAUDE.md'),'r/CLAUDE.md')          # the symlink and its target are one file
                h=board.norm_touch('r/secret/plan.md'); self.assertTrue(h.startswith('h:')); self.assertNotIn('plan',h)
                for bad in (str(Path(td)/'Dropbox'/'x.md'),'secrets-config/k.txt'):
                    with self.assertRaises(ValueError): board.norm_touch(bad)
            finally:
                if saved is None: os.environ.pop('AGENT_BOARD_PATH_BASE',None)
                else: os.environ['AGENT_BOARD_PATH_BASE']=saved
    def test_touches_reach_the_event_and_restricted_refuses_them(self):
        import argparse
        base=dict(command='note',source=Path('/nonexistent/example'),thread='2026-10-03-wrap',request=None,summary='触る: r/x.md',
            acceptance=None,agent='claude',session='claude-session-001',session_name='wrap A',instance=None,event_id=None,reply_to=None,lease_hours=12,
            reference=[],deliverable=[],to=None,to_session=None,role=None,touch=['r/x.md','r/x.md'])
        ev=board.event_from(argparse.Namespace(policy='ordinary',project='example',repo='o/example',**base),[])
        self.assertEqual(ev['touches'],['r/x.md']); self.assertEqual(errors(ev,SCHEMA),[])
        with self.assertRaises(ValueError):
            board.event_from(argparse.Namespace(policy='encrypted-metadata-only',project=None,repo=None,**{**base,'summary':None}),[])

class RestrictedArguments(unittest.TestCase):
    """A restricted post says which flag it refuses, and names the flags it accepts but does not write."""
    def test_refusals_name_the_flag(self):
        import argparse
        base=dict(command='request',source=Path('/nonexistent/example'),thread=None,request=None,summary=None,acceptance=None,
            agent='claude',session='claude-session-001',session_name=None,instance=None,event_id=None,reply_to=None,lease_hours=12,
            reference=[],deliverable=[],to='codex',to_session='role-example-work',role=None,touch=None,
            policy='encrypted-metadata-only',project=None,repo=None)
        with self.assertRaisesRegex(ValueError,r'restricted request needs --thread r-<12 hex>'):
            board.event_from(argparse.Namespace(**base),[])
        with self.assertRaisesRegex(ValueError,r'forbid descriptive metadata \(--summary, --deliverable\)'):
            board.event_from(argparse.Namespace(**{**base,'thread':'r-0123456789ab','summary':'x','deliverable':['a.md']}),[])
        for flag,attr,val in (('--summary','summary','x'),('--acceptance','acceptance','x'),('--reference','reference',['r.md']),
                              ('--deliverable','deliverable',['d.md']),('--project','project','example'),('--repo','repo','o/example'),
                              ('--touch','touch',['t.md'])):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError,r'forbid descriptive metadata \('+flag+r'\)'):
                board.event_from(argparse.Namespace(**{**base,'thread':'r-0123456789ab',attr:val}),[])
    def test_dropped_flags_are_named(self):
        import argparse
        def ns(**k): return argparse.Namespace(**{'policy':'encrypted-metadata-only','session_name':None,'stage':None,
            'stage_reason':None,'policy_quote':None,'policy_ref':None,'review_target':[],**k})
        line=board.restricted_dropped_note(ns(session_name='abcd1234 (opus)',stage='policy'))
        self.assertIn('--session-name, --stage',line); self.assertIn('spec の file',line)
        self.assertNotIn('spec の file',board.restricted_dropped_note(ns(session_name='abcd1234 (opus)')))
        self.assertEqual(board.restricted_dropped_note(ns()),'')
        for flag,attr,val in (('--session-name','session_name','x'),('--stage','stage','policy'),('--stage-reason','stage_reason','5: x'),
                              ('--policy-quote','policy_quote','q'),('--policy-ref','policy_ref','p.md'),('--review-target','review_target',['t.tex'])):
            with self.subTest(flag=flag):
                self.assertIn(flag+' を event に書かない',board.restricted_dropped_note(ns(**{attr:val})))
        self.assertEqual(board.restricted_dropped_note(ns(policy='ordinary',session_name='x',stage='policy')),'')

class History(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='board-history-test-')
        self.root = Path(self.tmp.name)
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.root)], check=True)
        for k, v in [('user.name', 'Fixture'), ('user.email', 'fixture@example.invalid')]:
            board.run(self.root, 'config', k, v)
        (self.root / 'board.json').write_text(json.dumps({'board_format': 1, 'audience': 'owner', 'encryption': 'none'}))
        board.run(self.root, 'add', 'board.json')
        board.run(self.root, 'commit', '-q', '-m', 'Initialize fixture')

    def tearDown(self):
        self.tmp.cleanup()

    def test_startup_lists_every_request_once_and_show_opens_the_last(self):
        import sys
        ids=[]
        for n in range(40):
            req=event('request',n,thread=f'example-{n:02}')
            req['request_id']=req['event_id']
            req['summary']='First line\n'+'long title '*55
            req['acceptance']=f'Full completion condition {n}'
            self.add(req,commit=False)
            ids.append(req['event_id'])
        board.run(self.root,'add','events')
        board.run(self.root,'commit','-qm','Add fixture requests')
        remote=self.root/'remote.git'
        subprocess.run(['git','init','-q','--bare',str(remote)],check=True)
        board.run(self.root,'remote','add','origin',str(remote))
        board.run(self.root,'push','-q','origin','main')
        # Only the damaged thread is quarantined; its warning must survive the short display.
        self.add(event('note',51,thread='damaged-example')).write_text('{')
        def start():
            return subprocess.check_output([sys.executable,str(board.ENGINE/'board-session-start.py'),
                '--root',str(self.root),'--no-sync','--plain'],text=True)
        text=start()
        rows=[line for line in text.splitlines() if line.startswith('📨 ')]
        self.assertEqual(len(rows),40)
        for rid,row in zip(ids,rows):
            self.assertEqual(text.count(rid),1)
            for part in (rid,'board=','引受待ち','codex-session-001','引き受ける','First line'):
                self.assertIn(part,row)
            self.assertLess(len(row),300)
        self.assertIn('invalid event file',text)
        self.assertNotIn('Full completion condition',text)
        self.assertEqual(text.count('show --board'),1)
        from unittest.mock import patch
        import os
        with tempfile.TemporaryDirectory() as workspace:
            (Path(workspace)/self.root.name).symlink_to(self.root,target_is_directory=True)
            with patch.dict(os.environ,{'AGENT_BOARD_WORKSPACE':workspace,'AGENT_BOARD_CACHE_DIR':str(self.root/'cache')}):
                detail=subprocess.check_output([sys.executable,str(board.ENGINE/'board.py'),'show','--board',self.root.name,
                    '--agent','codex','--session','codex-session-001','--request',ids[-1],'--sync'],text=True)
        self.assertIn('Full completion condition 39',detail)
        (self.root/'board.json').write_bytes(board.view.GITCRYPT_MAGIC+b'fixture')
        self.assertIn('locked',start())

    def add(self, e, *, commit=True, path=None):
        p = self.root / (path or ('events/' + e['project']['key'] + '/' + e['thread_id'] + '/'
            + board.view.compact(board.view.parse_ts(e['created_at'])) + '--' + e['event_id'] + '.json'))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(e))
        if commit:
            board.run(self.root, 'add', str(p))
            board.run(self.root, 'commit', '-q', '-m', 'Add event')
        return p

    def test_committed_legacy_summary_is_preserved_but_new_posts_stay_strict(self):
        e, _ = board.view.build_template(kind='finding', project='example', thread='legacy-thread',
            task='Fixture', agent='claude', repo=None, restricted=False, lease_hours=12,
            summary='x' * 1224, now=NOW)
        p = self.add(e, commit=False)
        events, invalid = board.view.load_events(self.root)
        self.assertEqual(len(invalid), 1)
        board.run(self.root, 'add', str(p)); board.run(self.root, 'commit', '-q', '-m', 'Add event')
        original = p.read_bytes()
        events, invalid = board.view.load_events(self.root)
        self.assertFalse(invalid)
        self.assertEqual(events[0]['summary'], e['summary'])
        self.assertEqual(len(board.view.history_warnings(events)), 1)
        self.assertEqual(board.view.validate(self.root, events, invalid), [])
        self.assertEqual(p.read_bytes(), original)
        self.assertTrue(errors(e, SCHEMA))
        self.assertIn('1224 characters, at most 1000', errors(e, SCHEMA)[0])  # the refusal names the length and the limit
        self.assertRaises(ValueError, board.post, self.root, e)
        for changed in [dict(e, summary='x' * 4001), dict(e, source_policy='encrypted-metadata-only'),
                        dict(event('request', 0), summary='x' * 1224), dict(e, created_at='bad-time')]:
            self.assertTrue(history_errors(changed, SCHEMA, committed=True)[0])
        payload = board.view.to_json_payload(self.root, board.view.derive(events, NOW), invalid,
            now=NOW, locked=False, warnings=board.view.history_warnings(events))
        self.assertEqual(len(payload['warnings']), 1)
        self.assertFalse(payload['degraded'])
        # The compatibility rule cannot be borrowed by an uncommitted edit.
        p.write_text(json.dumps(dict(e, summary='y' * 1224)))
        self.assertEqual(len(board.view.load_events(self.root)[1]), 1)
        p.unlink()
        events, invalid = board.view.load_events(self.root)
        self.assertEqual(len(invalid), 1)
        self.assertRaises(ValueError, board.view.assert_writable, events, 'example', 'legacy-thread')

    def test_corrupt_record_cannot_disappear_into_a_completed_thread(self):
        r, c, sub = chain()
        for e in (r, c, sub, event('accept', 3, reply=sub)):
            self.add(e)
        bad = event('update', 4); bad['summary'] = 'x' * 1001
        self.add(bad)
        other = event('request', 20, thread='healthy-thread'); other['request_id'] = other['event_id']
        self.add(other)
        events, invalid = board.view.load_events(self.root)
        states = board.view.derive(events, NOW)
        damaged = states['example', r['thread_id']]
        self.assertEqual(damaged['workflow']['status'], 'invalid')
        self.assertFalse(damaged['closed'])
        self.assertIsNone(damaged['workflow']['waiting_on'])
        self.assertEqual(states['example', 'healthy-thread']['workflow']['status'], 'requested')
        self.assertRaises(ValueError, board.view.assert_writable, events, 'example', r['thread_id'])
        board.view.assert_writable(events, 'example', 'healthy-thread')
        self.assertRaisesRegex(ValueError, 'event_id already', board.view.assert_writable,
            events, 'example', 'healthy-thread', bad['event_id'])
        self.assertTrue(board.view.validate(self.root, events, invalid))
        payload = board.view.to_json_payload(self.root, states, invalid, now=NOW, locked=False)
        self.assertTrue(payload['degraded'])
        self.assertEqual(len(payload['invalid']), 1)
        import sys
        result = subprocess.run([sys.executable, str(board.ENGINE / 'board-view.py'),
            '--validate', '--root', str(self.root)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        result = subprocess.run([sys.executable, str(board.ENGINE / 'board.py'),
            'inbox', '--root', str(self.root), '--agent', 'codex', '--session', 'codex-session-001'],
            capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('healthy-thread', result.stdout)
        self.assertIn('invalid event', result.stdout)
        self.assertNotIn('対応待ちはありません', result.stdout)

    def test_bad_paths_duplicates_and_unscoped_corruption(self):
        r = event('request', 0)
        self.add(r)
        # A misplaced but otherwise valid record damages both candidate threads.
        filename = board.view.compact(NOW) + '--' + r['event_id'] + '.json'
        p = self.add(r, path='events/example/other-thread/' + filename)
        events, invalid = board.view.load_events(self.root)
        for tid in [r['thread_id'], 'other-thread']:
            self.assertRaises(ValueError, board.view.assert_writable, events, 'example', tid)
        board.view.assert_writable(events, 'example', 'untouched-thread')
        # Duplicate identifiers cannot silently select one record on replay.
        duplicate = dict(r, thread_id='other-thread')
        p.write_text(json.dumps(duplicate))
        events, invalid = board.view.load_events(self.root)
        self.assertEqual(len(events), 0)
        self.assertEqual(len(invalid), 2)
        orphan = self.root / 'events/orphan.json'; orphan.write_text('{malformed')
        events, invalid = board.view.load_events(self.root)
        self.assertRaisesRegex(ValueError, 'unscoped', board.view.assert_writable,
            events, 'example', 'untouched-thread')

    def test_protocol_error_after_acceptance_does_not_report_completion(self):
        r, c, sub = chain()
        for e in (r, c, sub, event('accept', 3, reply=sub), event('accept', 4, agent='codex', reply=sub)):
            self.add(e)
        events, invalid = board.view.load_events(self.root)
        self.assertFalse(invalid)  # The failure is in the protocol, not the schema.
        state = board.view.derive(events, NOW)['example', r['thread_id']]
        self.assertFalse(state['closed'])
        self.assertEqual(state['workflow']['status'], 'invalid')
        self.assertRaises(ValueError, board.view.assert_writable, events, 'example', r['thread_id'])

    def test_legacy_supersedes_cannot_suppress_another_thread(self):
        e, _ = board.view.build_template(kind='claim', project='example', thread='first-thread',
            task='Fixture', agent='codex', repo=None, restricted=False, lease_hours=12,
            summary='Claim', now=NOW)
        other = dict(e, thread_id='other-thread', kind='update', event_id='20260906T000000Z-codex-aaaaaa',
            supersedes=[e['event_id']])
        self.assertEqual(len(board.view.derive([e, other], NOW)['example', 'first-thread']['active_claims']), 1)

    def test_closed_receipt_is_inspectable_without_reentering_actionable_inbox(self):
        import sys
        r,c,sub=chain(); acc=event('accept',3,reply=sub)
        sub['references']=['commit/result']; acc['summary']='Checked the file and accepted.'
        for e in (r,c,sub,acc): self.add(e)
        def cli(command,*args,session='codex-session-001'):
            return subprocess.run([sys.executable,str(board.ENGINE/'board.py'),command,
                '--root',str(self.root),'--agent','codex','--session',session,'--json',*args],
                capture_output=True,text=True)
        default=cli('inbox'); self.assertEqual(default.returncode,0,default.stderr)
        self.assertEqual(json.loads(default.stdout),[])
        completed=cli('inbox','--include-closed')
        self.assertEqual(completed.returncode,0,completed.stderr)
        rows=json.loads(completed.stdout); self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['review']['summary'],acc['summary'])
        self.assertEqual(rows[0]['submission']['references'],sub['references'])
        self.assertFalse(rows[0]['actionable'])
        self.assertIsNone(rows[0]['reply_to'])
        other=cli('inbox','--include-closed',session='codex-another-session')
        self.assertEqual(json.loads(other.stdout),[])
        shown=cli('show','--request',r['event_id'])
        self.assertEqual(shown.returncode,0,shown.stderr)
        self.assertEqual(json.loads(shown.stdout),rows[0])
        missing=cli('show','--request','absent')
        self.assertNotEqual(missing.returncode,0)
        self.assertFalse(missing.stdout.strip())
        # the thread's name as lists print it (<project>/<thread id>), or the thread id alone when unique
        for name in ('example/'+r['thread_id'], r['thread_id']):
            by_name=cli('show','--request',name)
            self.assertEqual(by_name.returncode,0,by_name.stderr)
            self.assertEqual(json.loads(by_name.stdout),rows[0])
        self.assertNotEqual(cli('show','--request','other/'+r['thread_id']).returncode,0)

    def test_unscoped_corruption_is_not_an_empty_json_inbox(self):
        import sys
        (self.root/'events').mkdir()
        (self.root/'events/orphan.json').write_text('{unreadable')
        for command,args in [('inbox',[]),('show',['--request','unknown'])]:
            result=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),command,
                '--root',str(self.root),'--agent','codex','--session','codex-session-001','--json',*args],
                capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('unscoped',result.stderr)
            self.assertFalse(result.stdout.strip())


class Transport(unittest.TestCase):
    def setUp(self):
        import os
        self.tmp=tempfile.TemporaryDirectory(prefix='board-test-'); self.base=Path(self.tmp.name)
        self.root=self.base/'source'; self.remote=self.base/'remote.git'
        self._cache_saved=os.environ.get('AGENT_BOARD_CACHE_DIR'); os.environ['AGENT_BOARD_CACHE_DIR']=str(self.base/'cache')   # never the user's ~/.cache
        subprocess.run(['git','init','--bare','-q',str(self.remote)],check=True)
        subprocess.run(['git','init','-q','-b','main',str(self.root)],check=True)
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(self.root,'config',k,v)
        subprocess.run(['git-crypt','init'],cwd=self.root,capture_output=True,check=True)
        (self.root/'.gitattributes').write_text('* filter=git-crypt diff=git-crypt\n/.gitattributes !filter !diff\n')
        (self.root/'board.json').write_text(json.dumps({'board_format':1,'audience':'owner','encryption':'git-crypt'}))
        board.run(self.root,'add','.gitattributes','board.json'); board.run(self.root,'commit','-q','-m','Initialize fixture')
        board.run(self.root,'remote','add','origin',str(self.remote)); board.run(self.root,'push','-u','origin','main')
    def tearDown(self):
        import os
        self.tmp.cleanup()
        if self._cache_saved is None: os.environ.pop('AGENT_BOARD_CACHE_DIR',None)
        else: os.environ['AGENT_BOARD_CACHE_DIR']=self._cache_saved

    def test_requester_can_find_an_unlanded_claim_then_verify_its_retry(self):
        import sys
        source=self.base/'example'
        subprocess.run(['git','init','-q',str(source)],check=True)

        def cli(op, session, *args):
            return subprocess.run([sys.executable,str(board.ENGINE/'board.py'),op,
                                   '--root',str(self.root),'--agent','codex','--session',session,*args],
                                  capture_output=True,text=True)

        def event_id(result):
            return next(line.split('=',1)[1] for line in result.stdout.splitlines() if line.startswith('event_id='))

        def show(session, *args):
            result=cli('show',session,'--request',request,'--json',*args)
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)

        posting=['--source',str(source),'--project','example','--policy','ordinary']
        request_post=cli('request','fixture-requester',*posting,'--thread','2026-01-01-delivery',
                         '--to','codex','--to-session','fixture-worker',
                         '--reviewer','fixture-reviewer',
                         '--summary','Fixture delivery','--acceptance','Fixture result')
        self.assertEqual(request_post.returncode,0,request_post.stderr)
        request=event_id(request_post)
        board.run(self.root,'pull','--ff-only','--quiet')
        hook=self.remote/'hooks'/'pre-receive'
        hook.write_text('#!/bin/sh\nprintf "fixture rejects this push\\n" >&2\nexit 1\n')
        hook.chmod(0o700)
        failed=cli('claim','fixture-worker',*posting,'--request',request,
                   '--summary','Delivery diagnostic fixture')
        self.assertNotEqual(failed.returncode,0)
        claim=event_id(failed)
        self.assertIn('delivery=pending',failed.stdout)
        self.assertNotIn('posted '+claim,failed.stdout)
        self.assertIn('fixture rejects this push',failed.stderr)
        row=show('fixture-requester','--sync')
        self.assertEqual(row['status'],'requested')
        self.assertEqual(row['pending_delivery'],[{'event_id':claim,'kind':'claim'}])
        self.assertEqual(show('fixture-reviewer','--sync')['pending_delivery'],row['pending_delivery'])
        self.assertNotIn('Delivery diagnostic fixture',json.dumps(row))
        self.assertNotIn('pending_delivery',show('unrelated-viewer','--sync'))
        self.assertNotIn('pending_delivery',show('fixture-requester'))

        hook.unlink()
        retry=cli('retry','fixture-worker',*posting,'--event-id',claim)
        self.assertEqual(retry.returncode,0,retry.stderr)
        self.assertIn('posted '+claim,retry.stdout)
        row=show('fixture-requester','--sync')
        self.assertEqual((row['status'],row['reply_to']),('working',claim))
        self.assertNotIn('pending_delivery',row)
        submitted=cli('submit','fixture-worker',*posting,'--request',request,'--reply-to',claim,
                      '--summary','Fixture result ready','--deliverable','result.md')
        self.assertEqual(submitted.returncode,0,submitted.stderr)
        row=show('fixture-requester','--sync')
        self.assertEqual((row['status'],row['submission']['event_id']),('submitted',event_id(submitted)))

    def test_encrypted_roundtrip_and_unchanged_caller_index(self):
        (self.root/'unrelated.txt').write_text('Other agent work'); board.run(self.root,'add','unrelated.txt')
        before=board.run(self.root,'diff','--cached','--raw').stdout
        r,c,sub=chain(); acc=event('accept',3,reply=sub)
        for e in [r,c,sub,acc]: board.post(self.root,e)
        self.assertEqual(before,board.run(self.root,'diff','--cached','--raw').stdout)
        self.assertEqual(board.post(self.root,acc),acc['event_id']) # idempotent replay
        with board.snapshot(self.root) as snap:
            es=board.read(snap); self.assertEqual(len(es),4)
            self.assertEqual(reduce_workflow(es,NOW+dt.timedelta(seconds=30))['status'],'accepted')
            board.run(self.root,'fetch','-q','origin','main')
            for e in es:
                blob=board.run(self.root,'cat-file','blob','origin/main:'+str(e['_path'].relative_to(snap))).stdout
                self.assertTrue(blob.startswith(board.view.GITCRYPT_MAGIC))
    def test_concurrent_claim_loser_revalidates(self):
        r,c,_=chain(); board.post(self.root,r)
        competitor=event('claim',2); competitor['actor']['instance']='codex@fixture/competitor'
        def race(attempt):
            if attempt==0: board.post(self.root,competitor)
        with self.assertRaisesRegex(ValueError,'live claim'):
            board.post(self.root,c,before_push=race)
        with board.snapshot(self.root) as snap:
            self.assertEqual(len(board.read(snap)),2)
    def _pickup_note(self, session, seq):
        e=event('note',seq,agent='claude'); e['actor']['session_id']=session
        e['summary']=f'{board.PICKUP} 検収する'
        return e
    def test_concurrent_pickup_one_lands(self):
        # two coordinating sessions (two machines) pick up the same submitted request at once: the push decides
        r,c,sub=chain()
        for e in (r,c,sub): board.post(self.root,e)
        first=self._pickup_note('claude-host-a',3); second=self._pickup_note('claude-host-b',4)
        def race(attempt):
            if attempt==0: board.post(self.root,first)
        with self.assertRaisesRegex(board.PickupTaken,'引き受け済み'):
            board.post(self.root,second,before_push=race)
        with board.snapshot(self.root,fresh=True) as snap:
            es=board.read(snap); self.assertEqual(len(es),4)
            self.assertEqual(board.live_pickup(es,r['request_id'])['actor']['session_id'],'claude-host-a')
        # the same session may post again; another may not, until the request moves on
        board.post(self.root,self._pickup_note('claude-host-a',5))
        with self.assertRaises(board.PickupTaken): board.post(self.root,self._pickup_note('claude-host-b',6))
        acc=event('accept',7,reply=sub); board.post(self.root,acc)
        with self.assertRaisesRegex(board.PickupTaken,'引き受けられない'): board.post(self.root,self._pickup_note('claude-host-b',8))
    def test_cli_restricted_roundtrip_and_retry(self):
        import sys
        script=board.ENGINE/'board.py'
        errs=[]
        def cli(kind, agent, *args):
            cmd=[sys.executable,str(script),kind,'--root',str(self.root),'--agent',agent,'--session',agent+'-cli-session']
            if kind!='inbox': cmd += ['--instance',agent+'@fixture/cli','--source',str(self.root),'--policy','encrypted-metadata-only']
            p=subprocess.run(cmd+list(args),capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            errs.append(p.stderr)
            return p.stdout
        def eid(output): return next(l.split('=',1)[1] for l in output.splitlines() if l.startswith('event_id='))
        req=eid(cli('request','claude','--thread','r-a1b2c3d4e5f6','--to','codex','--to-session','codex-cli-session'))
        self.assertNotIn('event に書かない',errs[-1])   # nothing dropped, nothing said
        self.assertIn('codex / codex-cli-session 対応待ち',cli('inbox','codex','--sync'))
        claim=eid(cli('claim','codex','--request',req,'--session-name','abcd1234 (fixture)'))
        self.assertIn('--session-name を event に書かない',errs[-1])   # the post itself says what it dropped
        note=eid(cli('note','claude','--request',req))
        sub=eid(cli('submit','codex','--request',req,'--reply-to',claim,'--ack-newer',note))
        self.assertIn('確認待ち',cli('inbox','claude','--sync'))
        correction=eid(cli('note','codex','--request',req))
        accept=eid(cli('accept','claude','--request',req,'--reply-to',sub,'--ack-newer',correction))
        # Already delivered records from an older outbox need no local acknowledgment metadata.
        (board.outbox_dir(self.root)/(accept+'.ack')).unlink()
        cli('retry','claude','--event-id',accept)
        self.assertIn('対応待ちはありません',cli('inbox','claude','--sync'))
        with board.snapshot(self.root) as root:
            records=board.read(root)
            self.assertEqual(len(records),6)
            self.assertFalse(any('details' in e for e in records))

    def test_correction_winning_the_push_race_requires_a_new_review(self):
        r,c,sub=chain()
        for item in (r,c,sub):
            board.post(self.root,item)
        note=event('note',4,agent='other')
        note['created_at']=sub['created_at']
        review=event('accept',5,reply=sub)
        def correction_first(attempt):
            if attempt==0:
                board.post(self.root,note)
        with self.assertRaisesRegex(ValueError,note['event_id']):
            board.post(self.root,review,before_push=correction_first)
        with board.snapshot(self.root,fresh=True) as snap:
            self.assertEqual(board.reduce_workflow(board.read(snap),NOW)['status'],'submitted')
        args=Note()._review_args('accept',r,sub,[note['event_id']])
        receipt={}
        checked=board.event_from(args,[r,c,sub,note],ack_receipt=receipt)
        board.post(self.root,checked,ack_receipt=receipt)
        self.assertEqual(board.post(self.root,checked),checked['event_id'])

    def test_retry_rechecks_the_saved_acknowledgments(self):
        import sys
        source=self.base/'example'
        subprocess.run(['git','init','-q',str(source)],check=True)
        r,c,_=chain()
        for e in (r,c): board.post(self.root,e)
        note=event('note',2,agent='claude')
        board.post(self.root,note)
        def cli(op,*args):
            return subprocess.run([sys.executable,str(board.ENGINE/'board.py'),op,'--root',str(self.root),
                '--agent','codex','--session','codex-session-001','--policy','ordinary','--source',str(source),
                '--project','example',*args],capture_output=True,text=True)
        hook=self.remote/'hooks'/'pre-receive'
        hook.write_text('#!/bin/sh\nexit 1\n'); hook.chmod(0o700)
        args=('--request',r['event_id'],'--reply-to',c['event_id'],'--summary','fixture result',
              '--deliverable','example/result.md','--ack-newer',note['event_id'])
        failed=cli('submit',*args)
        self.assertNotEqual(failed.returncode,0)
        saved=next(line.split('=',1)[1] for line in failed.stdout.splitlines() if line.startswith('event_id='))
        hook.unlink()
        # Absence of the new sidecar in an old pending outbox never implies that a note was read.
        proof=board.outbox_dir(self.root)/(saved+'.ack')
        contents=proof.read_bytes()
        proof.unlink()
        legacy=cli('retry','--event-id',saved)
        self.assertNotEqual(legacy.returncode,0)
        self.assertIn(note['event_id'],legacy.stderr)
        proof.write_bytes(contents)
        correction=event('note',3,agent='claude'); board.post(self.root,correction)
        stale=cli('retry','--event-id',saved)
        self.assertNotEqual(stale.returncode,0)
        self.assertIn(correction['event_id'],stale.stderr)
        self.assertNotIn('not named: '+note['event_id'],stale.stderr)
        changed=cli('retry','--event-id',saved,'--ack-newer',correction['event_id'])
        self.assertNotEqual(changed.returncode,0)
        self.assertIn('retry uses the saved acknowledgments',changed.stderr)
        hook.write_text('#!/bin/sh\nexit 1\n'); hook.chmod(0o700)
        checked=cli('submit',*args,'--ack-newer',correction['event_id'])
        self.assertNotEqual(checked.returncode,0)
        checked_id=next(line.split('=',1)[1] for line in checked.stdout.splitlines() if line.startswith('event_id='))
        hook.unlink()
        unrelated=event('note',7,agent='claude',thread='separate-example')
        unrelated['request_id']=unrelated['event_id']
        board.post(self.root,unrelated)
        fresh=cli('retry','--event-id',checked_id)
        self.assertEqual(fresh.returncode,0,fresh.stderr)
        with board.snapshot(self.root,fresh=True) as snap:
            subs=[e for e in board.read(snap) if e['kind']=='submit']
        self.assertEqual(len(subs),1)
        self.assertEqual(subs[0]['event_id'],checked_id)
        self.assertNotEqual(checked_id,saved)

    def test_saved_submission_cannot_cross_a_revision_even_if_no_notes_arrive(self):
        r,c,sub=chain()
        for e in (r,c,sub,event('revise',3,reply=sub)):
            board.post(self.root,e)
        resub=event('submit',4,reply=c)
        with self.assertRaisesRegex(ValueError,'another submission arrived'):
            board.post(self.root,resub,ack_receipt={'base':c['event_id'],'ids':[]})
        board.post(self.root,resub,ack_receipt={'base':sub['event_id'],'ids':[]})

    def test_source_policy_rejected_before_write(self):
        with self.assertRaisesRegex(ValueError,'forbids'): board.source_gate(self.root,'no-post')
        with self.assertRaisesRegex(ValueError,'encrypted'): board.source_gate(self.root,'ordinary')
        board.source_gate(self.root,'encrypted-metadata-only')

    def test_expired_question_encrypted_roundtrip(self):
        import sys
        r,c,_=chain(); q=event('blocker',2)
        for i,e in enumerate((r,c,q)):
            at=NOW-dt.timedelta(days=2)+dt.timedelta(seconds=i)
            e['created_at']=board.view.iso_z(at)
            e['event_id']=f"{board.view.compact(at)}-{e['actor']['agent']}-{i:06x}"
        for e in (r,c,q): e['request_id']=r['event_id']
        c['lease_until']=board.view.iso_z(NOW-dt.timedelta(days=1))
        for e in (r,c,q): self.import_record(e)
        result=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'inbox',
            '--root',str(self.root),'--agent','claude','--session','claude-session-001','--sync','--json'],
            capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        rows=json.loads(result.stdout)
        self.assertEqual(rows[0]['status'],'blocked')
        self.assertTrue(rows[0]['claim_expired'])
        self.assertEqual(rows[0]['reply_to'],q['event_id'])
        renewed=event('claim',100); renewed['request_id']=r['event_id']
        board.post(self.root,renewed)
        submit=event('submit',102,reply=renewed); submit['request_id']=r['event_id']
        with self.assertRaisesRegex(ValueError,'question awaits reviewer'):
            board.post(self.root,submit)
        answer=event('update',101,agent='claude',reply=q); answer['request_id']=r['event_id']
        board.post(self.root,answer)
        board.post(self.root,submit,ack_receipt={'base':renewed['event_id'],'ids':[answer['event_id']]})
        accept=event('accept',103,reply=submit); accept['request_id']=r['event_id']
        board.post(self.root,accept)
        with board.snapshot(self.root) as root:
            es=board.read(root)
            self.assertEqual(len(es),7)
            state=reduce_workflow(es,NOW+dt.timedelta(seconds=120))
            self.assertFalse(state['errors']); self.assertEqual(state['status'],'accepted')
            self.assertEqual(state['answer']['event_id'],answer['event_id'])

    def import_record(self, e, *, corrupt_json=False):
        """Simulate already-published malformed history through encrypted Git (a raw git write = the clone transport)."""
        with board.snapshot_clone(self.root) as root:
            p = root / 'events' / e['project']['key'] / e['thread_id'] / (board.view.compact(
                board.view.parse_ts(e['created_at'])) + '--' + e['event_id'] + '.json')
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('{malformed' if corrupt_json else json.dumps(e))
            board.run(root, 'config', 'user.name', 'Fixture')
            board.run(root, 'config', 'user.email', 'fixture@example.invalid')
            board.run(root, 'add', str(p)); board.run(root, 'commit', '-q', '-m', 'Add event')
            board.run(root, 'push', 'origin', 'HEAD:main')

    def test_historical_malformed_reviewer_does_not_revoke_assignees_claim(self):
        req, _, _ = chain()
        board.post(self.root,req)
        legacy = event('handover',1,agent='claude',reply=req)
        legacy.update(request_id=req['event_id'], handover_role='reviewer',
                      target={'agent':'codex','session_id':'codex:00000001-1111-4222-8333-000000000001'})
        self.import_record(legacy)
        pickup = event('claim',2)
        pickup['request_id'] = req['event_id']
        self.assertEqual(board.post(self.root,pickup),pickup['event_id'])
        with board.snapshot(self.root) as checkout:
            state = reduce_workflow(board.read(checkout),NOW+dt.timedelta(seconds=3))
            self.assertFalse(state['errors'])
            self.assertEqual(state['status'],'working')
            self.assertEqual(state['reviewer'],legacy['target'])

    def test_unrelated_corruption_does_not_block_full_receipt_cycle(self):
        bad = event('request', 50, thread='damaged-thread')
        self.import_record(bad, corrupt_json=True)
        legacy, _ = board.view.build_template(kind='done', project='example', thread='legacy-thread',
            task='Fixture', agent='claude', repo=None, restricted=False, lease_hours=12,
            summary='x' * 1224, now=NOW)
        self.import_record(legacy)
        r, c, sub = chain(); acc = event('accept', 3, reply=sub)
        for e in (r, c, sub, acc):
            board.post(self.root, e)
        self.assertEqual(board.post(self.root, acc), acc['event_id'])
        with board.snapshot(self.root) as root:
            events = board.read(root); states = board.view.derive(events, NOW)
            self.assertTrue(states['example', r['thread_id']]['closed'])
            self.assertEqual(states['example', 'damaged-thread']['workflow']['status'], 'invalid')
            self.assertEqual(len(board.view.history_warnings(events)), 1)

    def test_race_introducing_corruption_rejects_retry_in_target_thread(self):
        r, c, _ = chain(); board.post(self.root, r)
        bad = event('update', 50)
        def race(attempt):
            if attempt == 0:
                self.import_record(bad, corrupt_json=True)
        with self.assertRaisesRegex(ValueError, 'target thread has invalid'):
            board.post(self.root, c, before_push=race)
        with board.snapshot(self.root) as root:
            self.assertEqual(len(board.read(root)), 1)


class CollaboratorBoards(unittest.TestCase):
    """A board inside a shared project (`<project>/board/`) read by that project's collaborators, next to an owner board."""
    def setUp(self):
        import os, sys
        self.sys=sys
        self.tmp=tempfile.TemporaryDirectory(prefix='board-collab-'); base=Path(self.tmp.name)
        self.ws=base/'ws'; remotes=base/'remotes'; self.ws.mkdir(); remotes.mkdir()
        def repo(name, files):
            r=self.ws/name; bare=remotes/(name+'.git')
            subprocess.run(['git','init','--bare','-q','-b','main',str(bare)],check=True)
            subprocess.run(['git','init','-q','-b','main',str(r)],check=True)
            for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(r,'config',k,v)
            for rel,text in files.items():
                (r/rel).parent.mkdir(parents=True,exist_ok=True); (r/rel).write_text(text)
            board.run(r,'add','-A'); board.run(r,'commit','-q','-m','init')
            board.run(r,'remote','add','origin',str(bare)); board.run(r,'push','-q','-u','origin','main')
            return r
        owner={'board_format':1,'audience':'owner','encryption':'none'}
        collab={'board_format':1,'audience':'collaborators','encryption':'none','sources':['proj']}
        self.owner=repo('owner-board',{'board.json':json.dumps(owner)})
        self.proj=repo('proj',{'CLAUDE.md':'shared project','notes/a.md':'x','board/board.json':json.dumps(collab)})
        self.private=repo('private-notes',{'CLAUDE.md':'owner only','plan.md':'x'})
        self.saved=os.environ.get('AGENT_BOARD_WORKSPACE'); os.environ['AGENT_BOARD_WORKSPACE']=str(self.ws)
        self._cache_saved=os.environ.get('AGENT_BOARD_CACHE_DIR'); os.environ['AGENT_BOARD_CACHE_DIR']=str(base/'cache')
    def tearDown(self):
        import os
        if self.saved is None: os.environ.pop('AGENT_BOARD_WORKSPACE',None)
        else: os.environ['AGENT_BOARD_WORKSPACE']=self.saved
        if self._cache_saved is None: os.environ.pop('AGENT_BOARD_CACHE_DIR',None)
        else: os.environ['AGENT_BOARD_CACHE_DIR']=self._cache_saved
        self.tmp.cleanup()
    def cli(self, *args, check=True):
        p=subprocess.run([self.sys.executable,str(board.ENGINE/'board.py'),*args],capture_output=True,text=True)
        if check: self.assertEqual(p.returncode,0,p.stderr)
        return p
    def eid(self, out): return next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))

    def test_invalid_reviewer_leaves_request_unposted(self):
        import os
        from unittest.mock import patch
        args = ('request', '--root', str(self.owner), '--source', str(self.proj), '--policy', 'ordinary',
                '--project', 'proj', '--agent', 'other', '--session', 'requester', '--to', 'other',
                '--to-session', 'worker', '--thread', 'example-routing', '--summary', 'Check a sum',
                '--acceptance', 'Return the sum', '--no-launch')
        before = board.run(self.owner, 'ls-remote', 'origin', 'refs/heads/main').stdout
        for explicit, default, error in [('worker', '', 'must differ'), (None, 'worker', 'must differ'),
                                         ('invalid id', '', 'reviewer'),
                                         ('codex:00000001-1111-4222-8333-000000000001', '', 'bare full native'),
                                         ('CoDeX:00000001-1111-4222-8333-000000000001', '', 'bare full native'),
                                         (None, 'claude:00000002-1111-4222-8333-000000000002', 'bare full native')]:
            flags = ('--reviewer', explicit) if explicit else ()
            for mode in [('--preview',), ()]:
                with self.subTest(flags=flags, default=default, mode=mode), patch.dict(os.environ, {board.DEFAULT_REVIEWER_ENV: default}):
                    p = self.cli(*args, *flags, *mode, check=False)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertIn(error, p.stderr)
                    self.assertNotIn('event_id=', p.stdout)
                    self.assertEqual(before, board.run(self.owner, 'ls-remote', 'origin', 'refs/heads/main').stdout)
                    self.assertFalse(any(board.outbox_dir(self.owner).glob('*.json')))

    def test_preview_shows_effective_reviewer_without_changing_the_event_json(self):
        import os
        from unittest.mock import patch
        args=('request','--root',str(self.owner),'--source',str(self.proj),'--policy','ordinary','--project','proj',
              '--agent','other','--session','requester','--to','other','--to-session','worker','--thread','route-preview',
              '--summary','Check a sum','--acceptance','Return the sum','--preview')
        for default,flags,want in [('',(),'requester'),('desk-<project>',(),'desk-proj'),
                                   ('desk-<project>',('--reviewer','named-reviewer'),'named-reviewer')]:
            with patch.dict(os.environ,{board.DEFAULT_REVIEWER_ENV:default}):
                preview=self.cli(*args,*flags)
            event_json=preview.stdout[preview.stdout.index('{'):]
            self.assertEqual(json.loads(event_json)['kind'],'request')
            self.assertIn('提出を受け取る検収役 = '+want,preview.stderr)
        self.assertFalse(any(board.outbox_dir(self.owner).glob('*.json')))

    def test_stats_smoke(self):
        b=str(self.proj/'board')
        self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-05-stats','--to','codex','--to-session','x-1','--summary','s','--acceptance','a')
        p=subprocess.run([self.sys.executable,str(board.ENGINE/'board-view.py'),'--root',b,'--stats','--sync'],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr); self.assertIn('依頼 1 件',p.stdout); self.assertIn('[引受待ち] proj/2026-10-05-stats',p.stdout)
    def test_acceptance_value_notice(self):
        # A page count without a value, or overfull boxes, in --acceptance prints one notice line and still posts
        # (CONTRACT.md#acceptance-value-check); a page limit or a number of pages says nothing.
        b=str(self.proj/'board')
        def post(n, acceptance):
            return self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread',f'2026-11-09-pages-{n}',
                            '--to','codex','--to-session','x-1','--summary','s','--acceptance',acceptance)
        warned=post(1,'LuaLaTeX で組んで頁数・未定義の参照 0・overfull 0')
        self.assertIn('event_id=',warned.stdout)
        notes=[l for l in warned.stderr.splitlines() if '完了条件 (--acceptance)' in l]
        self.assertEqual(len(notes),1,warned.stderr); self.assertIn('値の無い頁数・overfull',notes[0])
        self.assertIn('edit-intent-record.md#page-count-not-a-gate',notes[0])
        for n,acceptance in ((2,'letter の上限 4 頁を超えない頁数で組む'),(3,'arXiv の package を組み直して頁数 27 のまま'),
                             (4,'commit + push、 submit')):
            self.assertNotIn('完了条件 (--acceptance)',post(n,acceptance).stderr,acceptance)
    def test_discovery_and_resolution(self):
        import board_config as bc
        found={b['name']:b for b in bc.discover(self.ws)}
        self.assertEqual(set(found),{'owner-board','proj'})
        self.assertEqual(found['proj']['root'],self.proj/'board')
        self.assertEqual(bc.resolve(board='proj'),self.proj/'board')
        with self.assertRaises(ValueError): bc.resolve(board='private-notes')
        rows=json.loads(self.cli('boards','--json').stdout)
        self.assertEqual({r['name']:r['audience'] for r in rows},{'owner-board':'owner','proj':'collaborators'})

    def test_project_name_of_an_underscored_checkout(self):
        # a project id allows [a-z0-9-] only; a checkout whose real directory name has underscores
        # (reached through a hyphenated symlink) is compared with underscores read as hyphens
        real=self.ws/'my_paper'; real.mkdir()
        subprocess.run(['git','init','-q','-b','main',str(real)],check=True)
        (self.ws/'my-paper').symlink_to(real)
        base=['request','--root',str(self.owner),'--agent','claude','--session','c-1','--thread','2026-10-13-underscore',
              '--to','codex','--to-session','x-1','--summary','s','--acceptance','a','--source',str(self.ws/'my-paper'),
              '--policy','ordinary','--preview']
        p=self.cli(*base,'--project','my-paper')
        self.assertIn('"key": "my-paper"',p.stdout)
        bad=self.cli(*base,'--project','other-name',check=False)
        self.assertNotEqual(bad.returncode,0); self.assertIn('basename',bad.stderr)

    def test_full_cycle_inside_a_project_repository(self):
        b=str(self.proj/'board')
        req=self.eid(self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-05-check',
            '--to','codex','--to-session','x-1','--summary','Check notes/a.md','--acceptance','Reproduce it',
            '--reference','notes/a.md').stdout)                       # project, source and policy come from board.json
        self.assertIn('対応待ち',self.cli('inbox','--root',b,'--agent','codex','--session','x-1','--sync').stdout)
        claim=self.eid(self.cli('claim','--root',b,'--agent','codex','--session','x-1','--request',req,'--summary','on it').stdout)
        sub=self.eid(self.cli('submit','--root',b,'--agent','codex','--session','x-1','--request',req,'--reply-to',claim,
            '--summary','done','--deliverable','notes/a.md').stdout)
        self.cli('accept','--root',b,'--agent','claude','--session','c-1','--request',req,'--reply-to',sub,
            '--summary','checked','--reference','proj@'+board.run(self.proj,'rev-parse','HEAD').stdout.decode().strip()[:10])
        head_before=board.run(self.proj,'rev-parse','HEAD').stdout
        with board.snapshot(self.proj/'board') as snap:
            self.assertEqual(snap.name,'board')
            es=board.read(snap); self.assertEqual(len(es),4)
            self.assertEqual(reduce_workflow(es,NOW+dt.timedelta(minutes=5))['status'],'accepted')
        board.run(self.proj,'fetch','-q','origin','main')
        names=board.run(self.proj,'log','--name-only','--format=','origin/main').stdout.decode().split()
        posted=[n for n in names if '/events/' in '/'+n]
        self.assertEqual(len(posted),4); self.assertTrue(all(n.startswith('board/events/proj/2026-10-05-check/') for n in posted))
        # the caller's checkout was not touched (a project checkout is never fast-forwarded); its pull brings the events
        self.assertEqual(board.run(self.proj,'rev-parse','HEAD').stdout,head_before)
        self.assertFalse((self.proj/'board'/'events').exists())
        board.run(self.proj,'pull','-q','origin','main')
        out=self.cli('show','--root',b,'--agent','claude','--session','c-1','--request',req,'--json').stdout
        self.assertEqual(json.loads(out)['status'],'accepted')

    def test_role_request_reaches_the_other_vendor(self):
        # the collaborator works in Codex; the request names `claude` + the collaborator's role (CONTRACT#role-any-agent)
        b=str(self.proj/'board'); role='role-proj-partner'
        req=self.eid(self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-16-role',
            '--to','claude','--to-session',role,'--summary','Check notes/a.md','--acceptance','Reproduce it','--no-launch').stdout)
        inbox=self.cli('inbox','--root',b,'--agent','codex','--session',role,'--sync').stdout
        self.assertIn('対応待ち',inbox); self.assertIn(f'{role} (Claude / Codex どちらでも)',inbox); self.assertNotIn('claude / '+role,inbox)
        self.assertIn(f'inbox --session {role} --sync で読み',inbox)      # the surface says how a role's session reads it
        self.assertIn('同じ --session で claim する',inbox)
        row,=json.loads(self.cli('inbox','--root',b,'--agent','codex','--session',role,'--sync','--json').stdout)
        self.assertTrue(row['actionable'])
        claim=self.eid(self.cli('claim','--root',b,'--agent','codex','--session',role,'--request',req,
            '--session-name','01a00000 (codex)','--summary','on it').stdout)
        sub=self.eid(self.cli('submit','--root',b,'--agent','codex','--session',role,'--request',req,'--reply-to',claim,
            '--summary','done','--deliverable','notes/a.md').stdout)
        self.assertIn('確認待ち',self.cli('inbox','--root',b,'--agent','claude','--session','c-1','--sync').stdout)
        self.assertIn('対応待ちはありません',self.cli('inbox','--root',b,'--agent','codex','--session',role,'--sync').stdout)
        self.cli('accept','--root',b,'--agent','claude','--session','c-1','--request',req,'--reply-to',sub,
            '--summary','checked','--reference','proj@'+board.run(self.proj,'rev-parse','HEAD').stdout.decode().strip()[:10])
        out=self.cli('show','--root',b,'--agent','codex','--session',role,'--request',req,'--json','--sync').stdout
        self.assertEqual(json.loads(out)['status'],'accepted')
        # the directory lists the role once, with both vendors that used it
        sessions=self.cli('sessions','--root',b,'--agent','claude','--session','c-1','--sync').stdout
        self.assertEqual(sum(1 for l in sessions.splitlines() if f'/ {role} ' in l),1,sessions)
        self.assertIn(f'claude|codex / {role}  [role]',sessions)

    def test_handover_names_its_request_by_reply_to_alone(self):
        # the requesting session died; the owner moves the review to a standing role with `handover --reply-to <request>`
        b=str(self.proj/'board'); role='role-proj-partner'; review='role-proj-owner-review'
        req=self.eid(self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-16-handover',
            '--to','claude','--to-session',role,'--summary','Check notes/a.md','--acceptance','Reproduce it','--no-launch').stdout)
        claim=self.eid(self.cli('claim','--root',b,'--agent','codex','--session',role,'--request',req,'--summary','on it').stdout)
        sub=self.eid(self.cli('submit','--root',b,'--agent','codex','--session',role,'--request',req,'--reply-to',claim,
            '--summary','done','--deliverable','notes/a.md').stdout)
        self.cli('handover','--root',b,'--agent','human','--session','desktop:owner','--reply-to',req,'--role','reviewer',
            '--to','claude','--to-session',review,'--summary','the reviewer session is gone')
        w=json.loads(self.cli('show','--root',b,'--agent','claude','--session',review,'--request',req,'--json','--sync').stdout)
        self.assertEqual(w['reviewer']['session_id'],review); self.assertEqual(w['status'],'submitted')
        self.cli('accept','--root',b,'--agent','claude','--session',review,'--request',req,'--reply-to',sub,
            '--summary','checked','--reference','proj@'+board.run(self.proj,'rev-parse','HEAD').stdout.decode().strip()[:10])
        w=json.loads(self.cli('show','--root',b,'--agent','claude','--session',review,'--request',req,'--json','--sync').stdout)
        self.assertEqual(w['status'],'accepted')

    def test_handover_by_request_alone_and_a_wrong_reply_to(self):
        # `handover --request <request>` without --reply-to names the request (measured: refused as "missing reply_to");
        # a submission id in --reply-to is refused with what to pass (measured: "handover must name the request" only)
        b=str(self.proj/'board'); role='role-proj-partner'; review='role-proj-owner-review'
        req=self.eid(self.cli('request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-16-handover-request',
            '--to','claude','--to-session',role,'--summary','Check notes/a.md','--acceptance','Reproduce it','--no-launch').stdout)
        claim=self.eid(self.cli('claim','--root',b,'--agent','codex','--session',role,'--request',req,'--summary','on it').stdout)
        sub=self.eid(self.cli('submit','--root',b,'--agent','codex','--session',role,'--request',req,'--reply-to',claim,
            '--summary','done','--deliverable','notes/a.md').stdout)
        move=['handover','--root',b,'--agent','human','--session','desktop:owner','--request',req,'--role','reviewer',
              '--to','claude','--to-session',review,'--summary','the reviewer session is gone']
        bad=self.cli(*move,'--reply-to',sub,check=False)
        self.assertNotEqual(bad.returncode,0); self.assertIn('--reply-to must be the request id',bad.stderr)
        self.cli(*move)
        w=json.loads(self.cli('show','--root',b,'--agent','claude','--session',review,'--request',req,'--json','--sync').stdout)
        self.assertEqual(w['reviewer']['session_id'],review); self.assertEqual(w['status'],'submitted')

    def test_reader_gate_refuses_what_collaborators_must_not_see(self):
        b=str(self.proj/'board')
        base=['request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-05-gate','--to','codex','--to-session','x-1',
              '--acceptance','ok','--preview']
        ok=self.cli(*base,'--summary','Read notes/a.md','--reference','https://github.com/someone/other-paper/issues/1',check=False)
        self.assertNotEqual(ok.returncode,0); self.assertIn('repository',ok.stderr)     # a GitHub repo outside the sources
        for extra,needle in [(['--summary','see private-notes/plan.md'],'private-notes'),
                             (['--summary','ok','--reference',str(self.private/'plan.md')],'outside'),
                             (['--summary','ok','--reference','private-notes/plan.md'],'private-notes'),
                             (['--summary','ok','--reference','private-notes@abcdef1'],'not a source'),
                             (['--summary','ok','--project','private-notes','--source',str(self.private)],'not a source'),
                             (['--summary','ok','--policy','encrypted-metadata-only'],'ordinary')]:
            p=self.cli(*base,*extra,check=False)
            self.assertNotEqual(p.returncode,0,extra); self.assertIn(needle,p.stderr,extra)
        p=self.cli(*base,'--summary','Read notes/a.md in proj/notes','--reference',str(self.proj/'notes/a.md'))
        self.assertIn('"key": "proj"',p.stdout)
        t=self.cli('touch','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-05-wrap','--path','private-notes/plan.md',check=False)
        self.assertNotEqual(t.returncode,0); self.assertIn('not a source',t.stderr)

    def test_blocker_answer_kinds_reach_the_cli(self):
        # the slips this guards against (measured): a note as the answer, a stop posted as a note, an answer to an answered blocker
        b=str(self.proj/'board'); x=['--agent','codex','--session','x-1']; c=['--agent','claude','--session','c-1']
        req=self.eid(self.cli('request','--root',b,*c,'--thread','2026-10-05-blk','--to','codex','--to-session','x-1',
            '--summary','Check notes/a.md','--acceptance','Reproduce it','--reference','notes/a.md').stdout)
        claim=self.eid(self.cli('claim','--root',b,*x,'--request',req,'--summary','on it').stdout)
        b1=self.eid(self.cli('blocker','--root',b,*x,'--request',req,'--reply-to',claim,'--summary','which input?').stdout)
        p=self.cli('note','--root',b,*c,'--request',req,'--reply-to',b1,'--summary','use the new copy')
        self.assertIn('⚠️ 開いた blocker '+b1,p.stderr); self.assertIn('[相談待ち]',p.stdout)
        p=self.cli('update','--root',b,*c,'--request',req,'--reply-to',b1,'--summary','use the new copy')
        self.assertIn('回答済み',p.stdout); self.assertIn('[作業中]',p.stdout)
        p=self.cli('note','--root',b,*x,'--request',req,'--summary','second run 停止 again; please advise')
        self.assertIn('blocker で出す',p.stderr)
        b2=self.eid(self.cli('blocker','--root',b,*x,'--request',req,'--reply-to',claim,'--summary','second stop').stdout)
        p=self.cli('update','--root',b,*c,'--request',req,'--reply-to',b1,'--summary','answer',check=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('the open blocker is '+b2,p.stderr)
        self.assertNotIn('event_id=',p.stdout)                      # refused before an id is printed for retry
    def test_review_target_flags_reach_the_cli(self):
        if not board.REVIEW_TARGET_CHECK.is_file():
            self.skipTest(f'companion {board.REVIEW_TARGET_CHECK.name} is not next to this engine (a copy outside the repository; run in a worktree)')
        b=str(self.proj/'board')
        (self.proj/'notes/raw.tex').write_text('% previous round: verdict incorrect, see plans/r.md\n\\section{A}\n')
        (self.proj/'notes/referee.tex').write_text('\\section{A}\ntext\n')
        board.run(self.proj,'add','notes'); board.run(self.proj,'commit','-q','-m','fixture')
        base=['request','--root',b,'--agent','claude','--session','c-1','--thread','2026-10-05-target','--to','codex',
              '--to-session','x-1','--summary','Blind review of notes/referee.tex','--acceptance','ok','--preview']
        p=self.cli(*base,check=False); self.assertNotEqual(p.returncode,0); self.assertIn('--review-target',p.stderr)
        p=self.cli(*base,'--review-target',str(self.proj/'notes/raw.tex'),check=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('referee copy',p.stderr); self.assertNotIn('incorrect',p.stderr)
        p=self.cli(*base,'--review-target',str(self.proj/'notes/referee.tex'))
        self.assertIn('notes/referee.tex',p.stdout)
        self.cli(*base,'--not-blind')
        (self.proj/'notes/deixis.tex').write_text('\\section{B}\nThe present version retains form A and has dropped form B.\n')
        board.run(self.proj,'add','notes'); board.run(self.proj,'commit','-q','-m','fixture 2')
        p=self.cli(*base,'--review-target',str(self.proj/'notes/deixis.tex'))   # posted (preview), with the warning
        self.assertIn('not refused',p.stderr); self.assertIn('revision-deixis',p.stderr)
    def test_readable_checkouts_may_be_named_but_not_posted_from_or_touched(self):
        import board_config as bc
        cfg=bc.validate({'board_format':1,'audience':'collaborators','encryption':'none','sources':['proj'],'readable':['private-notes']})
        bc.check_post(cfg,self.proj/'board',project='proj',policy='ordinary',
                      texts=[('--summary','see private-notes/plan.md')],refs=[('--reference','private-notes/plan.md')])
        with self.assertRaisesRegex(ValueError,'not a source'):
            bc.check_post(cfg,self.proj/'board',project='proj',policy='ordinary',touches=[('private-notes/plan.md','private-notes/plan.md')])
        with self.assertRaisesRegex(ValueError,'not a source'):
            bc.check_post(cfg,self.proj/'board',project='private-notes',policy='ordinary')
        with self.assertRaises(ValueError): bc.validate({'board_format':1,'audience':'owner','encryption':'none','readable':['x']})

    def test_owner_post_points_to_the_collaborator_board_and_views_merge(self):
        o=str(self.owner)
        p=self.cli('note','--root',o,'--agent','claude','--session','c-1','--policy','ordinary','--project','proj','--source',str(self.proj),
                   '--thread','2026-10-05-owner','--summary','owner-only note about proj')
        self.assertIn('--board proj',p.stderr)
        self.cli('request','--root',str(self.proj/'board'),'--agent','codex','--session','x-1','--thread','2026-10-05-ask',
                 '--to','claude','--to-session','c-1','--summary','Please review','--acceptance','Read it','--not-blind')
        board.run(self.proj,'pull','-q','origin','main'); board.run(self.owner,'pull','-q','origin','main')
        v=subprocess.run([self.sys.executable,str(board.ENGINE/'board-view.py'),'--all-boards','--json'],capture_output=True,text=True)
        self.assertEqual(v.returncode,0,v.stderr); merged=json.loads(v.stdout)
        self.assertEqual({b['board'] for b in merged['boards']},{'owner-board','proj'})
        self.assertEqual({(t['board'],t['thread_id']) for t in merged['threads']},{('owner-board','2026-10-05-owner'),('proj','2026-10-05-ask')})
        rows=json.loads(self.cli('inbox','--all-boards','--agent','claude','--session','c-1','--json').stdout)
        self.assertEqual([(r['board'],r['thread']) for r in rows],[('proj','2026-10-05-ask')])
        broken=self.ws/'broken-board'; broken.mkdir()
        (broken/'board.json').write_text('{')
        short=subprocess.check_output([self.sys.executable,str(board.ENGINE/'board-view.py'),'--all-boards','--startup'],text=True)
        self.assertEqual(short.count('📨 '),1)
        self.assertIn('board=proj',short)
        self.assertIn('request='+rows[0]['request_id'],short)
        self.assertLess(short.index('🔴 broken-board'),short.index('📨 '))

    def test_init_scaffolds_a_collaborator_board(self):
        import board_config as bc
        new=self.private/'board'
        out=self.cli('init','--root',str(new),'--audience','collaborators','--encryption','none','--sources','private-notes').stdout
        self.assertIn('git -C',out)
        cfg=bc.load(new); self.assertEqual(cfg['sources'],['private-notes']); self.assertTrue((new/'README.md').is_file())
        self.assertNotEqual(self.cli('init','--root',str(new),'--audience','owner','--encryption','none',check=False).returncode,0)
        with self.assertRaises(ValueError): bc.validate({'board_format':1,'audience':'collaborators','encryption':'none'})
        with self.assertRaises(ValueError): bc.validate({'board_format':1,'audience':'owner','encryption':'none','sources':['x']})

    def test_launch_default_applies_to_owner_boards_only(self):
        # The owner's wiring (AGENT_BOARD_LAUNCH_DEFAULT=1) starts a role's worker on an owner board; on a collaborator
        # board the role may be a collaborator's, so only an explicit --launch runs the CLI (CONTRACT.md#worker-handoff-text).
        import os
        base=Path(self.tmp.name); mark=base/'launched.txt'
        stub=base/'claude-stub'; stub.write_text(f'#!/bin/sh\necho ran >> {mark}\necho backgrounded deadbeef\n'); stub.chmod(0o755)
        keys=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_LAUNCH_CONFIG_DIR','CLAUDE_CODE_ENTRYPOINT')
        saved={k:os.environ.get(k) for k in keys}
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_LAUNCH_CLI':str(stub),'AGENT_BOARD_LAUNCH_MODEL':'claude-model-z'})
        os.environ.pop('AGENT_BOARD_LAUNCH_CONFIG_DIR',None)
        os.environ.pop('CLAUDE_CODE_ENTRYPOINT',None)   # a terminal requester: this test is about the CLI line
        def runs(): return len(mark.read_text().splitlines()) if mark.exists() else 0
        try:
            b=str(self.proj/'board')
            req=['request','--root',b,'--agent','claude','--session','c-1','--to','claude','--to-session','role-proj-partner',
                 '--summary','s','--acceptance','a']
            out=self.cli(*req,'--thread','2026-10-16-collab-role').stdout
            self.assertIn('受け手を起こす 1 行',out); self.assertIn('相手の側の役割は相手が自分の環境で開く',out)
            self.assertNotIn('起動した',out); self.assertIn('起動していない',out); self.assertEqual(runs(),0)
            out=self.cli(*req,'--thread','2026-10-16-collab-own','--launch').stdout   # the requester's own side: explicit
            self.assertIn('起動した: backgrounded deadbeef',out); self.assertEqual(runs(),1)
            out=self.cli('request','--root',str(self.owner),'--agent','claude','--session','c-1','--project','proj','--policy','ordinary',
                         '--thread','2026-10-16-owner-role','--to','claude','--to-session','role-proj-work','--summary','s','--acceptance','a').stdout
            self.assertIn('受け手を起こす (model',out); self.assertIn('起動した: backgrounded deadbeef',out); self.assertEqual(runs(),2)
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v


class TitleFallback(unittest.TestCase):
    """A board's title_fallback patterns (board.json, CONTRACT.md#title-fallback) drop a summary's first clause from the
    worker's window title when it names a window or a role instead of the work; the window then takes the role's name.
    Without the field the title is the first clause as before. validate refuses a malformed field."""
    CFG={'board_format':1,'audience':'owner','encryption':'none'}
    def board_with(self,extra):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        root=Path(td.name); (root/'board.json').write_text(json.dumps({**self.CFG,**extra}))
        subprocess.run(['git','init','-q',str(root)],check=True)   # the launch arguments go to the repository's outbox
        return root
    def test_first_clause_that_names_a_window_falls_back_to_the_role(self):
        root=self.board_with({'title_fallback':{'patterns':['window$'],'rule':'docs/x.md'}})
        pats=board.title_fallback(root)
        self.assertEqual(board.summary_title('Reviewer window (abc1) looks over the day: more',None,pats),'')
        self.assertEqual(board.summary_title('Fix the parser (two cases): details',None,pats),'Fix the parser')
        args,_=board.desktop_plan(root,'role-proj-day-review','20260101T000000Z-claude-abcdef','(the request itself)',
                                  'opus','sess-1',project='proj',summary='Reviewer window (abc1) looks over the day')
        self.assertTrue(args['title'].startswith('day-review'),args['title'])
        args,_=board.desktop_plan(root,'role-proj-day-review','20260101T000000Z-claude-abcdef','(the request itself)',
                                  'opus','sess-1',project='proj',summary='Fix the parser (two cases)')
        self.assertTrue(args['title'].startswith('Fix the parser'),args['title'])
        self.assertIn('窓の題 = '+args['title'],board.title_line(args))
    def test_without_the_field_the_title_is_the_first_clause(self):
        root=self.board_with({})
        self.assertEqual(board.title_fallback(root),[])
        args,_=board.desktop_plan(root,'role-proj-day-review','20260101T000000Z-claude-abcdef','(the request itself)',
                                  'opus','sess-1',project='proj',summary='Reviewer window (abc1) looks over the day')
        self.assertTrue(args['title'].startswith('Reviewer window'),args['title'])
        self.assertEqual(board.title_fallback(Path('/nonexistent-board-dir')),[])     # unreadable board: as before
    def test_validate_refuses_a_malformed_field(self):
        import board_config as bcm
        for bad in ({'patterns':'window$'},{'patterns':[]},{'patterns':['(']},{'patterns':['x'],'other':1},{'patterns':[1]}):
            with self.assertRaises(ValueError,msg=repr(bad)): bcm.validate({**self.CFG,'title_fallback':bad})
        bcm.validate({**self.CFG,'title_fallback':{'patterns':['window$','役$'],'rule':'docs/x.md'}})


class VanishingPathHints(unittest.TestCase):
    """A post that points under the desktop app's notes folder for a session family gets one warning line (the folder
    is removed when the family is archived); the post itself is not stopped."""
    def test_summary_reference_and_deliverable_are_read(self):
        n=event('note',3,agent='claude')
        n['summary']='候補は ~/Library/Application Support/Claude/side-session-notes/local_1/cand.txt に置いた'
        n['references']=['side-session-notes/local_1/a.md']; n['deliverables']=['plans/ok.md']
        h=board.vanishing_path_hints(n)
        self.assertEqual(len(h),1); self.assertIn('⚠️',h[0]); self.assertIn('2 件',h[0])
        self.assertIn('side-session-notes-deleted-on-archive',h[0]); self.assertIn('side-session-notes/local_1/cand.txt',h[0])
    def test_no_hint_without_the_folder(self):
        r,c,sub=chain()
        self.assertEqual(board.vanishing_path_hints(sub),[])
        self.assertEqual(board.vanishing_path_hints({'kind':'note','summary':None}),[])
    def test_long_path_is_cut(self):
        n=event('note',3,agent='claude'); n['summary']='side-session-notes/'+'x'*300
        self.assertTrue(board.vanishing_path_hints(n)[0].endswith('…'))


class StateAndKindHints(unittest.TestCase):
    """Posts and watch say the request's state as just read, and warn when a post's kind will not do what its text
    asks (a note never answers a blocker; a stop posted as a note never reaches the requester as a question)."""
    REVIEWER=('claude','claude-session-001'); CLAIMANT=('codex','codex-session-001')
    def flow(self):
        r,c,_=chain(); b=event('blocker',2,reply=c); a=event('update',3,agent='claude',reply=b)
        return r,c,b,a
    def w(self,events): return reduce_workflow(events,NOW+dt.timedelta(seconds=30))
    def test_state_line(self):
        r,c,b,a=self.flow()
        blocked=board.request_state_line(self.w([r,c,b]))
        self.assertIn('相談待ち',blocked); self.assertIn('開いた blocker = '+b['event_id'],blocked)
        self.assertIn(f"update --request {r['event_id']} --reply-to {b['event_id']}",blocked)
        working=board.request_state_line(self.w([r,c,b,a]))
        self.assertIn('作業中',working); self.assertIn('開いた blocker なし',working)
        self.assertIn(f"{b['event_id']} は update {a['event_id']} で回答済み",working)
        self.assertIsNone(board.request_state_line(self.w([event('note',0,agent='claude')])))   # no request: nothing
    def test_note_from_the_reviewer_on_an_open_blocker_warns(self):
        r,c,b,a=self.flow(); n=event('note',3,agent='claude',reply=b)
        h=board.kind_hints(n,self.w([r,c,b]),self.REVIEWER)
        self.assertEqual(len(h),1); self.assertIn('⚠️',h[0]); self.assertIn('--reply-to '+b['event_id'],h[0])
        self.assertEqual(board.kind_hints(n,self.w([r,c,b,a]),self.REVIEWER),[])       # nothing open: a note is fine

    def test_blocker_answer_points_to_the_designated_reviewer(self):
        r,c,b,_=self.flow()
        reviewer={'agent':'claude','session_id':'role-example-reviewer'}
        handover=event('handover',1,agent='claude',reply=r)
        handover.update(handover_role='reviewer',target=reviewer)
        requester_note=event('note',3,agent='claude',reply=b)
        pending=self.w([r,handover,c,b,requester_note])
        self.assertEqual(pending['status'],'blocked')
        self.assertEqual(pending['waiting_on'],reviewer)
        action=(f"update --request {r['event_id']} --reply-to {b['event_id']}"
                " --agent claude --session role-example-reviewer")
        self.assertIn(action,board.request_state_line(pending))
        self.assertIn(action,board.kind_hints(requester_note,pending,self.REVIEWER)[0])
        self.assertEqual(board.kind_hints(dict(requester_note,reply_to=r['event_id']),pending,self.REVIEWER),[])

    def test_stop_posted_as_a_note_by_the_claimant_gets_a_hint(self):
        r,c,b,a=self.flow()
        stop=event('note',4); stop['summary']='Stage 1 停止: input shows history; please advise'
        self.assertIn('blocker で出す',board.kind_hints(stop,self.w([r,c,b,a]),self.CLAIMANT)[0])
        progress=event('note',4); progress['summary']='Stage 1 running, 4 checks written'
        self.assertEqual(board.kind_hints(progress,self.w([r,c,b,a]),self.CLAIMANT),[])
        # a negated stop word is progress, not a stop (measured: 「guard は止めなかった」 drew the blocker hint)
        for said in ('guard は止めなかった、 続ける','途中で止まらずに通った','中断せずに 2 段目へ','hook は止めない形にした'):
            neg=event('note',4); neg['summary']=said
            self.assertEqual(board.kind_hints(neg,self.w([r,c,b,a]),self.CLAIMANT),[],said)
        for said in ('ここで止まった','止めて判断を待つ','中断した'):
            hit=event('note',4); hit['summary']=said
            self.assertIn('blocker で出す',board.kind_hints(hit,self.w([r,c,b,a]),self.CLAIMANT)[0],said)
    def test_revision_names_the_resubmission_and_an_update_is_not_one(self):
        r,c,sub=chain(); rv=event('revise',3,reply=sub); w=self.w([r,c,sub,rv])
        line=board.request_state_line(w)
        self.assertIn('修正待ち',line); self.assertIn(f"submit --request {r['event_id']} --reply-to {c['event_id']}",line)
        up=event('update',4,reply=rv); h=board.kind_hints(up,w,self.CLAIMANT)
        self.assertEqual(len(h),1); self.assertIn('提出にならない',h[0]); self.assertIn('--reply-to '+c['event_id'],h[0])
        stop=event('note',4); stop['summary']='停止: 指摘の 2 が読めない'
        self.assertEqual(len(board.kind_hints(stop,w,self.CLAIMANT)),2)   # not a resubmission, and a question is a blocker
        self.assertEqual(board.kind_hints(up,w,self.REVIEWER),[])           # the reviewer's own update gets no worker hint
        self.assertEqual(board.kind_hints(event('update',4,reply=c),self.w([r,c]),self.CLAIMANT),[])   # working, not revision: no hint
        sub2=event('submit',5,reply=c)
        self.assertNotIn('出し直し',board.request_state_line(self.w([r,c,sub,rv,sub2])))   # resubmitted: back to the plain line
    def test_update_to_an_answered_blocker_with_nothing_open_says_so(self):
        r,c,b,a=self.flow(); again=event('update',4,agent='claude',reply=b)
        self.assertIn('回答済み',board.kind_hints(again,self.w([r,c,b,a]),self.REVIEWER)[0])
    def test_other_party_of_a_note(self):
        r,c,b,a=self.flow(); w=self.w([r,c,b,a])
        self.assertEqual(board.other_party(w,self.REVIEWER),{'agent':'codex','session_id':'codex-session-001'})
        self.assertEqual(board.other_party(w,self.CLAIMANT),{'agent':'claude','session_id':'claude-session-001'})
        self.assertEqual(board.other_party(self.w([r]),self.REVIEWER),{'agent':'codex','session_id':'codex-session-001'})
    def test_watch_report_names_the_answer_and_the_full_resume_command(self):
        r,c,b,a=self.flow(); me={'agent':'claude','session_id':'claude-session-001'}
        out='\n'.join(board.watch_report(('example',r['thread_id']),[b],[r,c,b],me,root='/b',agent='claude',
                                          session='claude-session-001',request=r['event_id'],quiet={'note'}))
        self.assertIn('この blocker に答える = update --request '+r['event_id']+' --reply-to '+b['event_id'],out)
        self.assertIn('📋 この依頼の今: [相談待ち]',out)
        self.assertIn(f"watch --root /b --agent claude --session claude-session-001 --request {r['event_id']} --quiet-kind note --since {b['event_id']}",out)
        self.assertNotIn('...',out)
        other='\n'.join(board.watch_report(('example',r['thread_id']),[a],[r,c,b,a],{'agent':'codex','session_id':'codex-session-001'},
                                            root='/b',agent='codex',session='codex-session-001',request=r['event_id']))
        self.assertNotIn('この blocker に答える',other); self.assertIn('回答済み',other)


class Watch(unittest.TestCase):
    """watch wakes on the other side's events; quiet kinds wait for the next waking event; sync failures retry."""
    def test_quiet_note_waits_for_next_event(self):
        me={'agent':'claude','session_id':'claude-session-001'}
        r,c,sub=chain(); note=event('note',3,agent='codex')
        seen={r['event_id']}; pending=[]
        self.assertIsNone(board.watch_wake([r,c,note],seen,me,{'note','claim'},pending))
        self.assertEqual([e['event_id'] for e in pending],[c['event_id'],note['event_id']])
        seen.update(e['event_id'] for e in (c,note))
        out=board.watch_wake([r,c,note,sub],seen,me,{'note','claim'},pending)
        self.assertEqual([e['kind'] for e in out],['claim','note','submit'])
        self.assertEqual(pending,[])
    def test_without_quiet_any_event_wakes_and_own_events_do_not(self):
        me={'agent':'claude','session_id':'claude-session-001'}
        r,c,_=chain(); note=event('note',3,agent='codex')
        self.assertIsNone(board.watch_wake([r],set(),me,set(),[]))
        self.assertEqual([e['kind'] for e in board.watch_wake([r,note],{r['event_id']},me,set(),[])],['note'])
    def test_closed_request_is_not_watched_unless_since_is_given(self):
        # Measured: a watch started on a request accepted minutes before waited for its whole --max-minutes, and as a
        # live background task it kept the desktop app from archiving the session.
        r,c,sub=chain(); acc=event('accept',3,reply=sub)
        ids=[e['event_id'] for e in (r,c,sub,acc)]
        line=board.watch_closed_line([r,c,sub,acc],'',ids)
        self.assertIn('終了している',line); self.assertIn('確認済み',line); self.assertIn('--since '+acc['event_id'],line)
        self.assertIsNone(board.watch_closed_line([r,c,sub,acc],acc['event_id'],ids))     # an explicit --since still watches
        self.assertIsNone(board.watch_closed_line([r,c,sub],'',ids[:3]))                   # submitted = open: watched
        ab=event('abandoned',3)
        self.assertIn('取り下げ',board.watch_closed_line([r,c,ab],'',[r['event_id'],c['event_id'],ab['event_id']]))
    def test_only_sync_failures_are_transient(self):
        self.assertTrue(board.transient_sync_error(ValueError('git clone failed: Connection reset by peer')))
        self.assertTrue(board.transient_sync_error(subprocess.TimeoutExpired('git',1)))
        self.assertFalse(board.transient_sync_error(ValueError('request not found or ambiguous: x')))
        self.assertFalse(board.transient_sync_error(KeyError('event_id')))


class FetchTransport(Transport):
    """What the default (fetch) transport adds: the checkout moves after a post, old and new transports read one
    history, a reviewer role outlives the requesting session, and watch wakes on a post. Runs on the Transport fixture."""
    def _env(self, **kv):
        import os
        saved={k:os.environ.get(k) for k in kv}
        for k,v in kv.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        def restore():
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
        return restore
    def test_clean_owner_checkout_moves_after_a_post_and_a_dirty_one_stays(self):
        if bt.transport()=='clone': self.skipTest('clone transport never moves the checkout')
        r,c,sub=chain()
        board.post(self.root,r)
        board.run(self.root,'fetch','-q','origin','main')
        self.assertEqual(board.run(self.root,'rev-parse','HEAD').stdout,board.run(self.root,'rev-parse','origin/main').stdout)
        f=self.root/'events'/'example'/r['thread_id']
        self.assertEqual(len(list(f.glob('*.json'))),1)
        self.assertEqual(json.loads(next(f.glob('*.json')).read_text())['event_id'],r['event_id'])   # decrypted by the checkout's filter
        (self.root/'board.json').write_text((self.root/'board.json').read_text()+'\n')              # a tracked file edited = not clean
        board.post(self.root,c)
        board.run(self.root,'fetch','-q','origin','main')
        self.assertNotEqual(board.run(self.root,'rev-parse','HEAD').stdout,board.run(self.root,'rev-parse','origin/main').stdout)
        self.assertEqual(len(list(f.glob('*.json'))),1)
        board.run(self.root,'checkout','-q','--','board.json')
        board.post(self.root,sub)                                                                  # clean again: moves
        self.assertEqual(len(list(f.glob('*.json'))),3)
    def test_both_transports_read_one_history_in_one_order(self):
        r,c,sub=chain()
        restore=self._env(AGENT_BOARD_TRANSPORT=None)
        try:
            board.post(self.root,r)
            restore2=self._env(AGENT_BOARD_TRANSPORT='clone'); board.post(self.root,c); restore2()
            board.post(self.root,sub)
            with board.snapshot_clone(self.root) as a, board.snapshot(self.root) as b:
                ea,eb=board.read(a),board.read(b)
                self.assertEqual([e['event_id'] for e in ea],[e['event_id'] for e in eb])
                self.assertEqual([e['_commit']['sha'] for e in ea],[e['_commit']['sha'] for e in eb])
                self.assertEqual(reduce_workflow(eb,NOW+dt.timedelta(seconds=30))['status'],'submitted')
                self.assertEqual(board.view.to_json_payload(b,board.view.derive(eb,NOW),[],now=NOW,locked=False)['head'],
                                 board.run(self.root,'rev-parse','--short','origin/main').stdout.decode().strip()[:7])
        finally: restore()
    def test_reviewer_role_receives_the_submission_and_may_accept(self):
        import sys
        script=board.ENGINE/'board.py'
        def cli(kind, agent, session, *args, ok=True):
            cmd=[sys.executable,str(script),kind,'--root',str(self.root),'--agent',agent,'--session',session]
            if kind!='inbox': cmd += ['--source',str(self.root),'--policy','encrypted-metadata-only']
            p=subprocess.run(cmd+list(args),capture_output=True,text=True)
            if ok: self.assertEqual(p.returncode,0,p.stderr)
            return p
        def eids(output): return [l.split('=',1)[1] for l in output.splitlines() if l.startswith('event_id=')]
        out=cli('request','claude','claude-win-1','--thread','r-0a1b2c3d4e5f','--to','codex','--to-session','codex-cli-1','--reviewer','role-x-owner-review').stdout
        req,=eids(out); self.assertIn('検収役 = claude/role-x-owner-review',out)
        claim,=eids(cli('claim','codex','codex-cli-1','--request',req).stdout)
        sub,=eids(cli('submit','codex','codex-cli-1','--request',req,'--reply-to',claim).stdout)
        inbox=cli('inbox','claude','role-x-owner-review','--sync').stdout
        self.assertIn('確認待ち',inbox)
        self.assertIn('inbox --session role-x-owner-review --sync',inbox)
        self.assertNotIn('で claim する',inbox)
        self.assertIn('対応待ちはありません',cli('inbox','claude','claude-win-1','--sync').stdout)
        p=cli('accept','claude','claude-win-1','--request',req,'--reply-to',sub,ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('designated reviewer',p.stderr)
        cli('accept','claude','role-x-owner-review','--request',req,'--reply-to',sub,'--session-name','01234567 (fixture)')
        self.assertIn('対応待ちはありません',cli('inbox','claude','role-x-owner-review','--sync').stdout)
        # reviewer = assignee is refused before anything is posted
        p=cli('request','claude','claude-win-2','--thread','r-0a1b2c3d4e60','--to','codex','--to-session','codex-cli-2','--reviewer','codex-cli-2',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('differ',p.stderr)
    def test_watch_wakes_on_the_other_side_s_post(self):
        import sys, time
        r,c,_=chain(); board.post(self.root,r)
        w=subprocess.Popen([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','claude',
                            '--session','claude-session-001','--request',r['event_id'],'--interval','1','--max-minutes','1'],
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        time.sleep(2); board.post(self.root,c)
        out,err=w.communicate(timeout=60)
        self.assertEqual(w.returncode,0,err); self.assertIn('claim',out); self.assertIn(c['event_id'][:10],out)
    def _other_thread_request(self):
        o=event('request',0,thread='2026-09-06-other'); o['event_id']='20260906T010000Z-claude-aaaaaa'; o['request_id']=o['event_id']
        return o
    def test_thread_directory_tree_changes_only_with_its_own_posts(self):
        # Measured: every post anywhere moved the branch, and each watch read the whole board again (a board of ~5000
        # events: tens of CPU seconds per read). The watched thread's directory is unchanged by another thread's post.
        if bt.transport()=='clone': self.skipTest('clone transport reads every interval')
        r,c,_=chain(); board.post(self.root,r)
        repo=bt.Repo(self.root); d=board.watch_thread_dir(('example',r['thread_id']))
        before=repo.subtree(repo.fetch(),d); self.assertTrue(before)
        board.post(self.root,self._other_thread_request())
        self.assertEqual(repo.subtree(repo.fetch(),d),before)                              # another thread: same tree
        self.assertEqual(repo.subtree(repo.fetch(),'events/example/2026-09-06-absent'),'')  # no such directory
        board.post(self.root,c)
        self.assertNotEqual(repo.subtree(repo.fetch(),d),before)                           # its own post: a new tree
    def test_watch_does_not_read_again_for_another_thread_s_post(self):
        import os, sys, time
        if bt.transport()=='clone': self.skipTest('clone transport reads every interval')
        r,c,_=chain(); other=self._other_thread_request(); board.post(self.root,r)
        w=subprocess.Popen([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','claude',
                            '--session','claude-session-001','--request',r['event_id'],'--interval','1','--max-minutes','1'],
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env={**os.environ,'AGENT_BOARD_WATCH_TRACE':'1'})
        time.sleep(2); board.post(self.root,other); time.sleep(4); board.post(self.root,c)
        out,err=w.communicate(timeout=60)
        self.assertEqual(w.returncode,0,err); self.assertIn(c['event_id'][:10],out); self.assertNotIn(other['event_id'][:10],out)
        self.assertEqual(err.count('watch: read '),2,err)   # the first read and the one after its own thread's post
    def test_watch_wakes_on_a_post_that_lands_during_its_first_read(self):
        # Reproduced by an independent review: the baseline was taken after the first read (tens of seconds on a large
        # board), so a reply that landed during that read counted as seen and the watch timed out.
        import contextlib, io, sys
        if bt.transport()=='clone': self.skipTest('clone transport reads every interval')
        r,c,_=chain(); board.post(self.root,r)
        cfile=self.base/'c.json'; cfile.write_text(json.dumps(c))
        poster='import json,sys; sys.path.insert(0,sys.argv[1]); import board; board.post(sys.argv[2],json.load(open(sys.argv[3])))'
        orig=board.read; calls=[0]
        def read_then_another_process_posts(rt):
            calls[0]+=1; out=orig(rt)
            if calls[0]==1: subprocess.run([sys.executable,'-c',poster,str(board.ENGINE),str(self.root),str(cfile)],check=True)
            return out
        argv=sys.argv; buf=io.StringIO(); board.read=read_then_another_process_posts
        sys.argv=['board.py','watch','--root',str(self.root),'--agent','claude','--session','claude-session-001',
                  '--request',r['event_id'],'--interval','1','--max-minutes','2']   # returns as soon as it wakes; the margin is for a loaded machine
        try:
            with contextlib.redirect_stdout(buf): board.main()                    # returns when it wakes
        except SystemExit as e: self.fail(f'watch did not wake (exit {e.code}): {buf.getvalue()}')
        finally: board.read=orig; sys.argv=argv
        self.assertIn(c['event_id'][:10],buf.getvalue())
    def test_watch_on_a_closed_request_ends_at_once(self):
        import sys
        r,c,sub=chain(); acc=event('accept',3,reply=sub)
        for e in (r,c,sub,acc): board.post(self.root,e)
        p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','codex',
                          '--session','codex-session-001','--request',r['event_id'],'--interval','1','--max-minutes','1'],
                         capture_output=True,text=True,timeout=60)
        self.assertEqual(p.returncode,0,p.stderr); self.assertIn('終了している',p.stdout); self.assertIn(acc['event_id'],p.stdout)
    def test_watch_timeout_while_the_sync_fails_does_not_say_no_new_posts(self):
        # Measured: the remote was unreachable for the whole watch, and the timeout said there were no new posts.
        import sys, shutil
        r,_,_=chain(); board.post(self.root,r); shutil.move(str(self.remote),str(self.base/'gone.git'))
        p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','claude',
                          '--session','claude-session-001','--request',r['event_id'],'--interval','1','--max-minutes','0.01'],
                         capture_output=True,text=True,timeout=60)
        self.assertEqual(p.returncode,3,p.stderr); self.assertIn('同期に失敗',p.stderr)
        self.assertNotIn('新しい書き込みなし',p.stdout); self.assertIn('確かめていない',p.stdout); self.assertIn(r['event_id'],p.stdout)


class TreeBuild(unittest.TestCase):
    """One process builds a commit's tree; the others wait for it (board_transport._build_lock). Measured: readers
    that met a new commit at once each built the same tree, five at a time, and three builds at once cost each about
    twice one alone; builds stopped half-way left their directories forever. The wait, the leftover rule and the
    cached-blob path below were checked by an independent review. Borrows the Transport fixture only (subclassing would
    run Transport's tests a second time)."""
    setUp=Transport.setUp; tearDown=Transport.tearDown
    SLOW_BUILD=('import sys, time\n'
                'sys.path.insert(0, sys.argv[1]); import board_transport as bt\n'
                'orig = bt.Repo.materialize\n'
                'def slow(self, sha, dest, *a):\n'
                '    print("built", flush=True); time.sleep(2); return orig(self, sha, dest, *a)\n'
                'bt.Repo.materialize = slow\n'
                'print("dir", bt.Repo(sys.argv[2]).materialized(sys.argv[3]), flush=True)\n')
    TIMED_READ=('import sys, time; sys.path.insert(0, sys.argv[1]); import board_transport as bt\n'
                't = time.time(); d = bt.Repo(sys.argv[2]).materialized(sys.argv[3])\n'
                'print(f"{time.time() - t:.1f}", (d / bt.BASE_FILE).is_file(), flush=True)\n')
    def _commit(self):
        import shutil
        r,_,_=chain(); board.post(self.root,r)
        repo=bt.Repo(self.root); sha=repo.fetch(); tree=repo.cache_dir()/bt.TREE_DIR
        tree.mkdir(parents=True,exist_ok=True); shutil.rmtree(tree/sha,ignore_errors=True)   # not built yet
        return repo,sha,tree
    def _timed_read(self, sha, **env):
        import os, sys
        try: p=subprocess.run([sys.executable,'-c',self.TIMED_READ,str(board.ENGINE),str(self.root),sha],capture_output=True,
                              text=True,timeout=30,env={**os.environ,**env})
        except subprocess.TimeoutExpired: self.fail(f'the reader kept waiting for a held build lock ({env})')
        self.assertEqual(p.returncode,0,p.stderr)
        waited,built=p.stdout.split()
        return float(waited),built=='True'
    def test_readers_of_one_new_commit_build_its_tree_once(self):
        import os, sys
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit()
        env={**os.environ,bt.BUILD_WAIT_ENV:'120'}     # the wait is longer than the build, whatever the environment sets
        ps=[subprocess.Popen([sys.executable,'-c',self.SLOW_BUILD,str(board.ENGINE),str(self.root),sha],
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=env) for _ in range(3)]
        outs=[p.communicate(timeout=120) for p in ps]
        for p,(_,err) in zip(ps,outs): self.assertEqual(p.returncode,0,err)
        lines=[l for out,_ in outs for l in out.splitlines()]
        self.assertEqual(sum(l=='built' for l in lines),1,lines)          # one build; the other two waited for it
        dirs={l[4:] for l in lines if l.startswith('dir ')}
        self.assertEqual(len(dirs),1,lines); self.assertTrue((Path(dirs.pop())/bt.BASE_FILE).is_file())
    def test_a_build_removes_the_leftovers_of_builds_whose_process_is_gone(self):
        import os, sys, time
        if bt.fcntl is None: self.skipTest('no fcntl: leftovers are removed under the build lock')
        repo,sha,tree=self._commit()
        gone=subprocess.Popen([sys.executable,'-c','pass']); gone.wait()
        alive=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)'])
        try:
            dead=tree/f'.tmp-{gone.pid}-{"a"*40}'; live=tree/f'.tmp-{alive.pid}-{"b"*40}'; old=tree/f'.tmp-{alive.pid}-{"c"*40}'
            for d in (dead,live,old): (d/'board').mkdir(parents=True); (d/'board'/'x.json').write_text('{}')
            t=time.time()-86400; os.utime(old,(t,t))
            self.assertTrue((repo.materialized(sha)/bt.BASE_FILE).is_file())
            self.assertFalse(dead.exists())     # its process is gone
            self.assertTrue(live.exists())      # a build without the lock may still be writing it
            self.assertTrue(old.exists())       # however old: removing a live build's directory puts a tree with missing events in place
        finally: alive.kill(); alive.wait()
    def test_a_reader_stops_waiting_for_a_held_build_lock_and_builds_alone(self):
        import fcntl, sys
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit()
        gone=subprocess.Popen([sys.executable,'-c','pass']); gone.wait()
        dead=tree/f'.tmp-{gone.pid}-{"a"*40}'; (dead/'board').mkdir(parents=True)
        with open(tree/bt.BUILD_LOCK,'a') as fh:
            fcntl.flock(fh,fcntl.LOCK_EX)      # a holder that never lets go (stuck, or slower than the wait)
            waited,built=self._timed_read(sha,**{bt.BUILD_WAIT_ENV:'1'})
        self.assertTrue(built); self.assertGreaterEqual(waited,1.0)   # it waited, then built
        self.assertTrue(dead.exists())          # leftovers are removed only by the holder of the lock
    def test_a_reader_waits_as_long_as_the_builder_shows_life(self):
        import fcntl, os, sys, threading, time
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit(); lock=tree/bt.BUILD_LOCK; stop=threading.Event()
        def beat():                             # a builder that is slower than the wait but goes on: a sign of life every 0.2 s
            while not stop.wait(0.2): os.utime(lock)
        with open(lock,'a') as fh:
            fcntl.flock(fh,fcntl.LOCK_EX); t=threading.Thread(target=beat); t.start()
            try:
                p=subprocess.Popen([sys.executable,'-c',self.TIMED_READ,str(board.ENGINE),str(self.root),sha],stdout=subprocess.PIPE,
                                   text=True,env={**os.environ,bt.BUILD_WAIT_ENV:'1'})
                time.sleep(4); waiting=p.poll() is None; built=(tree/sha).exists()
            finally: stop.set(); t.join(); fcntl.flock(fh,fcntl.LOCK_UN)
        out,_=p.communicate(timeout=30)
        self.assertTrue(waiting); self.assertFalse(built)       # four times its limit later it still had not started its own build
        self.assertEqual(out.split()[1],'True')                 # the lock came free: it built then
    def test_a_builder_shows_life_and_a_build_alone_stops_when_the_tree_is_there(self):
        import fcntl, os, threading, time
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit(); lock=tree/bt.BUILD_LOCK; orig=bt.Repo.materialize; seen=[]
        lock.touch(); os.utime(lock,(1,1))
        def watched(self_, s, dest, tick):
            out=orig(self_,s,dest,tick); seen.append(time.time()-lock.stat().st_mtime); return out
        bt.Repo.materialize=watched
        try: d=repo.materialized(sha)
        finally: bt.Repo.materialize=orig
        self.assertLess(seen[0],60)                             # the build touched the lock file while it held the lock
        final=d.parent; aside=tree/'aside'; os.rename(final,aside); steps=[]
        def overtaken(self_, s, dest, tick):
            def step():
                steps.append(1)
                if len(steps)==1: os.rename(aside,final)        # another process puts the same tree in place meanwhile
                tick()
            return orig(self_,s,dest,step)
        saved=os.environ.get(bt.BUILD_WAIT_ENV); os.environ[bt.BUILD_WAIT_ENV]='0'; bt.Repo.materialize=overtaken
        try:
            with open(lock,'a') as fh:
                fcntl.flock(fh,fcntl.LOCK_EX); os.utime(lock,(1,1))
                free=threading.Timer(15,lambda: fcntl.flock(fh,fcntl.LOCK_UN)); free.start()     # a reader that never gives up must not hang the suite
                try: got=repo.materialized(sha); at=lock.stat().st_mtime
                finally: free.cancel()
        finally:
            bt.Repo.materialize=orig
            if saved is None: os.environ.pop(bt.BUILD_WAIT_ENV,None)
            else: os.environ[bt.BUILD_WAIT_ENV]=saved
        self.assertEqual(got,d); self.assertEqual(len(steps),1)                                 # it stopped there and used that tree
        self.assertEqual([x.name for x in tree.iterdir() if x.name.startswith('.tmp-')],[])     # and left nothing behind
        self.assertEqual(at,1)                                  # a build without the lock gives no sign of life for the holder
    def test_a_wait_that_is_not_a_finite_number_falls_back_to_the_git_timeout(self):
        import fcntl, shutil
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit()
        with open(tree/bt.BUILD_LOCK,'a') as fh:
            fcntl.flock(fh,fcntl.LOCK_EX)
            for v in ('nan','inf'):
                waited,built=self._timed_read(sha,**{bt.BUILD_WAIT_ENV:v,'AGENT_BOARD_GIT_TIMEOUT':'3'})
                self.assertTrue(built,v); self.assertGreaterEqual(waited,3.0,v)
                shutil.rmtree(tree/sha,ignore_errors=True)   # build again for the next value
    def test_a_lock_the_filesystem_refuses_is_not_waited_for(self):
        import errno, os, time
        if bt.fcntl is None: self.skipTest('no fcntl: no build lock')
        repo,sha,tree=self._commit(); real=bt.fcntl
        class Refusing:
            LOCK_EX=real.LOCK_EX; LOCK_NB=real.LOCK_NB; LOCK_UN=real.LOCK_UN
            @staticmethod
            def flock(fh, op): raise OSError(errno.ENOTSUP,'Operation not supported')
        saved=os.environ.get(bt.BUILD_WAIT_ENV); os.environ[bt.BUILD_WAIT_ENV]='10'; bt.fcntl=Refusing
        try:
            t=time.monotonic(); d=repo.materialized(sha); took=time.monotonic()-t
        finally:
            bt.fcntl=real
            if saved is None: os.environ.pop(bt.BUILD_WAIT_ENV,None)
            else: os.environ[bt.BUILD_WAIT_ENV]=saved
        self.assertTrue((d/bt.BASE_FILE).is_file()); self.assertLess(took,6.0)   # built at once, not after the 10 s wait
    def test_a_failed_build_leaves_no_temporary_directory(self):
        repo,sha,tree=self._commit(); orig=bt.Repo.materialize
        def stops(self_, s, dest, *_):
            dest.mkdir(parents=True); (dest/'part.json').write_text('{}'); raise RuntimeError('stopped half-way')
        bt.Repo.materialize=stops
        try:
            with self.assertRaisesRegex(RuntimeError,'half-way'): repo.materialized(sha)
        finally: bt.Repo.materialize=orig
        self.assertEqual([d.name for d in tree.iterdir() if d.name.startswith('.tmp-')],[])
        self.assertFalse((tree/sha).exists())
    def test_a_first_build_links_each_event_to_the_blob_cache(self):
        import os, shutil
        repo,sha,tree=self._commit()
        blobs=repo.cache_dir()/'blobs'; shutil.rmtree(blobs); blobs.mkdir()     # nothing decrypted yet
        d=repo.materialized(sha); rows={k:v for k,v in repo.tree(sha).items() if k.startswith('events/')}
        self.assertTrue(rows)
        for rel,blob in rows.items(): self.assertEqual(os.stat(d/rel).st_ino,os.stat(blobs/blob).st_ino,rel)   # a link, not a copy

    def test_two_threads_can_populate_the_same_blob_cache_entry(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from unittest.mock import patch

        repo, sha, _ = self._commit()
        rel, blob = next((rel, blob) for rel, blob in repo.tree(sha).items() if rel.startswith('events/'))
        cached = repo.cache_dir() / 'blobs' / blob
        expected = repo.blob(sha, rel, blob)
        cached.unlink()
        writers = Barrier(2)
        replace = bt.os.replace

        def simultaneous_replace(source, destination):
            writers.wait(timeout=10)
            replace(source, destination)

        with patch.object(bt.os, 'replace', simultaneous_replace), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: repo.blob(sha, rel, blob), range(2)))

        self.assertEqual(results, [expected, expected])
        self.assertEqual(cached.read_bytes(), expected)
        with patch.object(bt, 'git', side_effect=AssertionError('the populated cache should be reused')):
            self.assertEqual(repo.blob(sha, rel, blob), expected)

    def test_failed_blob_replacement_cleans_up_and_allows_retry(self):
        from unittest.mock import patch

        repo, sha, _ = self._commit()
        rel, blob = next((rel, blob) for rel, blob in repo.tree(sha).items() if rel.startswith('events/'))
        cached = repo.cache_dir() / 'blobs' / blob
        expected = repo.blob(sha, rel, blob)
        cached.unlink()

        with patch.object(bt.os, 'replace', side_effect=OSError('injected cache replacement failure')):
            with self.assertRaisesRegex(OSError, 'injected cache replacement failure'):
                repo.blob(sha, rel, blob)

        self.assertEqual(list(cached.parent.glob(f'{blob}*')), [])
        self.assertEqual(repo.blob(sha, rel, blob), expected)

    def test_an_unreadable_cached_blob_is_decrypted_again(self):
        import json, os
        if os.name!='posix' or os.geteuid()==0: self.skipTest('needs file modes that bind the user')
        repo,sha,tree=self._commit()
        rel,blob=next((k,v) for k,v in repo.tree(sha).items() if k.startswith('events/'))
        cached=repo.cache_dir()/'blobs'/blob; repo.blob(sha,rel,blob); os.chmod(cached,0)   # cached, then damaged
        try:
            p=repo.materialized(sha)/rel
            try: text=p.read_text()
            except PermissionError: self.fail('the tree links the unreadable cached blob as it is')
            self.assertIsInstance(json.loads(text),dict)   # the reader can open it
        finally:
            if cached.exists(): os.chmod(cached,0o600)


class LaunchCommand(unittest.TestCase):
    """A request to a role prints the CLI command that opens the worker with model, effort and config dir pinned, writes
    the hand-off text to the outbox, and --launch runs it (a stub CLI records what it got)."""
    def test_handoff_safety_stop(self):
        texts = [board.codex_handoff_text(Path('/fixture/board'), 'role-fixture-worker',
            '20990101T000000Z-codex-000001', 'fixture/spec.md', {'model': 'fixture-model', 'effort': 'high'})]
        for surface in ('desktop', 'background', 'agent'):
            texts.append(board.handoff_text(Path('/fixture/board'), 'role-fixture-worker',
                '20990101T000000Z-claude-000001', 'fixture/spec.md', 'fixture-model', 'high', surface=surface))
        for text in texts:
            self.assertIn('do not resend into the same window', text)
            self.assertIn('releases the current claim', text)
            self.assertIn('asks the owner about closing', text)
            self.assertIn('automatically retry on another model', text)

    def test_handoff_restricted_policy(self):
        # A restricted post refuses --summary and --deliverable, does not write --session-name, and needs --source, so
        # the steps the worker gets must leave the three out and name the source (measured: refused at claim, then at submit).
        rid = '20990101T000000Z-claude-000001'
        texts = [board.codex_handoff_text(Path('/fixture/board'), 'role-fixture-worker', rid, None,
            {'model': 'fixture-model', 'effort': 'high'}, policy='encrypted-metadata-only', source=Path('/fixture/src'))]
        for surface in ('desktop', 'background'):
            texts.append(board.handoff_text(Path('/fixture/board'), 'role-fixture-worker', rid, None, 'fixture-model',
                'high', surface=surface, policy='encrypted-metadata-only', source=Path('/fixture/src')))
        for text in texts:
            steps = text.split('\n2. ', 1)[1].split('\n', 2)[:2]
            for flag in ('--summary', '--session-name', '--deliverable <path>'):
                self.assertNotIn(flag + ' ', steps[0] + ' ')
            self.assertNotIn('`--deliverable <path>`', steps[1])
            self.assertIn('does not write --session-name', steps[1])
            self.assertIn('--source /fixture/src', steps[0]); self.assertIn('--source /fixture/src', steps[1])
            self.assertIn('--policy encrypted-metadata-only', steps[0])
        plain = board.handoff_text(Path('/fixture/board'), 'role-fixture-worker', rid, 'fixture/spec.md', 'fixture-model',
            'high', policy='ordinary')
        self.assertIn('--summary', plain); self.assertIn('`--deliverable <path>`', plain); self.assertNotIn('--source', plain)
        unknown = board.handoff_text(Path('/fixture/board'), 'role-fixture-worker', rid, None, 'fixture-model', 'high',
            policy='encrypted-metadata-only')
        self.assertIn('--source <the source checkout the requester named>', unknown)

    def test_plan_and_launch(self):
        import os
        td=tempfile.TemporaryDirectory(); base=Path(td.name)
        root=base/'board'; root.mkdir(); (root/'.local').mkdir()
        subprocess.run(['git','init','-q','-b','main',str(root)],check=True)
        stub=base/'claude'; stub.write_text('#!/bin/sh\nprintf \'%s\\n\' "$@" > "$STUB_OUT"; printf \'cfg=%s\\n\' "${CLAUDE_CONFIG_DIR:-}" >> "$STUB_OUT"; echo backgrounded 1234abcd\n'); stub.chmod(0o755)
        saved={k:os.environ.get(k) for k in ('AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_LAUNCH_EFFORT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_REMOTE_CONTROL','CLAUDE_EFFORT','STUB_OUT')}
        os.environ.update({'AGENT_BOARD_LAUNCH_CONFIG_DIR':'~/.claude-fixture','AGENT_BOARD_LAUNCH_MODEL':'claude-model-x','AGENT_BOARD_LAUNCH_CLI':str(stub),'CLAUDE_EFFORT':'high','STUB_OUT':str(base/'stub.out')})
        os.environ.pop('AGENT_BOARD_LAUNCH_EFFORT',None); os.environ.pop('AGENT_BOARD_LAUNCH_REMOTE_CONTROL',None)
        try:
            argv,env,line,path=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000001','p/spec.md',None,'claude-session-001')
            self.assertEqual(argv[:6],[str(stub),'--bg','--model','claude-model-x','--effort','high'])
            self.assertIn('You are the board worker for role `role-p-f`',argv[-1]); self.assertIn('spec `p/spec.md`',argv[-1])
            self.assertIn('run on claude-model-x at high effort',argv[-1])
            self.assertIn('summary in plain words',argv[-1])   # summaries are relayed to the owner: no unexplained work labels
            self.assertEqual(env['CLAUDE_CONFIG_DIR'],os.path.expanduser('~/.claude-fixture')); self.assertNotIn('CLAUDECODE',env)
            self.assertTrue(line.startswith('CLAUDE_CONFIG_DIR=')); self.assertIn('--bg --model claude-model-x --effort high --settings ',line); self.assertIn(' "$(cat ',line)
            self.assertEqual(path,root/'.local'/'outbox'/'20260101T000000Z-claude-000001.handoff.txt'); self.assertEqual(path.read_text(),argv[-1])
            # --expect-model wins over the default; no config dir → no prefix
            os.environ.pop('AGENT_BOARD_LAUNCH_CONFIG_DIR')
            argv2,env2,line2,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000002',None,'fable','claude-session-001')
            self.assertEqual(argv2[2:4],['--model','fable']); self.assertNotIn('CLAUDE_CONFIG_DIR=',line2); self.assertIn('(the request itself)',argv2[-1])
            # the claim step is the whole command (request id, and project / policy when the request carries them)
            self.assertIn('claim --root '+str(root)+' --agent claude --session role-p-f --request 20260101T000000Z-claude-000001 --session-name',argv[-1])
            argv3,_,_,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000005',None,None,'claude-session-001',project='p',policy='ordinary')
            self.assertIn('--request 20260101T000000Z-claude-000005 --project p --policy ordinary --session-name',argv3[-1])
            self.assertIn('--reply-to <your claim',argv3[-1])
            out=board.launch(argv,env); self.assertIn('backgrounded 1234abcd',out)
            got=(base/'stub.out').read_text().splitlines()
            self.assertEqual(got[:5],['--bg','--model','claude-model-x','--effort','high']); self.assertEqual(got[-1],'cfg='+os.path.expanduser('~/.claude-fixture'))
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()

    def test_worker_tree_default_main(self):
        """A background CLI worker edits the repository's own working tree on main by default: the CLI's background
        default refuses Edit/Write under the session's cwd until EnterWorktree, and a worker that had cd'd into the
        repository pushed its work to a worktree branch (measured). --worktree only when the requester asks: then the
        CLI keeps its default and the hand-off text says merging into main needs the owner's OK."""
        import os, json
        td=tempfile.TemporaryDirectory(); root=Path(td.name)/'board'; root.mkdir(); (root/'.local').mkdir()
        saved={k:os.environ.get(k) for k in ('AGENT_BOARD_LAUNCH_REMOTE_CONTROL','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_LAUNCH_CLI')}
        os.environ.pop('AGENT_BOARD_LAUNCH_REMOTE_CONTROL',None); os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-model-x'; os.environ.pop('AGENT_BOARD_LAUNCH_CLI',None)
        try:
            argv,_,_,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000011',None,None,'claude-session-001')
            self.assertEqual(json.loads(argv[argv.index('--settings')+1])['worktree'],{'bgIsolation':'none'})
            self.assertIn('do not call EnterWorktree',argv[-1]); self.assertIn('push to main',argv[-1])
            self.assertNotIn('worktree',board.launch_record(root,'20260101T000000Z-claude-000011'))
            argv2,_,_,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000012',None,None,'claude-session-001',worktree=True)
            self.assertEqual(json.loads(argv2[argv2.index('--settings')+1]),{'remoteControlAtStartup':False})
            self.assertIn('call EnterWorktree before your first edit',argv2[-1]); self.assertIn("needs the owner's OK",argv2[-1])
            self.assertTrue(board.launch_record(root,'20260101T000000Z-claude-000012')['worktree'])
            args,_=board.desktop_plan(root,'role-p-f','20260101T000000Z-claude-000013',None,None,'claude-session-001',worktree=True)
            self.assertTrue(args['use_worktree']); self.assertIn("needs the owner's OK",args['prompt'])
            self.assertNotIn('cwd',args)   # no source given = nothing to name
            src=Path(td.name)/'proj'; src.mkdir(); subprocess.run(['git','init','-q',str(src)],check=True)
            args,_=board.desktop_plan(root,'role-p-f','20260101T000000Z-claude-000014',None,None,'claude-session-001',worktree=True,source=src/'.')
            self.assertEqual(Path(args['cwd']).resolve(),src.resolve())   # the worktree is cut from the project, not the requester's folder
            self.assertIn('unless you already work in one',args['prompt'])
            args,_=board.desktop_plan(root,'role-p-f','20260101T000000Z-claude-000015',None,None,'claude-session-001',source=src)
            self.assertNotIn('cwd',args)   # no worktree asked = the session shares the requester's folder as before
            # a restricted request's summary is the engine's fixed text, so the title comes from the role (measured: every
            # restricted window was titled "Work requested." and the duplicate guard stopped the second worker)
            coarse=board.COARSE['request']
            t1,_=board.desktop_plan(root,'role-restricted-alpha','20260101T000000Z-claude-000016',None,None,'claude-session-001',
                                    summary=coarse,policy='encrypted-metadata-only')
            t2,_=board.desktop_plan(root,'role-restricted-beta','20260101T000000Z-claude-000017',None,None,'claude-session-001',
                                    summary=coarse,policy='encrypted-metadata-only')
            self.assertNotEqual(t1['title'],t2['title']); self.assertTrue(t1['title'].startswith('restricted-alpha'))
            self.assertNotIn('Work requested',t1['title']+t2['title'])
            t3,_=board.desktop_plan(root,'role-restricted-alpha','20260101T000000Z-claude-000018',None,None,'claude-session-001',
                                    title='given title',summary=coarse,policy='encrypted-metadata-only')
            self.assertTrue(t3['title'].startswith('given title'))   # --title still wins
            t4,_=board.desktop_plan(root,'role-p-f','20260101T000000Z-claude-000019',None,None,'claude-session-001',
                                    summary='ordinary task: details',policy='ordinary')
            self.assertTrue(t4['title'].startswith('ordinary task'))   # an ordinary request keeps its summary's first clause
            self.assertEqual(board.summary_title(coarse,'encrypted-metadata-only'),'')
            self.assertEqual(board.summary_title('作業の題。 続き','ordinary'),'作業の題')
            self.assertIn(' --worktree --launch',board.remote_control_fallback(root,'20260101T000000Z-claude-000013','s',None,None,True))
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()

    def test_remote_control_off_by_default(self):
        """The worker starts with Remote Control off for its session only (--settings JSON; the account's settings file
        is not touched), so it is not listed on the desktop app's Remote Control shelf; AGENT_BOARD_LAUNCH_REMOTE_CONTROL=1
        leaves the account's own setting in force."""
        import os, json, shlex
        td=tempfile.TemporaryDirectory(); root=Path(td.name)/'board'; root.mkdir(); (root/'.local').mkdir()
        saved={k:os.environ.get(k) for k in ('AGENT_BOARD_LAUNCH_REMOTE_CONTROL','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_LAUNCH_CLI')}
        os.environ.pop('AGENT_BOARD_LAUNCH_REMOTE_CONTROL',None); os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-model-x'; os.environ.pop('AGENT_BOARD_LAUNCH_CLI',None)
        try:
            in_place={'worktree':{'bgIsolation':'none'}}   # every default launch also keeps the worker in the repository's own tree
            argv,_,line,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000003',None,None,'claude-session-001')
            i=argv.index('--settings'); self.assertEqual(json.loads(argv[i+1]),{'remoteControlAtStartup':False,**in_place})
            words=shlex.split(line.split(' "$(cat ')[0]); self.assertEqual(words[words.index('--settings')+1],argv[i+1])   # the printed line passes the same JSON
            os.environ['AGENT_BOARD_LAUNCH_REMOTE_CONTROL']='1'
            argv2,_,line2,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000004',None,None,'claude-session-001')
            self.assertEqual(json.loads(argv2[argv2.index('--settings')+1]),in_place); self.assertNotIn('remoteControlAtStartup',line2)
            os.environ['AGENT_BOARD_LAUNCH_REMOTE_CONTROL']='follow'   # the Remote Control fallback line: the worker follows the requester
            argv3,_,line3,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000005',None,None,'claude-session-001')
            self.assertEqual(json.loads(argv3[argv3.index('--settings')+1]),in_place); self.assertNotIn('remoteControlAtStartup',line3)
            argv4,_,line4,_=board.launch_plan(root,'role-p-f','20260101T000000Z-claude-000006',None,None,'claude-session-001',worktree=True)
            self.assertNotIn('--settings',argv4); self.assertNotIn('--settings',line4)   # follow + worktree: nothing to override
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()


class LaunchCommandCLI(Transport):
    """The request command prints the launch line for a role address and nothing for a native one."""
    def test_request_to_role_prints_launch_line(self):
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True); self.assertEqual(p.returncode,0,p.stderr); return p.stdout
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(self.root),'--policy','encrypted-metadata-only']
        # the owner's wiring in the running shell (launch by default, its config dir) would start a real CLI here
        keys=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_EFFORT','AGENT_BOARD_LAUNCH_REMOTE_CONTROL','CLAUDE_CODE_ENTRYPOINT')
        wiring={k:os.environ.pop(k,None) for k in keys}
        saved=os.environ.get('AGENT_BOARD_LAUNCH_MODEL'); os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-model-y'
        try:
            out=cli('request',*base,'--thread','r-00112233aabb','--to','claude','--to-session','role-q-work')
            self.assertIn('受け手を起こす',out); self.assertIn('--bg --model claude-model-y',out); self.assertIn('.handoff.txt',out)
            rid=next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
            hp=board.outbox_dir(self.root)/(rid+'.handoff.txt'); self.assertTrue(hp.is_file()); self.assertIn(rid,hp.read_text())
            out2=cli('request',*base,'--thread','r-00112233aabc','--to','claude','--to-session','claude-win-other')
            self.assertNotIn('受け手を起こす',out2)
            # launch by default (owner wiring): the stub CLI is run unless --no-launch
            stub=self.base/'claude-stub'; stub.write_text('#!/bin/sh\necho backgrounded deadbeef\n'); stub.chmod(0o755)
            os.environ['AGENT_BOARD_LAUNCH_DEFAULT']='1'; os.environ['AGENT_BOARD_LAUNCH_CLI']=str(stub)
            try:
                out4=cli('request',*base,'--thread','r-00112233aabe','--to','claude','--to-session','role-q-work')
                self.assertIn('起動した: backgrounded deadbeef',out4)
                out5=cli('request',*base,'--thread','r-00112233aabf','--to','claude','--to-session','role-q-work','--no-launch')
                self.assertIn('受け手を起こす',out5); self.assertNotIn('起動した',out5)
                out6=cli('request',*base,'--thread','r-00112233aac0','--to','claude','--to-session','role-q-work','--preview')
                self.assertNotIn('起動した',out6)
            finally:
                os.environ.pop('AGENT_BOARD_LAUNCH_DEFAULT',None); os.environ.pop('AGENT_BOARD_LAUNCH_CLI',None)
            out3=cli('request',*base,'--thread','r-00112233aabd','--to','claude','--to-session','role-q-work','--preview')
            self.assertIn('受け手を起こす',out3); self.assertIn('--bg --model claude-model-y',out3); self.assertNotIn('起動した',out3)
            self.assertIn('まだ無い session',out3); self.assertNotIn('成り行き (chip の tag は推奨',out3)
            with board.snapshot(self.root,fresh=True) as snap: self.assertEqual(len([e for e in board.read(snap) if e['kind']=='request']),4)   # the two previews posted nothing
        finally:
            if saved is None: os.environ.pop('AGENT_BOARD_LAUNCH_MODEL',None)
            else: os.environ['AGENT_BOARD_LAUNCH_MODEL']=saved
            os.environ.update({k:v for k,v in wiring.items() if v is not None})

    def test_restricted_request_spec_local(self):
        """--spec-local names the spec in the worker's hand-off and the local launch record, never in the post (a restricted
        post refuses --reference): before it, every restricted hand-off said `(the request itself)` and was rewritten by hand."""
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args, ok=True):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            if ok: self.assertEqual(p.returncode,0,p.stderr)
            return p
        spec=self.base/'worker-spec-fixture.md'; spec.write_text('fixture spec\n')
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(self.root),'--policy','encrypted-metadata-only']
        keys=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_EFFORT',
              'AGENT_BOARD_LAUNCH_REMOTE_CONTROL','AGENT_BOARD_LAUNCH_SURFACE','AGENT_BOARD_LAUNCH_MODEL','CLAUDE_CODE_ENTRYPOINT')
        wiring={k:os.environ.pop(k,None) for k in keys}; os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-model-y'
        try:
            out=cli('request',*base,'--thread','r-00112233aac1','--to','claude','--to-session','role-q-work','--spec-local',str(spec)).stdout
            rid=next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
            hand=(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text()
            self.assertIn(f'spec `{spec.resolve()}`',hand); self.assertNotIn('(the request itself)',hand)
            self.assertEqual(board.launch_record(self.root,rid)['spec'],str(spec.resolve()))
            with board.snapshot(self.root,fresh=True) as snap:
                req=next(e for e in board.read(snap) if e['event_id']==rid)
            self.assertNotIn(spec.name,json.dumps(req,ensure_ascii=False,default=str))   # the path is not in the post
            # a later `launch --request` (no --spec-local) takes the spec from this machine's launch record
            (board.outbox_dir(self.root)/(rid+'.handoff.txt')).unlink()
            cli('launch',*base[:6],'--request',rid,'--surface','background')
            self.assertIn(f'spec `{spec.resolve()}`',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())
            # refused: a file that is not there, and a command that has no hand-off
            bad=cli('request',*base,'--thread','r-00112233aac2','--to','claude','--to-session','role-q-work',
                    '--spec-local',str(self.base/'no-such-spec.md'),ok=False)
            self.assertNotEqual(bad.returncode,0); self.assertIn('no such file',bad.stderr)
            bad2=cli('note',*base,'--request',rid,'--spec-local',str(spec),ok=False)
            self.assertNotEqual(bad2.returncode,0); self.assertIn('request and launch only',bad2.stderr)
        finally:
            os.environ.pop('AGENT_BOARD_LAUNCH_MODEL',None)
            os.environ.update({k:v for k,v in wiring.items() if v is not None})

    def test_request_desktop_above_own_effort_says_so_before_the_arguments(self):
        """A desktop request asking an effort above the requester's own (the Bash env CLAUDE_EFFORT) says so, with the
        setter to call right after the start, before the start_session arguments: the start lowers it without a word."""
        import sys, os
        src=self.base/'qproj'
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        env={k:v for k,v in os.environ.items() if not k.startswith('AGENT_BOARD_LAUNCH') and k!='CLAUDE_CODE_ENTRYPOINT'}
        env['CLAUDE_EFFORT']='xhigh'
        p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'request','--root',str(self.root),'--agent','claude',
                          '--session','claude-win-9','--source',str(src),'--policy','ordinary','--project','qproj',
                          '--summary','重い検算を頼む。 仕様 = 参照','--acceptance','検算の結果','--thread','2026-01-01-heavy-a',
                          '--to','claude','--to-session','role-qproj-heavy','--expect-model','claude-opus-5-5','--effort','max',
                          '--reason','式を導出から確かめる','--surface','desktop','--title','重い検算'],capture_output=True,text=True,env=env)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('effort max は、 依頼元 (この session) の effort xhigh より高い',p.stdout)
        self.assertIn('set_session_effort(session_id=<返りの local_…>, effort=max)',p.stdout)
        self.assertLess(p.stdout.index('⚠️ この依頼の effort max'),p.stdout.index('desktop app の session として起こす'))

    def test_reviewer_handover_notice_only_on_policy_file_requests(self):
        """A request's reviewer outside the owner's delegation gets the one-line notice only on an implementation of a
        committed policy file (the board refuses approve-edit for any other request, whatever the reviewer, and this
        board's default reviewer role is outside the delegation on purpose): no notice on other stages or for a role
        that may approve. A later `handover --role reviewer` reads the request's stage the same way."""
        import sys, os
        script=board.ENGINE/'board.py'
        env=dict(os.environ,**{board.DELEGATION_CMD_ENV:delegation_stub(['role-qproj-chore-reviewer'])})
        env.pop('AGENT_BOARD_DEFAULT_REVIEWER',None)
        def run(*args):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True,env=env)
            self.assertEqual(p.returncode,0,p.stderr); return p
        src=self.base/'qproj'
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
              '--project','qproj','--summary','通知の形を確かめる','--acceptance','行が出る','--to','codex','--to-session','codex-cli-9']
        impl=('--stage','implement','--policy-ref','qproj/plans/p.md')
        p1=run('request',*base,'--thread','2026-01-01-notice-a','--reviewer','role-qproj-owner-review',*impl)
        self.assertIn('承認を書ける役でない',p1.stderr)
        p2=run('request',*base,'--thread','2026-01-01-notice-b','--reviewer','role-qproj-owner-review','--stage','exempt','--stage-reason','1: x')
        self.assertNotIn('承認を書ける役でない',p2.stderr)
        p3=run('request',*base,'--thread','2026-01-01-notice-c','--reviewer','role-qproj-chore-reviewer',*impl)
        self.assertNotIn('承認を書ける役でない',p3.stderr)
        rid=next(l.split('=',1)[1] for l in p3.stdout.splitlines() if l.startswith('event_id='))
        p4=run('handover','--root',str(self.root),'--agent','claude','--session','role-qproj-chore-reviewer','--source',str(src),
               '--policy','ordinary','--project','qproj','--thread','2026-01-01-notice-c','--request',rid,'--role','reviewer',
               '--to','claude','--to-session','role-qproj-owner-review','--summary','検収を渡す')
        self.assertIn('承認を書ける役でない',p4.stderr)

    def test_request_desktop_surface_prints_start_session_arguments(self):
        """--surface desktop (or the owner's env default) prints the desktop app's start_session arguments = model, effort,
        a title with the task first and the model last, the hand-off with step 0 = and writes them and the launch record
        to the outbox. It never runs the CLI, even when the owner's wiring launches by default."""
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True); self.assertEqual(p.returncode,0,p.stderr); return p.stdout
        src=self.base/'qproj'   # an ordinary post needs an unencrypted git source (the fixture board is encrypted)
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
              '--project','qproj','--summary','画面が崩れる不具合を直す。 仕様 = 参照','--acceptance','直った commit']
        keys=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_EFFORT',
              'AGENT_BOARD_LAUNCH_REMOTE_CONTROL','AGENT_BOARD_LAUNCH_SURFACE','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_DEFAULT_REVIEWER','CLAUDE_CODE_ENTRYPOINT')
        wiring={k:os.environ.pop(k,None) for k in keys}
        stub=self.base/'claude-stub'; stub.write_text('#!/bin/sh\necho backgrounded deadbeef\n'); stub.chmod(0o755)
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_LAUNCH_CLI':str(stub),'AGENT_BOARD_LAUNCH_EFFORT':'high'})
        try:
            out=cli('request',*base,'--thread','2026-01-01-screen-a','--to','claude','--to-session','role-qproj-screen','--expect-model','claude-fable-5-1',
                    '--surface','desktop','--title','画面が崩れる')
            self.assertIn('desktop app の session として起こす',out); self.assertNotIn('起動した',out)
            rid=next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
            args=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())
            self.assertEqual((args['model'],args['effort'],args['name'],args['initiation']),('claude-fable-5-1','high','screen','user_asked'))
            self.assertEqual(args['title'],'画面が崩れる [fable]'); self.assertFalse(args['use_worktree'])
            self.assertIn('0. First run',args['prompt']); self.assertIn('must run on claude-fable-5-1 at high effort',args['prompt'])
            # step 0 compares the record with the asked values and, on a mismatch, sends the requester a line before stopping
            # (a clicked card has no watch, and the requester sleeps through a child's turn end while other children run)
            self.assertIn('self --expect-model claude-fable-5-1 --expect-effort high',args['prompt'])
            self.assertIn('first send the line it prints to the session that started you',args['prompt'])
            self.assertIn('本人が押す card',out); self.assertIn('go 待ち',out)
            self.assertGreaterEqual(len(args['background']),80)
            rec=board.launch_record(self.root,rid); self.assertEqual((rec['surface'],rec['model'],rec['effort']),('desktop','claude-fable-5-1','high'))
            self.assertFalse(rec['detach']); self.assertNotIn('detach_session',out)   # stays the requester's child by default
            self.assertIn('子のまま並ぶ',out); self.assertIn('--detach',out)
            self.assertIn('子の判断・承認・検収の問いは依頼元が検収で決め',out); self.assertNotIn('取り次がない',out)   # the requester takes the child's questions; the owner hears a question once
            fb=next(l for l in out.splitlines() if 'AGENT_BOARD_LAUNCH_REMOTE_CONTROL=follow' in l)   # start_session refused under Remote Control
            self.assertIn(f'launch --root {self.root} --agent claude --session claude-win-9 --request {rid} --surface background',fb)
            self.assertIn('--expect-model claude-fable-5-1 --effort high --launch',fb)
            ran=subprocess.run(fb.strip(),shell=True,capture_output=True,text=True)   # the line runs as printed (stub CLI)
            self.assertEqual(ran.returncode,0,ran.stderr); self.assertIn('起動した',ran.stdout); self.assertNotIn('remoteControlAtStartup',ran.stdout)
            self.assertEqual(board.launch_record(self.root,rid)['surface'],'background')
            self.assertIn('Send questions of judgment, approval or acceptance to the requester',args['prompt'])   # the requester decides them at review
            self.assertIn('not to the owner in this window',args['prompt']); self.assertNotIn('Ask the owner for any approval',args['prompt'])
            self.assertIn('the permission check holds until the owner approves it in this session',args['prompt'])   # a relayed approval does not reach the worker's session
            # a protected file the rule guard stops: the owner answers in the requester's window, the worker applies with that answer
            self.assertIn("--owner-session claude:<the requester's session id> --quote '<the owner's words>'",args['prompt'])
            # ... the reviewer's approval is named only for an implementation of a committed policy file (StageAndApproverRole):
            # this request has no stage mark, so the board would refuse the approval and the owner's way is the one named
            self.assertNotIn('--reviewer-approval <event id>',args['prompt']); self.assertIn('the board refuses the reviewer',args['prompt'])
            self.assertIn('do not list them in your replies here',args['prompt'])   # one question in one window
            self.assertIn("is not applied on another window's answer",args['prompt'])   # CLAUDE.md, permissions, config stay where the owner speaks
            self.assertNotIn('guard.py',args['prompt'])   # the hand-off names no guard file (naming one in board.py would lock the whole file)
            os.environ['AGENT_BOARD_LAUNCH_SURFACE']='desktop'   # the owner's default chooses the surface as well
            out2=cli('request',*base,'--thread','2026-01-01-screen-b','--to','claude','--to-session','role-qproj-other')
            self.assertIn('desktop app の session として起こす',out2); self.assertNotIn('起動した',out2)
            rid2=next(l.split('=',1)[1] for l in out2.splitlines() if l.startswith('event_id='))
            self.assertTrue(json.loads((board.outbox_dir(self.root)/(rid2+'.start_session.json')).read_text())['title'].startswith('画面が崩れる不具合を直す'))
            out4=cli('request',*base,'--thread','2026-01-01-screen-d','--to','claude','--to-session','role-qproj-fourth','--nested')
            rid4=next(l.split('=',1)[1] for l in out4.splitlines() if l.startswith('event_id='))
            self.assertFalse(board.launch_record(self.root,rid4)['detach']); self.assertNotIn('detach_session',out4)   # --nested = the default, still accepted
            outd=cli('request',*base,'--thread','2026-01-01-screen-detach','--to','claude','--to-session','role-qproj-detached','--detach')
            ridd=next(l.split('=',1)[1] for l in outd.splitlines() if l.startswith('event_id='))
            self.assertTrue(board.launch_record(self.root,ridd)['detach']); self.assertIn('detach_session(<local_…>)',outd)   # detached only when asked
            self.assertNotIn('子のまま並ぶ',outd)
            out5=cli('request',*base,'--thread','2026-01-01-screen-e','--to','claude','--to-session','role-qproj-fifth','--surface','agent')
            rid5=next(l.split('=',1)[1] for l in out5.splitlines() if l.startswith('event_id='))
            self.assertIn('Agent tool',out5); self.assertNotIn('起動した',out5); self.assertNotIn('start_session',out5)
            self.assertEqual(board.launch_record(self.root,rid5)['surface'],'agent')
            out3=cli('request',*base,'--thread','2026-01-01-screen-c','--to','claude','--to-session','role-qproj-third','--surface','background')
            self.assertIn('起動した: backgrounded deadbeef',out3)   # --surface background overrides the default
            os.environ.pop('AGENT_BOARD_LAUNCH_SURFACE',None); os.environ['CLAUDE_CODE_ENTRYPOINT']='claude-desktop'
            out6=cli('request',*base,'--thread','2026-01-01-screen-f','--to','claude','--to-session','role-qproj-sixth')
            self.assertIn('desktop app の session として起こす',out6)   # owner board + desktop requester, no env: desktop
            os.environ['CLAUDE_CODE_ENTRYPOINT']='cli'
            out7=cli('request',*base,'--thread','2026-01-01-screen-g','--to','claude','--to-session','role-qproj-seventh')
            self.assertIn('起動した',out7); self.assertNotIn('desktop app の session',out7)   # a terminal requester: CLI line
            self.assertEqual(board.launch_record(self.root,next(l.split('=',1)[1] for l in out3.splitlines() if l.startswith('event_id=')))['surface'],'background')
        finally:
            for k in keys: os.environ.pop(k,None)
            os.environ.update({k:v for k,v in wiring.items() if v is not None})


class CodexLaunchCLI(Transport):
    """A request to a Codex role starts its worker so the owner sees it in the Codex app (CONTRACT.md#codex-worker-launch):
    the launcher's line with model, effort, cwd and machine pinned, written into the request's details; a launch note on
    the request stops a second launch; a request for another machine is not started here; the headless `codex exec`
    only with a reason. Measured: a `codex exec` worker was listed nowhere in the app, and a session on the wrong machine
    started it before the owner's machine did."""
    KEYS=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_EFFORT',
          'AGENT_BOARD_LAUNCH_SURFACE','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_DEFAULT_REVIEWER','CLAUDE_CODE_ENTRYPOINT',
          'AGENT_BOARD_CODEX_LAUNCHER','AGENT_BOARD_CODEX_MODEL','AGENT_BOARD_CODEX_EFFORT','CODEX_HOME')

    def test_codex_review_preflight_refuses_unstaffed_role_before_publication(self):
        import os, sqlite3, subprocess, sys
        need_companions(self, 'lib/codex_threads.py')

        parent='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        project=self.base/'example'
        if not project.exists():
            subprocess.run(['git','init','-q','-b','main',str(project)],check=True)
        home=self.base/'codex-review-home'
        home.mkdir()
        with sqlite3.connect(home/'state_5.sqlite') as db:
            db.execute('CREATE TABLE threads (id TEXT, archived INTEGER, source TEXT)')
            db.execute('INSERT INTO threads VALUES (?,?,?)',(parent,0,'vscode'))
        env=dict(os.environ, CODEX_THREAD_ID=parent, CODEX_HOME=str(home), CODEX_SQLITE_HOME=str(home),
                 AGENT_BOARD_DEFAULT_REVIEWER='role-<project>-owner-review')
        command=[sys.executable,str(board.ENGINE/'board.py'),'request','--root',str(self.root),
                 '--agent','codex','--session',parent,'--source',str(project),'--project','example',
                 '--policy','ordinary','--to','codex','--to-session','role-example-worker',
                 '--expect-model','gpt-fixture','--effort','xhigh','--git-delivery','read-only','--no-launch','--not-blind',
                 '--summary','A fictional work item','--acceptance','Review the fictional result']
        with board.snapshot(self.root,fresh=True) as dest:
            original=list(board.read(dest))
        denied=subprocess.run([*command,'--thread','2026-01-01-missing-reviewer','--reviewer','role-example-empty-reviewer'],
                              env=env,capture_output=True,text=True)
        self.assertEqual(denied.returncode,1,denied.stdout+denied.stderr)
        self.assertIn('検収役の実窓を確認できません',denied.stderr)
        with board.snapshot(self.root,fresh=True) as dest:
            self.assertEqual(list(board.read(dest)),original)

        with sqlite3.connect(home/'state_5.sqlite') as db:
            db.execute("UPDATE threads SET source='exec' WHERE id=?",(parent,))
        headless=subprocess.run([*command,'--thread','2026-01-01-headless-reviewer'],env=env,capture_output=True,text=True)
        self.assertIn('検収役の実窓を確認できません',headless.stderr)
        with sqlite3.connect(home/'state_5.sqlite') as db:
            db.execute("UPDATE threads SET source='vscode' WHERE id=?",(parent,))
        ready=subprocess.run([*command,'--thread','2026-01-01-reachable-reviewer'],env=env,capture_output=True,text=True)
        self.assertEqual(ready.returncode,0,ready.stdout+ready.stderr)
        self.assertIn('role-example-owner-review',ready.stdout)
        self.assertNotIn('起動した:',ready.stdout)
        request_id=next(line.split('=',1)[1] for line in ready.stdout.splitlines() if line.startswith('event_id='))
        operator='cccccccc-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        late=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'launch','--root',str(self.root),
                             '--agent','codex','--session',operator,'--request',request_id],
                            env=dict(env,CODEX_THREAD_ID=operator,CODEX_HOME=str(self.base/'empty-codex-home')),
                            capture_output=True,text=True)
        self.assertEqual(late.returncode,1,late.stdout+late.stderr)
        self.assertIn('検収役の実窓を確認できません',late.stderr)

    def test_first_blocker_for_ordinary_owner_role_prints_requester_route(self):
        from unittest.mock import Mock, patch

        parent='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        worker='bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        role='role-example-owner-review'
        req=event('request',0,agent='codex')
        req['actor'].update(session_id=parent,instance='codex@'+board.this_host())
        req['assignee']={'agent':'codex','session_id':worker}
        hand=event('handover',1,agent='codex',reply=req)
        hand['actor'].update(req['actor'])
        hand.update(handover_role='reviewer',target={'agent':'codex','session_id':role})
        claim=event('claim',2,agent='codex')
        blocker=event('blocker',3,agent='codex',reply=claim)
        for e in (req,hand,claim,blocker):
            e['request_id']=req['event_id']
        for e in (claim,blocker):
            e['actor']['session_id']=worker
        reader=Mock()
        reader.resolve.side_effect=lambda token: token if token == parent else None
        reader.held_lock_ids.return_value={parent}
        reader.thread_rows.return_value=[{'id':parent,'archived':0}]
        reader.queue_hint.return_value='fictional-queue-command'
        with patch.object(board,'_codex_threads',return_value=reader):
            hint=board.counterpart_note(('codex',worker),blocker,[req,hand,claim],root=self.root)
            self.assertIsNotNone(hint)
            self.assertIn('fictional-queue-command',hint)
            args=reader.queue_hint.call_args.args
            self.assertEqual(args[0],parent)
            self.assertIn('--session '+role,args[1])
            req['details']='review-separate: yes'
            reader.queue_hint.reset_mock()
            self.assertIsNone(board.counterpart_note(('codex',worker),blocker,[req,hand,claim],root=self.root))
            reader.queue_hint.assert_not_called()

    def test_independent_codex_review_requires_another_open_window(self):
        from unittest.mock import patch

        parent='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        reviewer='bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        req=event('request',0,agent='codex')
        req['actor'].update(session_id=parent,instance='codex@'+board.this_host())
        req['details']='launch-surface: codex-app\nreview-separate: yes'
        cfg={'audience':'owner'}
        with patch.object(board,'review_window_open',return_value=True):
            with self.assertRaisesRegex(ValueError,'独立検収'):
                board.require_codex_launch_reviewer(cfg,[],req,{'agent':'codex','session_id':parent},NOW)
            board.require_codex_launch_reviewer(cfg,[],req,{'agent':'codex','session_id':reviewer},NOW)
        with patch.object(board,'review_window_open',return_value=False):
            with self.assertRaisesRegex(ValueError,'検収役の実窓'):
                board.require_codex_launch_reviewer(cfg,[],req,{'agent':'codex','session_id':reviewer},NOW)

    def test_independent_codex_review_resolves_active_standing_window(self):
        from unittest.mock import patch

        requester='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        reviewer='bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        host='codex@'+board.this_host()
        role={'agent':'codex','session_id':'role-example-desk-reviewer'}
        thread='2026-01-01-example-reviewer-standing-fixture'
        standing=event('request',0,agent='codex',thread=thread)
        standing['actor'].update(instance=host,session_id=requester)
        standing.update(assignee=role,request_id=standing['event_id'])
        claim=event('claim',1,agent='codex',thread=thread)
        claim.update(request_id=standing['event_id'])
        claim['actor'].update(role,instance=host,task=f'{reviewer} (fixture)')
        req=event('request',3,agent='codex')
        req['actor'].update(instance=host,session_id=requester)
        req['details']='launch-surface: codex-app\nreview-separate: yes'
        cfg={'audience':'owner'}
        with patch.object(board,'review_window_open',return_value=True) as is_open:
            board.require_codex_launch_reviewer(cfg,[standing,claim],req,role,NOW+dt.timedelta(seconds=5))
            is_open.assert_called_once_with('codex',reviewer,current_requester=False)
            with self.assertRaisesRegex(ValueError,'検収役の実窓'):
                board.require_codex_launch_reviewer(cfg,[standing],req,role,NOW+dt.timedelta(seconds=5))

    def test_other_product_cannot_reserve_codex_app_review(self):
        req=event('request',0,agent='codex')
        req['details']='launch-surface: codex-app'
        req['actor']['session_id']='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        hand=event('handover',1,agent='codex',reply=req)
        hand['actor'].update(req['actor'])
        hand.update(handover_role='reviewer',target={'agent':'codex','session_id':'role-example-owner-review'})
        claim=event('claim',2)
        sub=event('submit',3,reply=claim)
        wrong=event('note',4,agent='claude',reply=req)
        wrong['summary']=board.PICKUP+' review coordination on a different product'
        right=event('note',5,agent='codex',reply=req)
        right['actor'].update(req['actor'])
        right['summary']=board.PICKUP+' review on the assigned product'
        for e in (req,hand,claim,sub,wrong,right):
            e['request_id']=req['event_id']
        for e in (req,hand,claim,sub):
            board.post(self.root,e)
        with self.assertRaisesRegex(board.PickupTaken,'検収役を正式に移し'):
            board.post(self.root,wrong)
        with board.snapshot(self.root,fresh=True) as dest:
            self.assertIsNone(board.live_pickup(board.read(dest),req['event_id']))
        board.post(self.root,right)

    def test_wrap_ready_reads_only_status_from_the_synced_board(self):
        import os, sqlite3, sys
        need_companions(self, 'lib/codex_threads.py', 'codex-app-launch.py')

        native='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        role={'agent':'codex', 'session_id':'role-example-worker'}
        home=self.base/'codex-home'
        home.mkdir()
        db_path=home/'state_5.sqlite'
        with sqlite3.connect(db_path) as db:
            db.execute('CREATE TABLE threads (id TEXT, model TEXT, reasoning_effort TEXT)')
            db.execute('INSERT INTO threads VALUES (?,?,?)',(native,'gpt-6.2-astra','xhigh'))
        env=dict(os.environ,CODEX_HOME=str(home),CODEX_SQLITE_HOME=str(home),CODEX_THREAD_ID=native)
        reviewer={'agent':'claude','session_id':'role-example-reviewer'}
        r=event('request',0)
        handover=event('handover',1,agent='claude',reply=r)
        handover.update(handover_role='reviewer',target=reviewer)
        c=event('claim',2)
        blocker=event('blocker',3,reply=c)
        note=event('note',4,agent='claude',reply=blocker)
        answer=event('update',5,agent='claude',reply=blocker)
        sub=event('submit',6,reply=c)
        accepted=event('accept',7,agent='claude',reply=sub)
        r['assignee']=role
        for e in (c,sub):
            e['actor'].update(role,task=f'{native[:8]} (gpt-6.2-astra)')
        blocker['actor'].update(c['actor'])
        for e in (answer,accepted):
            e['actor'].update(reviewer)
        command=[sys.executable,str(board.ENGINE/'board.py'),'show','--root',str(self.root),'--agent','codex',
                 '--session',role['session_id'],'--request',r['event_id'],'--sync','--wrap-ready']

        def check_ready(expected, input_env=env):
            p=subprocess.run(command,env=input_env,capture_output=True,text=True)
            self.assertEqual(p.returncode,expected,p.stdout+p.stderr)
            self.assertEqual('✅' in p.stdout,expected==0)
            # 3 = read, work remains: the wrap goes on and only the closing waits. 1 = unread: the wrap goes on too.
            self.assertEqual('締め (wrap) は始めてよい' in p.stdout+p.stderr,expected in (1,3))
            self.assertEqual('この窓を閉じるのはまだです' in p.stdout,expected==3)
            self.assertNotIn(r['summary'],p.stdout+p.stderr)
            self.assertNotIn(r['acceptance'],p.stdout+p.stderr)
            self.assertNotIn(blocker['summary'],p.stdout+p.stderr)
            self.assertNotIn(note['summary'],p.stdout+p.stderr)
            return p.stdout+p.stderr

        def check_model(model, expected):
            launcher=board.ENGINE.parent.parent/'claude-config'/'scripts'/'codex-app-launch.py'
            p=subprocess.run([sys.executable,str(launcher),'check-self','--model',model,'--effort','xhigh'],
                             env=env,capture_output=True,text=True)
            self.assertEqual(p.returncode,expected,p.stdout+p.stderr)
            self.assertEqual('✅' in p.stdout,expected==0)

        for e in (r,handover,c,blocker,note): board.post(self.root,e)
        blocked=check_ready(3)
        self.assertIn('相談待ち',blocked)
        self.assertIn(f"update --request {r['event_id']} --reply-to {blocker['event_id']}"
                      " --agent claude --session role-example-reviewer",blocked)
        self.assertNotIn(blocker['event_id'],check_ready(1,dict(env,CODEX_THREAD_ID='bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee')))
        board.post(self.root,answer)
        self.assertNotIn('相談待ち',check_ready(3))
        board.post(self.root,sub,ack_receipt={'base':c['event_id'],'ids':[note['event_id'],answer['event_id']]})
        check_model('gpt-6.2-astra',0)
        submitted=check_ready(3)
        self.assertIn('確認待ち',submitted)
        self.assertIn(sub['event_id'],submitted)
        self.assertIn(reviewer['session_id'],submitted)
        board.post(self.root,accepted)
        with sqlite3.connect(db_path) as db:
            db.execute('UPDATE threads SET model=? WHERE id=?',('gpt-6.2-sol',native))
        check_ready(0)
        check_model('gpt-6.2-sol',0)
        check_model('gpt-6.2-astra',1)
        with sqlite3.connect(db_path) as db:
            db.execute('UPDATE threads SET reasoning_effort=? WHERE id=?',('high',native))
        check_model('gpt-6.2-sol',1)
        check_ready(1,dict(env,CODEX_THREAD_ID='bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'))
        next_request=event('request',8,thread='2026-09-06-next-wrap-fixture')
        next_request.update(request_id=next_request['event_id'],assignee=role)
        board.post(self.root,next_request)
        self.assertIn(next_request['event_id'],check_ready(3))

    def test_codex_role_request_launch_host_and_relaunch(self):
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args, ok=True):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            if ok: self.assertEqual(p.returncode,0,p.stderr)
            return p
        def rid_of(out): return next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
        src=self.base/'qproj'
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
              '--project','qproj','--summary','表の崩れを直す。 仕様 = 参照','--acceptance','直った commit']
        wiring={k:os.environ.pop(k,None) for k in self.KEYS}
        log=self.base/'stub-argv.jsonl'; stub=self.base/'codex-launch-stub.py'
        stub.write_text('import json,sys\nopen(%r,"a").write(json.dumps(sys.argv[1:])+"\\n")\n'
                        'print(json.dumps({"thread_id":"01bbbbbb-0000-7000-8000-000000000002","host":"fixture","model":"gpt-fixture",'
                        '"effort":"xhigh","revealed":True,"instruction_sources":[]}))\n' % str(log))
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_CODEX_LAUNCHER':str(stub),'AGENT_BOARD_CODEX_MODEL':'gpt-fixture',
                           'AGENT_BOARD_CODEX_EFFORT':'xhigh','CODEX_HOME':str(self.base/'no-codex-home')})
        calls=lambda: log.read_text().splitlines() if log.exists() else []
        try:
            out=cli('request',*base,'--thread','2026-01-01-codex-a','--to','codex','--to-session','role-qproj-table',
                    '--launch-writable-root',str(src/'.git')).stdout
            self.assertIn('Codex アプリに出る形で起こす',out); self.assertIn('起動した: Codex thread 01bbbbbb',out)
            rid=rid_of(out); argv=json.loads(calls()[-1])
            self.assertEqual(argv[0],'start')
            for flag,val in (('--model','gpt-fixture'),('--effort','xhigh'),('--host',board.this_host())):
                self.assertEqual(argv[argv.index(flag)+1],val)
            self.assertIn('--network',argv); self.assertEqual(argv.count('--writable-root'),4)
            self.assertIn(str(src/'.git'),argv)   # the named work repo Git dir plus the board's own roots
            # the app runs the thread with its own sandbox (no network): the board's commands run outside it by a Codex rule
            self.assertEqual(argv[argv.index('--allow-board-engine')+1],str((board.ENGINE/'board.py').resolve()))
            self.assertEqual(argv[argv.index('--name')+1],'表の崩れを直す')   # no --title: the summary's first clause
            hand=Path(argv[argv.index('--prompt-file')+1]).read_text()
            self.assertIn('--agent codex --session role-qproj-table',hand); self.assertIn('check-self --model gpt-fixture --effort xhigh',hand)
            self.assertIn('blocker',hand)   # questions for the requester go to the board: the requester reads the board, not the app
            self.assertIn('Run each board command on its own',hand)
            self.assertIn('no `$` expansion',hand)   # measured: a claim with ${CODEX_THREAD_ID:0:8} stayed in the sandbox
            self.assertNotIn('chars of $CODEX_THREAD_ID>',hand)
            self.assertIn('follow the Git delivery instructions for this request',hand)
            # --title names the thread (measured: it was ignored for a Codex role) and travels in details for `launch`
            outt=cli('request',*base,'--thread','2026-01-01-codex-t','--to','codex','--to-session','role-qproj-titled',
                     '--title','表の崩れの修正 (第 2 版)','--launch-writable-root',str(src/'.git')).stdout
            argt=json.loads(calls()[-1]); self.assertEqual(argt[argt.index('--name')+1],'表の崩れの修正 (第 2 版)')
            with board.snapshot(self.root,fresh=True) as snap: est=board.read(snap)
            self.assertEqual(board.parse_codex_details(next(e for e in est if e['event_id']==rid_of(outt))['details'])['title'],'表の崩れの修正 (第 2 版)')
            log.write_text('\n'.join(calls()[:1])+'\n')   # the later counts assume one start so far
            with board.snapshot(self.root,fresh=True) as snap: es=board.read(snap)
            f=board.parse_codex_details(next(e for e in es if e['event_id']==rid)['details'])
            self.assertEqual((f['model'],f['effort'],f['surface']),('gpt-fixture','xhigh','codex-app')); self.assertTrue(board.same_host(f['host'],board.this_host()))
            self.assertEqual(len(board.codex_launched(es,rid)),1)   # the launch note other machines read
            p=cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn('起動済み',p.stderr); self.assertEqual(len(calls()),1)
            # printed only (--no-launch), then started by `launch` on this machine, once
            out1=cli('request',*base,'--thread','2026-01-01-codex-b','--to','codex','--to-session','role-qproj-later','--no-launch',
                     '--git-delivery','requester').stdout
            self.assertIn('Codex アプリに出る形で起こす',out1); self.assertNotIn('起動した',out1); self.assertEqual(len(calls()),1)
            out1b=cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid_of(out1)).stdout
            self.assertIn('起動した: Codex thread',out1b); self.assertEqual(len(calls()),2)
            self.assertIn('起動済み',cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid_of(out1),ok=False).stderr)
            # a request for another machine is not started here, and `launch` here refuses it
            out2=cli('request',*base,'--thread','2026-01-01-codex-c','--to','codex','--to-session','role-qproj-other','--launch-host','fixture-other-mac',
                     '--launch-writable-root',str(src/'.git')).stdout
            self.assertIn('ここでは起こさない',out2); self.assertNotIn('起動した',out2); self.assertEqual(len(calls()),2)
            p=cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid_of(out2),ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn('fixture-other-mac',p.stderr); self.assertEqual(len(calls()),2)
            self.assertNotIn(' --prompt-file ',out2)
            # the headless `codex exec` only with a reason, and never started by the board
            p=cli('request',*base,'--thread','2026-01-01-codex-d','--to','codex','--to-session','role-qproj-third','--surface','background',ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn('--headless-reason',p.stderr)
            out3=cli('request',*base,'--thread','2026-01-01-codex-e','--to','codex','--to-session','role-qproj-fourth','--surface','background',
                     '--headless-reason','fixture: この機械に Codex アプリが無い','--git-delivery','read-only').stdout
            self.assertIn('CODEX_EXEC_REASON=',out3); self.assertIn(' exec ',out3); self.assertEqual(len(calls()),2)
            parent = '01000000-0000-7000-8000-000000000001'
            small = [*base]
            small[small.index('--agent')+1] = 'codex'
            small[small.index('--session')+1] = parent
            small[small.index('--summary')+1] = '表の一箇所の値を照合する'
            small[small.index('--acceptance')+1] = '親がこのターンで使う照合の答え'
            request = ['request',*small,'--thread','2026-01-01-codex-small',
                       '--to','codex','--to-session','role-qproj-small','--surface','agent']
            self.assertIn('--reason',cli(*request,ok=False).stderr)
            report = cli(*request,'--reason','返事に使う値を1つ確認').stdout
            small_id = rid_of(report)
            record = board.launch_record(self.root,small_id)
            self.assertEqual((record['surface'],record['requester']),('agent',parent))
            handoff = (board.outbox_dir(self.root)/(small_id+'.handoff.txt')).read_text(encoding='utf-8')
            import hashlib
            self.assertEqual(record['handoff_sha256'],hashlib.sha256(handoff.encode()).hexdigest())
            self.assertTrue(handoff.startswith(f'Codex same-turn board check {small_id}.'))
            self.assertEqual(len(calls()),2)
            refused = cli('launch','--root',str(self.root),'--agent','codex','--session',parent,
                          '--request',small_id,ok=False)
            self.assertNotEqual(refused.returncode,0)
            self.assertIn('小さな照合',refused.stderr)
            self.assertEqual(len(calls()),2)
            # Codex's visible worker uses the default route; launch flags are for Codex roles only.
            self.assertNotEqual(cli('request',*base,'--thread','2026-01-01-codex-f','--to','codex','--to-session','role-qproj-fifth','--surface','desktop',ok=False).returncode,0)
            self.assertNotEqual(cli('request',*base,'--thread','2026-01-01-codex-g','--to','claude','--to-session','role-qproj-sixth','--launch-host','x',ok=False).returncode,0)
        finally:
            for k in self.KEYS: os.environ.pop(k,None)
            os.environ.update({k:v for k,v in wiring.items() if v is not None})

    def test_launch_reports_each_protected_git_directory(self):
        from unittest.mock import patch
        worktree=self.base/'worker copy'
        board.run(self.root,'worktree','add','-q','--detach','--no-checkout',str(worktree))
        git_dir,common_dir=board.run(worktree,'rev-parse','--path-format=absolute',
                                     '--git-dir','--git-common-dir').stdout.decode().splitlines()
        rid='20260101T000000Z-codex-11'
        settings={'cwd':str(worktree),'host':board.this_host()}
        def plan(roots, **fields):
            return board.codex_plan(self.root,'role-example-worker',rid,None,
                                    dict(settings,**{'writable-root':roots},**fields),
                                    project='fixture-project',policy='ordinary')
        for given,missing in ((common_dir,git_dir),(git_dir,common_dir)):
            with self.subTest(missing=missing):
                with self.assertRaisesRegex(ValueError, 'Git delivery worker') as error:
                    plan([given])
                self.assertIn(missing,str(error.exception))
                self.assertIsNone(board.launch_record(self.root,rid))
        argv,_,handoff=plan([git_dir,common_dir])
        text=handoff.read_text(encoding='utf-8')
        self.assertIn(git_dir,argv)
        self.assertIn(common_dir,argv)
        self.assertIn('wait for the command to finish and print `posted <event-id>`',text)
        self.assertIn('check that the same claim is active',text)
        argv,_,_=plan([],**{'git-delivery':'requester'})
        self.assertNotIn(git_dir,argv)
        with patch.object(board,'git_worktree',side_effect=AssertionError('read-only must skip Git discovery')):
            plan([],**{'git-delivery':'read-only'})
        subdir=worktree/'subdir'
        subdir.mkdir()
        with self.assertRaisesRegex(ValueError,r'missing write roots for worktree'):
            board.codex_git_launch_check(self.root,dict(settings,cwd=str(subdir),**{'writable-root':[git_dir,common_dir]}),
                                         'fixture-project','ordinary')

    def test_launch_checks_secondary_worktree_and_linked_git_directory(self):
        extra=self.base/'secondary copy'
        board.run(self.root,'worktree','add','-q','--detach','--no-checkout',str(extra))
        _,primary_git,_=board.git_worktree(self.root)
        _,extra_git,_=board.git_worktree(extra)
        fields={'cwd':str(self.root),'host':board.this_host(), 'writable-root':[str(primary_git)],
                'git-target':[f'worker {self.root}', f'worker {extra}']}
        with self.assertRaisesRegex(ValueError,'missing write roots') as error:
            board.codex_git_launch_check(self.root, fields, 'fixture-project', 'ordinary')
        self.assertIn(str(extra),str(error.exception))
        self.assertIn(str(extra_git),str(error.exception))
        self.assertNotIn(f'Git directory {primary_git},',str(error.exception))
        self.assertNotIn(f'Git directory {primary_git}.',str(error.exception))
        fields['writable-root'].append(str(extra))
        with self.assertRaisesRegex(ValueError,extra_git.name):
            board.codex_git_launch_check(self.root, fields, 'fixture-project', 'ordinary')
        fields['git-target'][1]=f'requester {extra}'
        board.codex_git_launch_check(self.root, fields, 'fixture-project', 'ordinary')
        fields['git-target'][1]=f'worker {extra}'
        fields['writable-root'].append(str(extra_git))
        board.codex_git_launch_check(self.root, fields, 'fixture-project', 'ordinary')

    def test_git_targets_roundtrip_through_existing_assignment_and_review(self):
        primary = self.base / 'example'
        preparation = self.base / 'requester copy'
        inspection = self.base / 'inspection copy'
        for path in (primary, preparation, inspection):
            subprocess.run(['git', 'init', '-q', str(path)], check=True)
        primary, preparation, inspection = (path.resolve() for path in (primary, preparation, inspection))
        worker = '01aaaaaa-0000-7000-8000-000000000005'
        successor = '01bbbbbb-0000-7000-8000-000000000006'
        parent, reviewer = 'fixture-parent', 'fixture-reviewer'
        scope = ['--source', str(primary), '--project', 'example', '--policy', 'ordinary']
        script = str(board.ENGINE / 'board.py')

        def invoke(op, agent, session, *args):
            result = subprocess.run([_sys.executable, script, op, '--root', str(self.root),
                                     '--agent', agent, '--session', session, *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        def posted(report):
            return next(line.removeprefix('posted ') for line in report.splitlines() if line.startswith('posted '))

        args = ['--git-target', 'worker', str(primary), '--git-target', 'requester', str(preparation),
                '--git-target', 'read-only', str(inspection)]
        ticket = posted(invoke('request', 'claude', parent, *scope, '--thread', '2026-01-01-multiple-targets',
                               '--to', 'codex', '--to-session', worker, '--reviewer', reviewer, '--no-launch',
                               '--summary', 'Check three isolated worktrees', '--acceptance', 'Fixture checked', *args))
        show = ['--request', ticket, '--sync']
        before = json.loads(invoke('show', 'codex', worker, *show, '--json'))
        expected = [{'mode': mode, 'worktree': str(path)} for mode, path in
                    (('worker', primary), ('requester', preparation), ('read-only', inspection))]
        self.assertEqual(before['git_targets'], expected)
        self.assertNotIn('git_delivery', before)
        preflight = subprocess.run([_sys.executable, script, 'git-preflight', *args], capture_output=True, text=True)
        self.assertEqual(preflight.returncode, 0, preflight.stderr)
        self.assertIn(f'Writable in this turn: {primary}, {primary / ".git"}', preflight.stdout)
        self.assertIn(f'Writable in this turn: {preparation}\n', preflight.stdout)
        self.assertIn(f'Read-only target: {inspection}', preflight.stdout)

        invoke('handover', 'claude', reviewer, *scope, '--request', ticket, '--role', 'assignee',
               '--to', 'codex', '--to-session', successor, '--summary', 'Transfer the original request')
        self.assertNotIn('git_targets', json.loads(invoke('show', 'codex', worker, *show, '--json')))
        self.assertEqual(json.loads(invoke('show', 'codex', successor, *show, '--json'))['git_targets'], expected)
        self.assertIn('including on reassignment', invoke('show', 'codex', successor, *show))
        claim = posted(invoke('claim', 'codex', successor, *scope, '--request', ticket,
                              '--summary', 'Claim the transferred fixture'))
        sent = posted(invoke('submit', 'codex', successor, *scope, '--request', ticket, '--reply-to', claim,
                             '--summary', 'Submit the checked fixture', '--deliverable', 'example/result.md'))
        review = posted(invoke('accept', 'claude', reviewer, *scope, '--request', ticket, '--reply-to', sent,
                               '--reference', 'example/result.md', '--summary', 'Accept the checked fixture'))
        after = json.loads(invoke('show', 'claude', parent, *show, '--json'))
        self.assertEqual((after['status'], after['review']['event_id']), ('accepted', review))

    def test_git_preflight_rejects_ambiguous_target_inputs(self):
        script = str(board.ENGINE / 'board.py')
        root = str(self.root)
        for args, message in (
            (['--source', root, '--git-target', 'worker', root], 'either --source'),
            (['--git-target', 'worker', root, '--git-target', 'requester', root], 'more than once'),
            (['--git-target', 'read-only', 'relative'], 'absolute worktree'),
            (['--git-target', 'invalid', root], 'delivery mode'),
        ):
            with self.subTest(args=args):
                result = subprocess.run([_sys.executable, script, 'git-preflight', *args], capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)

    def test_git_preflight_checks_effective_writes(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        worktree=self.base/'worker-copy'
        board.run(self.root,'worktree','add','-q','--detach','--no-checkout',str(worktree))
        _,git_dir,common_dir=board.git_worktree(worktree)
        with redirect_stdout(io.StringIO()) as report:
            board.git_preflight(worktree)
        self.assertIn('live git ls-remote',report.getvalue())
        create=board.tempfile.NamedTemporaryFile
        def restricted(*args, dir=None, **kwargs):
            if dir in (git_dir,common_dir):
                raise PermissionError(13,'fixture write denied')
            return create(*args,dir=dir,**kwargs)
        with patch.object(board.tempfile,'NamedTemporaryFile',side_effect=restricted):
            with self.assertRaisesRegex(ValueError,'fixture write denied') as error:
                board.git_preflight(worktree)
        self.assertIn(str(git_dir),str(error.exception))
        self.assertIn(str(common_dir),str(error.exception))

    def test_git_preflight_leaves_checkout_ready_for_delivery(self):
        original_head = board.run(self.root, 'rev-parse', 'HEAD').stdout.strip()
        worktree, git_dir, common_dir = board.git_worktree(self.root)
        result = subprocess.run(
            [_sys.executable, str(board.ENGINE / 'board.py'), 'git-preflight', '--source', str(self.root)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Writable in this turn:', result.stdout)
        self.assertEqual(board.run(self.root, 'status', '--porcelain').stdout, b'')
        self.assertEqual(board.run(self.root, 'rev-parse', 'HEAD').stdout.strip(), original_head)
        for path in (worktree, git_dir, common_dir):
            self.assertFalse(list(path.glob('.board-git-preflight-*')), str(path))

        (self.root / 'result.txt').write_text('Verified fixture result\n', encoding='utf-8')
        board.run(self.root, 'add', 'result.txt')
        board.run(self.root, 'commit', '-q', '-m', 'Deliver fixture result')
        board.run(self.root, 'push', 'origin', 'main')
        delivered_head = board.run(self.root, 'rev-parse', 'HEAD').stdout.strip()
        remote_head = board.run(self.root, 'ls-remote', '--exit-code', 'origin', 'refs/heads/main').stdout.split()[0]
        self.assertNotEqual(delivered_head, original_head)
        self.assertEqual(remote_head, delivered_head)

    @unittest.skipUnless(_os.name == 'posix', 'requires POSIX file modes')
    def test_git_preflight_reports_both_os_denied_git_dirs(self):
        import stat

        worktree = self.base / 'read-only-git-worker'
        board.run(self.root, 'worktree', 'add', '-q', '--detach', '--no-checkout', str(worktree))
        _, git_dir, common_dir = board.git_worktree(worktree)
        original_modes = {path: stat.S_IMODE(path.stat().st_mode) for path in (git_dir, common_dir)}
        try:
            for path, mode in original_modes.items():
                path.chmod(mode & ~0o222)
            if any(_os.access(path, _os.W_OK) for path in original_modes):
                self.skipTest('the filesystem still allows Git directory writes')
            with self.assertRaisesRegex(ValueError, 'Git delivery worker: cannot write') as error:
                board.git_preflight(worktree)
            self.assertIn(str(git_dir), str(error.exception))
            self.assertIn(str(common_dir), str(error.exception))
        finally:
            for path, mode in original_modes.items():
                path.chmod(mode)

    def test_remote_host_runs_launch_check_before_invoking_launcher(self):
        import os, sys
        src=self.base/'fixture-project'
        subprocess.run(['git','init','-q',str(src)],check=True)
        git_dir=str(src.resolve()/'.git')
        stub=self.base/'launch-fixture.py'
        log=self.base/'launch-argv.json'
        stub.write_text('import json,sys\nfrom pathlib import Path\n'
                        f'Path({str(log)!r}).write_text(json.dumps(sys.argv[1:]))\n'
                        'print(json.dumps({"thread_id":"01bbbbbb-0000-7000-8000-000000000002",'
                        '"host":"fixture-worker-host","model":"gpt-fixture","effort":"xhigh"}))\n')
        shim=self.base/'sitecustomize.py'
        shim.write_text('import os,socket\nsocket.gethostname=lambda: os.environ["FIXTURE_BOARD_HOST"]\n')
        env=dict(os.environ,PYTHONPATH=str(self.base),AGENT_BOARD_LAUNCH_DEFAULT='1',
                 AGENT_BOARD_CODEX_LAUNCHER=str(stub),AGENT_BOARD_CODEX_MODEL='gpt-fixture',
                 AGENT_BOARD_CODEX_EFFORT='xhigh')
        def cli(command,*args,host='fixture-requester-host'):
            return subprocess.run([sys.executable,str(board.ENGINE/'board.py'),command,'--root',str(self.root),
                                   '--agent','claude','--session','fixture-parent',*args],
                                  env=dict(env,FIXTURE_BOARD_HOST=host),capture_output=True,text=True)
        for suffix,roots in (('missing',[]),('granted',['--launch-writable-root',git_dir])):
            with self.subTest(case=suffix):
                request=cli('request','--project',src.name,'--policy','ordinary','--source',str(src),
                            '--thread','2026-01-01-launch-'+suffix,'--to','codex','--to-session','role-fixture-'+suffix,
                            '--summary','Update the fixture document','--acceptance','Remote commit contains the edit',
                            '--launch-host','fixture-worker-host','--launch-cwd',str(src),*roots)
                self.assertEqual(request.returncode,0,request.stderr)
                rid=next(l.split('=')[1] for l in request.stdout.splitlines() if l.startswith('event_id='))
                self.assertFalse(log.exists())
                early_record=board.launch_record(self.root,rid)
                result=cli('launch','--request',rid,host='fixture-worker-host')
                if roots:
                    self.assertEqual(result.returncode,0,result.stderr)
                    self.assertIn(git_dir,json.loads(log.read_text()))
                else:
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('Git delivery worker: missing write roots',result.stderr)
                    self.assertIn(git_dir,result.stderr)
                    self.assertFalse(log.exists())
                    self.assertIsNone(board.launch_record(self.root,rid))
                self.assertIsNone(early_record)

    def test_native_window_uses_the_current_request_git_delivery(self):
        import sys
        script=board.ENGINE/'board.py'
        native='01aaaaaa-0000-7000-8000-000000000005'
        src=self.base/'qproj'
        subprocess.run(['git','init','-q',str(src)],check=True)
        def cli(command,agent,session,*args):
            p=subprocess.run([sys.executable,str(script),command,'--root',str(self.root),'--agent',agent,
                              '--session',session,*args],capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
            return p.stdout
        requests=[('previous','requester',['--git-delivery','requester']),
                  ('new-document','worker',['--stage','policy']),
                  ('inspect','read-only',['--git-delivery','read-only'])]
        for topic,mode,flags in requests:
            with self.subTest(topic=topic):
                report=cli('request','claude','fixture-parent','--to','codex','--to-session',native,
                           '--source',str(src),'--project',src.name,'--policy','ordinary','--thread','2026-01-01-'+topic,
                           '--summary','Create a new policy draft' if topic=='new-document' else 'Check fixture',
                           '--acceptance','Result delivered',*flags)
                rid=next(l.split('=')[1] for l in report.splitlines() if l.startswith('event_id='))
                show_args=['--request',rid,'--sync']
                raw=cli('show','codex',native,*show_args,'--json')
                self.assertEqual(json.loads(raw).get('git_delivery'),mode)
                if topic=='new-document':
                    cli('claim','codex',native,'--request',rid,'--source',str(src),'--project',src.name,
                        '--policy','ordinary','--summary','Claim current assignment')
                    show=cli('show','codex',native,*show_args)
                    self.assertIn('Git delivery for this request: worker',show)
                    self.assertIn('git-preflight --source <actual worktree root>',show)
                    self.assertIn('live `git ls-remote`',show)
                    self.assertNotIn('The requester explicitly owns commit and push',show)

    def test_app_project_opens_under_it_and_writes_only_the_work(self):
        """board.json `codex_app_project` (CONTRACT.md#codex-app-project): the window opens in the app project's folder, so
        the request's work directory is passed as the one thing it writes, the hand-off says where the work is and checks
        the turn's permission, the launch note says the placement, and a launch that already made a window (or was cut off
        while making one) is not repeated. Measured: workers started in `<workspace>/<repo>` were listed outside the
        owner's project, and a start in the workspace itself could write every repository."""
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args, ok=True):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            if ok: self.assertEqual(p.returncode,0,p.stderr)
            return p
        def rid_of(out): return next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
        def config(**cap):
            cfg=json.loads((self.root/'board.json').read_text()); cfg.pop('codex_app_project',None)
            if cap: cfg['codex_app_project']=cap
            (self.root/'board.json').write_text(json.dumps(cfg))
        repos=[]
        for name in ('qproj','other','third'):
            d=self.base/name; repos.append(d)
            if not d.exists(): subprocess.run(['git','init','-q','-b','main',str(d)],check=True)
        src,other,third=repos
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
              '--project','qproj','--summary','表の崩れを直す。 仕様 = 参照','--acceptance','直った commit','--to','codex']
        launch=['launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request']
        git=['--launch-writable-root',str(src/'.git')]
        wiring={k:os.environ.pop(k,None) for k in self.KEYS}
        log=self.base/'stub-argv.jsonl'; stub=self.base/'codex-launch-stub.py'
        stub.write_text('import json,os,sys\na=sys.argv[1:]\nopen(%r,"a").write(json.dumps(a)+"\\n")\n'
                        'rec=a[a.index("--record")+1]; mark=os.environ.get("STUB_STOP")\n'
                        'if mark:\n d=json.load(open(rec)); d[mark]="01dddddd-0000-7000-8000-000000000004"; json.dump(d,open(rec,"w")); sys.exit(8)\n'
                        'o={"thread_id":"01dddddd-0000-7000-8000-000000000004","host":"fixture","model":"gpt-fixture","effort":"xhigh",'
                        '"revealed":True,"instruction_sources":[]}\n'
                        'if "--app-project" in a: o["placement"]={"project":a[a.index("--app-project")+1],"work":a[a.index("--cwd")+1]}\n'
                        'print(json.dumps(o))\n' % str(log))
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_CODEX_LAUNCHER':str(stub),'AGENT_BOARD_CODEX_MODEL':'gpt-fixture',
                           'AGENT_BOARD_CODEX_EFFORT':'xhigh','CODEX_HOME':str(self.base/'no-codex-home')})
        calls=lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        val=lambda argv,flag: argv[argv.index(flag)+1]
        roots_of=lambda argv: [argv[i+1] for i,x in enumerate(argv) if x=='--writable-root'][3:]   # after the board's own three
        real=lambda d: str(Path(d).resolve())
        n=0
        def ask(*extra, ok=True):
            nonlocal n; n+=1
            return cli('request',*base,'--thread',f'2026-01-01-ap-{n}','--to-session',f'role-qproj-ap{n}',*extra,ok=ok)
        def hand(argv): return Path(val(argv,'--prompt-file')).read_text()
        try:
            # no setting: as before, and the note does not claim a placement
            out=ask('--launch-cwd',str(src),*git).stdout; argv=calls()[-1]
            self.assertNotIn('--app-project',argv); self.assertNotIn('--folder-read-only',hand(argv)); self.assertIn('所属 = 指定なし',out)
            config(name='Fixture',hosts=['fixture-other-mac'])   # another machine's setting does not apply here
            ask('--launch-cwd',str(src),*git); self.assertNotIn('--app-project',calls()[-1])
            config(name='Fixture',hosts=[board.this_host()])
            # a named work directory: it is what the window writes, and the hand-off says where the work is
            out=ask('--launch-cwd',str(src),*git).stdout; argv=calls()[-1]
            self.assertEqual((val(argv,'--app-project'),val(argv,'--cwd'),roots_of(argv)),('Fixture',real(src),[str(src/'.git')]))
            text=hand(argv)
            self.assertIn('check-self --model gpt-fixture --effort xhigh --folder-read-only',text)
            self.assertIn(f'Your work directory is `{real(src)}`',text); self.assertIn(f'`{real(src)}/AGENTS.md`',text)
            self.assertIn('表示先 = アプリの「Fixture」 の下',out)
            # the sections of the sidebar: only with the setting, only where the tool is, never for a window asked to stay in sight
            self.assertNotIn('codex-window-section',text); cfg=json.loads((self.root/'board.json').read_text())
            cfg['codex_sections']={'hosts':[board.this_host()],'folded':{'name':'雑務','projects':['qproj']}}; (self.root/'board.json').write_text(json.dumps(cfg))
            tool=stub.parent/'codex-window-section.py'
            ask('--launch-cwd',str(src),*git); self.assertNotIn(tool.name,hand(calls()[-1])); tool.write_text('')
            ask('--launch-cwd',str(src),*git); self.assertIn(f'{tool} place --board {self.root.resolve()} --project qproj`',hand(calls()[-1]))
            listed=ask('--launch-cwd',str(src),*git,'--listed').stdout; self.assertNotIn(tool.name,hand(calls()[-1]))
            with board.snapshot(self.root,fresh=True) as snap:
                self.assertIn('launch-listed: yes',next(e for e in board.read(snap) if e['event_id']==rid_of(listed))['details'])
            cfg.pop('codex_sections'); (self.root/'board.json').write_text(json.dumps(cfg)); tool.unlink()
            with board.snapshot(self.root,fresh=True) as snap: es=board.read(snap)
            note=board.codex_launched(es,rid_of(out))[-1]['summary']
            self.assertIn('所属 = アプリの「Fixture」 の中',note)
            self.assertRegex(note,r'^起動した: Codex thread 01dddddd-0000-7000-8000-000000000004 \(')   # other readers match this head
            self.assertNotIn('app-project',next(e for e in es if e['event_id']==rid_of(out))['details'])
            # no --launch-cwd: the project's checkout, never the whole workspace
            ask(*git); self.assertEqual((val(calls()[-1],'--cwd'),roots_of(calls()[-1])),(real(src),[str(src/'.git')]))
            # the same without naming its .git (the requester commits)
            ask('--git-delivery','requester'); self.assertEqual((val(calls()[-1],'--cwd'),roots_of(calls()[-1])),(real(src),[]))
            # several write targets: the first is the work directory, the others are writable; a read-only one is not
            ask('--git-target','worker',str(src),'--git-target','requester',str(other),'--git-target','read-only',str(third),*git)
            argv=calls()[-1]
            self.assertEqual((val(argv,'--cwd'),roots_of(argv)),(real(src),[real(other),str(src/'.git')]))
            # a second repository named by its .git alone: its checkout is writable too, as it was with the whole workspace
            ask(*git,'--launch-writable-root',str(other/'.git')); argv=calls()[-1]
            self.assertEqual((val(argv,'--cwd'),roots_of(argv)),(real(src),[real(other),str(src/'.git'),str(other/'.git')]))
            # with --launch-cwd that window could not write a second checkout before, so nothing is added
            ask('--launch-cwd',str(src),*git,'--launch-writable-root',str(other/'.git')); argv=calls()[-1]
            self.assertEqual((val(argv,'--cwd'),roots_of(argv)),(real(src),[str(src/'.git'),str(other/'.git')]))
            # a read-only request names no checkout to write
            ask('--git-delivery','read-only'); argv=calls()[-1]
            self.assertEqual((val(argv,'--cwd'),roots_of(argv)),(real(self.base),[]))
            self.assertIn('names no checkout to write',hand(argv)); self.assertNotIn('Your work directory is',hand(argv))
            # a request posted before the setting takes it when it is launched
            config(); out=ask('--launch-cwd',str(src),*git,'--no-launch').stdout; before=len(calls())
            config(name='Fixture'); cli(*launch,rid_of(out))
            self.assertEqual(len(calls()),before+1); self.assertIn('--app-project',calls()[-1])
            # a launch that made a window and stopped, or was cut off while making one, is not repeated
            for mark,words in (('codex_thread','作ってある'),('creating_at','途中で切れた')):
                out=ask('--launch-cwd',str(src),*git,'--no-launch').stdout; rid=rid_of(out)
                os.environ['STUB_STOP']=mark
                self.assertNotEqual(cli(*launch,rid,ok=False).returncode,0); os.environ.pop('STUB_STOP'); before=len(calls())
                p=cli(*launch,rid,ok=False)
                self.assertNotEqual(p.returncode,0); self.assertIn(words,p.stderr); self.assertEqual(len(calls()),before)
        finally:
            os.environ.pop('STUB_STOP',None); config()
            for k in self.KEYS: os.environ.pop(k,None)
            os.environ.update({k:v for k,v in wiring.items() if v is not None})

    def test_app_project_setting(self):
        bc=board.bc; ok={'board_format':1,'audience':'owner','encryption':'none'}
        for good in ({'name':'P'},{'name':'P','hosts':['m'],'rule':'x.md#y'}): bc.validate({**ok,'codex_app_project':good})
        for bad in ({},{'name':''},{'name':' P'},{'name':'P','hosts':'m'},{'name':'P','hosts':['']},{'name':'P','x':1},'P'):
            with self.assertRaisesRegex(ValueError,'codex_app_project'): bc.validate({**ok,'codex_app_project':bad})
        with self.assertRaisesRegex(ValueError,'owner boards'):
            bc.validate({'board_format':1,'audience':'collaborators','encryption':'none','sources':['p'],'codex_app_project':{'name':'P'}})

    def test_launch_writable_root_request_to_argv(self):
        """--launch-writable-root: an unattended Codex thread cannot be given a writable dir once it runs (measured: a
        worker that had to write outside its working directory stopped with a blocker and was started again). Each dir is
        written in the request's details (one line each, once, in order) and read back by `launch --request` into the
        launcher's --writable-root after the board's own three; `~` is kept in the request and expanded where the worker
        starts; the headless line carries the same dirs. Refused before anything is posted: a Claude role (no Codex
        sandbox), `/` or the home directory, and a dir missing on this machine when this machine starts the worker; a
        dir removed before `launch --request` stops that launch."""
        import sys, os
        script=board.ENGINE/'board.py'
        def cli(*args, ok=True):
            p=subprocess.run([sys.executable,str(script),*args],capture_output=True,text=True)
            if ok: self.assertEqual(p.returncode,0,p.stderr)
            return p
        def rid_of(out): return next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))
        def details(rid):
            with board.snapshot(self.root,fresh=True) as snap: return next(e for e in board.read(snap) if e['event_id']==rid)['details']
        def n_events():
            with board.snapshot(self.root,fresh=True) as snap: return len(board.read(snap))
        src=self.base/'qproj'
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
              '--project','qproj','--summary','別の作業場所に表を書き出す。 仕様 = 参照','--acceptance','書き出した表']
        read_only=['--git-delivery','read-only']
        launch=['launch','--root',str(self.root),'--agent','claude','--session','claude-win-9']
        wiring={k:os.environ.pop(k,None) for k in self.KEYS}
        log=self.base/'stub-argv.jsonl'; stub=self.base/'codex-launch-stub.py'
        stub.write_text('import json,sys\nopen(%r,"a").write(json.dumps(sys.argv[1:])+"\\n")\n'
                        'print(json.dumps({"thread_id":"01cccccc-0000-7000-8000-000000000003","host":"fixture","model":"gpt-fixture",'
                        '"effort":"xhigh","revealed":True,"instruction_sources":[]}))\n' % str(log))
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_CODEX_LAUNCHER':str(stub),'AGENT_BOARD_CODEX_MODEL':'gpt-fixture',
                           'AGENT_BOARD_CODEX_EFFORT':'xhigh','CODEX_HOME':str(self.base/'no-codex-home')})
        calls=lambda: log.read_text().splitlines() if log.exists() else []
        roots_of=lambda argv: [argv[i+1] for i,x in enumerate(argv) if x=='--writable-root']
        sb1=self.base/'sandbox one'; sb2=self.base/'out'; sb3=self.base/'gone'
        for d in (sb1,sb2,sb3): d.mkdir()
        try:
            out=cli('request',*base,*read_only,'--thread','2026-01-01-wr-a','--to','codex','--to-session','role-qproj-wr','--no-launch',
                    '--launch-writable-root',str(sb1),'--launch-writable-root',str(sb2),'--launch-writable-root',str(sb1)).stdout
            rid=rid_of(out); self.assertEqual(calls(),[]); self.assertIn('作業 dir の外に書く dir',out)
            det=details(rid)
            self.assertEqual([l for l in det.splitlines() if l.startswith('launch-writable-root:')],
                             [f'launch-writable-root: {sb1}',f'launch-writable-root: {sb2}'])   # once each, in order; a space in the path survives
            self.assertEqual(board.parse_codex_details(det)['writable-root'],[str(sb1),str(sb2)])
            self.assertIn('起動した: Codex thread 01cccccc',cli(*launch,'--request',rid).stdout)
            roots=roots_of(json.loads(calls()[-1]))
            self.assertEqual(len(roots),5); self.assertEqual(roots[3:],[str(sb1),str(sb2)])   # the board's cache, checkout, git dir, then the request's
            # a dir removed before the launch stops `launch --request` before the launcher runs
            out=cli('request',*base,*read_only,'--thread','2026-01-01-wr-b','--to','codex','--to-session','role-qproj-wr2','--no-launch',
                    '--launch-writable-root',str(sb3)).stdout
            sb3.rmdir(); p=cli(*launch,'--request',rid_of(out),ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn('dir が無い',p.stderr); self.assertEqual(len(calls()),1)
            # refused before anything is posted: a missing dir here, `/`, the home directory, a Claude role
            before=n_events()
            for bad in (str(sb3),'/','~'):
                p=cli('request',*base,'--thread','2026-01-01-wr-c','--to','codex','--to-session','role-qproj-wr3','--launch-writable-root',bad,ok=False)
                self.assertNotEqual(p.returncode,0,bad); self.assertIn('--launch-writable-root',p.stderr)
            p=cli('request',*base,'--thread','2026-01-01-wr-d','--to','claude','--to-session','role-qproj-wr4','--launch-writable-root',str(sb1),ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn('Claude の worker',p.stderr)
            self.assertNotEqual(cli(*launch,'--request',rid,'--launch-writable-root',str(sb1),ok=False).returncode,0)   # request only
            self.assertEqual(n_events(),before); self.assertEqual(len(calls()),1)
            # another machine starts it: not checked here, `~` kept in the request for that machine's home
            out=cli('request',*base,*read_only,'--thread','2026-01-01-wr-e','--to','codex','--to-session','role-qproj-wr5','--launch-host','fixture-other-mac',
                    '--launch-writable-root','~/board-fixture-not-here').stdout
            self.assertIn('作業場所と Git ディレクトリを照合して起動する',out); self.assertEqual(len(calls()),1)
            self.assertEqual(board.parse_codex_details(details(rid_of(out)))['writable-root'],['~/board-fixture-not-here'])
            # the headless line names the same dirs
            out=cli('request',*base,*read_only,'--thread','2026-01-01-wr-f','--to','codex','--to-session','role-qproj-wr6','--surface','background',
                    '--headless-reason','fixture: この機械に Codex アプリが無い','--launch-writable-root',str(sb1)).stdout
            self.assertIn('sandbox_workspace_write.writable_roots='+json.dumps([os.path.realpath(sb1)],ensure_ascii=False),out)
            # `~` is expanded on the machine that starts the worker (in process: HOME points into the fixture)
            home=self.base/'home'; (home/'sb').mkdir(parents=True); saved=os.environ.get('HOME'); os.environ['HOME']=str(home)
            try:
                self.assertEqual(board.normalize_writable_roots(['~/sb']),[str(home/'sb')])
                self.assertEqual(board.home_tilde(str(home/'sb')),'~/sb')
                argv,_,_=board.codex_plan(self.root,'role-qproj-wr7','fixture-wr-home',None,{'host':board.this_host(),'cwd':'~','writable-root':['~/sb']})
                self.assertEqual(roots_of(argv)[-1],str(home/'sb'))
                with self.assertRaises(ValueError): board.normalize_writable_roots([str(home)])
                with self.assertRaises(ValueError): board.normalize_writable_roots([str(home.parent)])
            finally:
                if saved is None: os.environ.pop('HOME',None)
                else: os.environ['HOME']=saved
            cwd0=os.getcwd(); os.chdir(self.base)
            try: self.assertEqual([os.path.realpath(x) for x in board.normalize_writable_roots(['out'])],[os.path.realpath(self.base/'out')])   # relative = from the current directory
            finally: os.chdir(cwd0)
        finally:
            for k in self.KEYS: os.environ.pop(k,None)
            os.environ.update({k:v for k,v in wiring.items() if v is not None})


class EffortFlag(unittest.TestCase):
    """--effort on a request to a role decides the worker's effort ahead of the owner's default and the requester's
    CLAUDE_EFFORT, on all three surfaces (desktop, background, agent): the launch record, the start_session arguments,
    the CLI line, the hand-off text and the title carry the same value. A live addressee whose known effort differs
    is reported, not refused (an effort is switched without losing the context)."""
    KEYS=('AGENT_BOARD_LAUNCH_DEFAULT','AGENT_BOARD_LAUNCH_CLI','AGENT_BOARD_LAUNCH_CONFIG_DIR','AGENT_BOARD_LAUNCH_EFFORT',
          'AGENT_BOARD_LAUNCH_REMOTE_CONTROL','AGENT_BOARD_LAUNCH_SURFACE','AGENT_BOARD_LAUNCH_MODEL','AGENT_BOARD_DEFAULT_REVIEWER',
          'CLAUDE_CODE_ENTRYPOINT','CLAUDE_EFFORT')
    def setUp(self):
        import os
        Transport.setUp(self)   # the fixture board only: subclassing would run the transport tests again
        self.wiring={k:os.environ.pop(k,None) for k in self.KEYS}
    def tearDown(self):
        import os
        for k in self.KEYS: os.environ.pop(k,None)
        os.environ.update({k:v for k,v in self.wiring.items() if v is not None})
        Transport.tearDown(self)
    def cli(self, *args, ok=True):
        import sys
        p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),*args],capture_output=True,text=True)
        if ok: self.assertEqual(p.returncode,0,p.stderr)
        return p
    def post_args(self):
        src=self.base/'eproj'
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        return ['--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(src),'--policy','ordinary',
                '--project','eproj','--summary','計算を検算する','--acceptance','検算の記録','--expect-model','claude-opus-5-5']
    def rid(self, out): return next(l.split('=',1)[1] for l in out.splitlines() if l.startswith('event_id='))

    def test_order(self):
        import os
        os.environ['CLAUDE_EFFORT']='medium'
        self.assertEqual(board.launch_settings('claude-x','s')[1],'medium')            # the requester's own effort
        os.environ['AGENT_BOARD_LAUNCH_EFFORT']='xhigh'
        self.assertEqual(board.launch_settings('claude-x','s')[1],'xhigh')             # the owner's default beats it
        self.assertEqual(board.launch_settings('claude-x','s','max')[1],'max')         # --effort beats both
        os.environ.pop('AGENT_BOARD_LAUNCH_EFFORT'); os.environ.pop('CLAUDE_EFFORT')
        self.assertEqual(board.launch_settings('claude-x','s')[1],'')                  # nothing known: no effort pinned

    def test_three_surfaces(self):
        import os
        os.environ.update({'AGENT_BOARD_LAUNCH_EFFORT':'xhigh','CLAUDE_EFFORT':'medium'})
        b=self.post_args()
        # desktop: record, start_session arguments, title, hand-off (step 0 compares the record with this value)
        out=self.cli('request',*b,'--thread','2026-01-01-eff-a','--to','claude','--to-session','role-eproj-a','--surface','desktop','--effort','max').stdout
        rid=self.rid(out); args=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())
        self.assertEqual(args['effort'],'max'); self.assertTrue(args['title'].endswith(' [opus]'),args['title'])
        self.assertIn('must run on claude-opus-5-5 at max effort',args['prompt']); self.assertIn('--expect-effort max',args['prompt'])
        self.assertEqual(board.launch_record(self.root,rid)['effort'],'max'); self.assertIn('effort max',out)
        # background: the CLI line and the hand-off file
        out=self.cli('request',*b,'--thread','2026-01-01-eff-b','--to','claude','--to-session','role-eproj-b','--surface','background','--effort','low').stdout
        rid=self.rid(out); self.assertIn('--model claude-opus-5-5 --effort low',out); self.assertNotIn('--effort xhigh',out)
        self.assertIn('at low effort',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())
        self.assertEqual(board.launch_record(self.root,rid)['effort'],'low')
        # agent: the record the claim check reads and the hand-off text the Agent prompt carries
        out=self.cli('request',*b,'--thread','2026-01-01-eff-c','--to','claude','--to-session','role-eproj-c','--surface','agent','--effort','high').stdout
        rid=self.rid(out); self.assertIn('effort high',out)
        self.assertIn('at high effort',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())
        self.assertEqual(board.launch_record(self.root,rid)['effort'],'high')
        # without --effort the owner's default still holds
        out=self.cli('request',*b,'--thread','2026-01-01-eff-d','--to','claude','--to-session','role-eproj-d','--surface','desktop').stdout
        self.assertEqual(board.launch_record(self.root,self.rid(out))['effort'],'xhigh')
        # --preview shows the same arguments and posts nothing
        out=self.cli('request',*b,'--thread','2026-01-01-eff-e','--to','claude','--to-session','role-eproj-e','--surface','desktop','--effort','high','--preview').stdout
        self.assertIn('"effort": "high"',out); self.assertIn('[opus]"',out)
        with board.snapshot(self.root,fresh=True) as snap: self.assertEqual(len([e for e in board.read(snap) if e['kind']=='request']),4)

    def test_preview_writes_nothing_to_the_outbox(self):
        # A --preview to a role prints the launch it would get, but writes no hand-off, launch record or start_session
        # arguments (measured: each preview left them under an id that was never posted). The post still writes them.
        b=self.post_args(); ob=board.outbox_dir(self.root)
        before=set(ob.glob('*')) if ob.is_dir() else set()
        for i,surface in enumerate(('desktop','background','agent')):
            p=self.cli('request',*b,'--thread',f'2026-01-01-prev-{i}','--to','claude','--to-session',f'role-eproj-prev{i}',
                       '--surface',surface,'--effort','xhigh','--preview')
            self.assertIn('outbox に書いていない',p.stdout,surface); self.assertRegex(p.stdout,r'\.(handoff\.txt|start_session\.json)',surface)
            self.assertEqual(set(ob.glob('*')) if ob.is_dir() else set(),before,surface)
        out=self.cli('request',*b,'--thread','2026-01-01-prev-post','--to','claude','--to-session','role-eproj-prevpost',
                     '--surface','desktop','--effort','xhigh').stdout
        rid=self.rid(out); self.assertNotIn('outbox に書いていない',out)
        self.assertTrue((ob/(rid+'.start_session.json')).is_file()); self.assertEqual(board.launch_record(self.root,rid)['effort'],'xhigh')
        with board.snapshot(self.root,fresh=True) as snap: self.assertEqual(len([e for e in board.read(snap) if e['kind']=='request']),1)

    def test_refusals_and_live_note(self):
        p=self.cli('claim','--root',str(self.root),'--agent','claude','--session','role-x','--effort','high',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('--effort is for request, handover and launch only',p.stderr)
        p=self.cli('request','--root',str(self.root),'--agent','claude','--session','s','--effort','huge',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('invalid choice',p.stderr)
        self.assertIn('--effort max',board.effort_note('xhigh','max'))
        self.assertEqual(board.effort_note('max','max'),''); self.assertEqual(board.effort_note('xhigh',None),''); self.assertEqual(board.effort_note('','max'),'')
        self.assertIn('effort = --effort',board.target_model_note('role-eproj-a',effort='max'))


class LaunchClaudeRole(EffortFlag):
    """`launch --request <id>` on a Claude role opens the worker window for a request already on the board (a co-author's
    AI or another machine posted it, so this machine has no launch record): the same launch record, hand-off file and
    start_session arguments a request to a role writes, with nothing posted, and no second window once the work has a
    receiver. `--reason` (request and launch) is kept in the record and the hand-off line; a top-tier or max-effort
    worker without one is reported."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag

    def incoming(self, thread, role='role-eproj-r', to='claude'):
        b=self.post_args(); b[b.index('--session')+1]='role-eproj-coauthor'
        out=self.cli('request',*b,'--thread',thread,'--to',to,'--to-session',role,'--surface','background','--no-launch').stdout
        rid=self.rid(out)
        for f in board.outbox_dir(self.root).glob(rid+'.*'): f.unlink()   # the poster's machine kept those, not this one
        self.assertIsNone(board.launch_record(self.root,rid))
        return rid

    def events(self):
        with board.snapshot(self.root,fresh=True) as snap: return len(board.read(snap))

    def test_launch_desktop_writes_the_record_and_posts_nothing(self):
        rid=self.incoming('2026-01-01-lcr-a'); n=self.events()
        out=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,
                     '--surface','desktop','--expect-model','claude-opus-5-5','--effort','xhigh','--nested').stdout
        rec=board.launch_record(self.root,rid)
        self.assertEqual((rec['model'],rec['effort'],rec['surface'],rec['detach']),('claude-opus-5-5','xhigh','desktop',False))
        args=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())
        self.assertIn('posted by role-eproj-coauthor and opened here by session claude-w',args['background'])
        self.assertIn('must run on claude-opus-5-5 at xhigh effort',args['prompt']); self.assertIn('role-eproj-r',args['prompt'])
        self.assertIn('掲示板には何も書いていない',out); self.assertNotIn('⚠️',out)
        self.assertEqual(self.events(),n)

    def test_launch_reuses_this_machines_launch_record(self):
        # The requester posted to a role on this machine (record: Fable, xhigh, a reason) and then opens the worker
        # window with launch --surface desktop and no --expect-model / --effort: the record decides, not the requester's
        # own model (measured: the window came out on the requester's Opus with the request asking for Fable).
        b=self.post_args(); b[b.index('--expect-model')+1]='claude-fable-5-1'
        out=self.cli('request',*b,'--thread','2026-01-01-lcr-r','--to','claude','--to-session','role-eproj-rr','--surface','background',
                     '--no-launch','--effort','xhigh','--reason','新しい導出を worker が組む').stdout
        rid=self.rid(out)
        out=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','desktop').stdout
        args=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())
        self.assertEqual((args['model'],args['effort']),('claude-fable-5-1','xhigh'))
        rec=board.launch_record(self.root,rid)
        self.assertEqual((rec['model'],rec['effort'],rec['reason'],rec['surface']),('claude-fable-5-1','xhigh','新しい導出を worker が組む','desktop'))
        self.assertNotIn('理由なしで',out)
        out=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','desktop',
                     '--expect-model','claude-opus-5-5').stdout   # an explicit flag still wins over the record
        self.assertEqual(json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['model'],'claude-opus-5-5')

    def test_launch_desktop_keeps_the_worker_nested_unless_detach(self):
        rid=self.incoming('2026-01-01-lcr-n')
        base=('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,
              '--surface','desktop','--expect-model','claude-opus-5-5','--effort','high')
        out=self.cli(*base).stdout
        self.assertFalse(board.launch_record(self.root,rid)['detach']); self.assertNotIn('detach_session',out); self.assertIn('子のまま並ぶ',out)
        self.assertIn('子が依頼元に出した問い',out); self.assertNotIn('本人は worker の窓で答える',out)
        out=self.cli(*base,'--detach').stdout
        self.assertTrue(board.launch_record(self.root,rid)['detach']); self.assertIn('detach_session',out); self.assertNotIn('子のまま並ぶ',out)
        bad=self.cli(*base,'--detach','--nested',ok=False)
        self.assertNotEqual(bad.returncode,0); self.assertIn('contradict',bad.stderr)

    def test_premium_without_reason_is_reported_and_reason_is_kept(self):
        rid=self.incoming('2026-01-01-lcr-b')
        out=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,
                     '--surface','desktop','--expect-model','claude-fable-5-1','--effort','max').stdout
        self.assertIn('⚠️ Fable と max の worker を理由なしで頼んでいる',out)
        out=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','background',
                     '--expect-model','claude-fable-5-1','--effort','max','--reason','付録 D の展開を full の式で導出し直す').stdout
        self.assertNotIn('⚠️',out); self.assertIn('--model claude-fable-5-1 --effort max',out)
        self.assertEqual(board.launch_record(self.root,rid)['reason'],'付録 D の展開を full の式で導出し直す')
        self.assertIn('(why this model and effort: 付録 D の展開を full の式で導出し直す)',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())

    def test_request_carries_reason_and_warns_without_one(self):
        b=self.post_args(); b[b.index('--expect-model')+1]='claude-fable-5-1'
        out=self.cli('request',*b,'--thread','2026-01-01-lcr-c','--to','claude','--to-session','role-eproj-c','--surface','desktop','--effort','xhigh').stdout
        self.assertIn('⚠️ Fable の worker を理由なしで頼んでいる',out)
        out=self.cli('request',*b,'--thread','2026-01-01-lcr-d','--to','claude','--to-session','role-eproj-d','--surface','desktop',
                     '--effort','xhigh','--reason','新しい極限の導出を worker が組む').stdout
        self.assertNotIn('理由なしで',out); self.assertEqual(board.launch_record(self.root,self.rid(out))['reason'],'新しい極限の導出を worker が組む')
        # a reason does not hide the question: it is repeated with the reason (a reason in the question's words fits any work)
        self.assertIn('ℹ️ Fable の worker の理由 =「新しい極限の導出を worker が組む」。 起こす前にもう一度問う:',out)
        self.assertIn('文面の決まった直し・規則や道具の直し・検品',out)
        b=self.post_args()
        out=self.cli('request',*b,'--thread','2026-01-01-lcr-e','--to','claude','--to-session','role-eproj-e','--surface','desktop','--effort','xhigh').stdout
        self.assertNotIn('理由なしで',out)   # Opus xhigh needs no reason

    def test_refusals(self):
        rid=self.incoming('2026-01-01-lcr-f')
        base=['--root',str(self.root),'--agent','claude']
        self.cli('claim',*base,'--session','role-eproj-r','--request',rid,'--project','eproj','--policy','ordinary',
                 '--session-name','aaaaaaaa (opus)','--summary','引き受けた')
        p=self.cli('launch',*base,'--session','claude-win-9','--request',rid,'--surface','desktop',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('受け手はもう居る',p.stderr)   # no second window for claimed work
        p=self.cli('launch',*base,'--session','claude-win-9','--request','20260101T000000Z-claude-ffffff',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('request not found',p.stderr)
        p=self.cli('claim',*base,'--session','role-x','--reason','x',ok=False)
        self.assertIn('--reason is for request and launch only',p.stderr)
        p=self.cli('claim',*base,'--session','role-x','--effort','high',ok=False)
        self.assertIn('--effort is for request, handover and launch only',p.stderr)


class DialogueWorker(EffortFlag):
    """`--dialogue` on a request (or launch) to a Claude role marks a research dialogue window (CONTRACT.md
    #dialogue-worker-handoff): the request's details carry DIALOGUE_LINE, the launch record carries it, and the hand-off
    text tells the window to write no repository file, run no git and hand what it places to the requester, in place of
    the working-tree line (commit and push to main), the policy-first step and the desktop questions line. `launch
    --request` reads the mark from the request. The flag decides, not the role's name: a name that reads like one only
    prints a line. A worktree, a subagent and a Codex role are refused before anything is posted."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    WORKER_ONLY=('commit by explicit paths and push to main','not to the owner in this window',
                 'apply with the command the guard printed','If the spec asks for an implementation')

    def test_handoff_text(self):
        rid='20990101T000000Z-claude-000001'
        d=board.handoff_text(Path('/fixture/board'),'role-fixture-dialogue',rid,'fixture/spec.md','fixture-model','high',
                             surface='desktop',project='fixture',policy='ordinary',dialogue=True)
        for x in self.WORKER_ONLY: self.assertNotIn(x,d)
        for x in ('do not run git (no pull, commit or push)','shared notes folder','send its path to the requester',
                  'discuss them here','owner-answer-in-another-window-manuscript','`--deliverable <path>`','--expect-model fixture-model',
                  'the requester writes the result file'):
            self.assertIn(x,d)
        self.assertTrue(d.split('\n3. ',1)[1].startswith('Do the research and drafting'))
        self.assertNotIn('copy-and-typeset desk',d)                                        # no desk named = the requester receives
        k=board.handoff_text(Path('/fixture/board'),'role-fixture-dialogue',rid,'fixture/spec.md','fixture-model','high',
                             surface='desktop',project='fixture',policy='ordinary',dialogue='role-fixture-build-desk')
        for x in self.WORKER_ONLY: self.assertNotIn(x,k)
        step3=k.split('\n3. ',1)[1]
        self.assertIn('send its path to the copy-and-typeset desk (role `role-fixture-build-desk`)',k)
        self.assertIn('to the copy-and-typeset desk (role `role-fixture-build-desk`) in one SendMessage',step3)
        self.assertIn('until it has, send to the requester',step3)                          # before the desk is up
        self.assertIn('A candidate for a protected file that the owner answered',step3)       # still the requester's (rule 9 b)
        self.assertIn('the requester writes the result file',step3)
        self.assertEqual(board.handoff_text(Path('/fixture/board'),'role-fixture-dialogue',rid,'fixture/spec.md','fixture-model','high',
                                            surface='desktop',project='fixture',policy='ordinary',dialogue='not a role'),d)
        bg=board.handoff_text(Path('/fixture/board'),'role-fixture-dialogue',rid,'fixture/spec.md','fixture-model','high',
                              policy='ordinary',dialogue=True)
        self.assertNotIn('push to main',bg); self.assertNotIn('discuss them here',bg)      # the desktop questions line only on desktop
        plain=board.handoff_text(Path('/fixture/board'),'role-fixture-worker',rid,'fixture/spec.md','fixture-model','high',surface='desktop')
        for x in self.WORKER_ONLY: self.assertIn(x,plain)                                  # other workers: unchanged
        self.assertNotIn('research dialogue window',plain)

    def details(self, rid):
        with board.snapshot(self.root,fresh=True) as snap:
            return next(e for e in board.read(snap) if e['event_id']==rid).get('details') or ''

    def test_request_marks_and_launch_reads_it(self):
        b=self.post_args()
        out=self.cli('request',*b,'--thread','2026-01-01-dlg-a','--to','claude','--to-session','role-eproj-talk','--surface','desktop','--dialogue').stdout
        rid=self.rid(out)
        self.assertIn(board.DIALOGUE_LINE,self.details(rid).splitlines())
        self.assertTrue(board.launch_record(self.root,rid)['dialogue'])
        prompt=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt']
        self.assertIn('research dialogue window',prompt); self.assertNotIn('push to main',prompt)
        self.assertNotIn('対話係に見えるが',out)
        # another machine opens it: no launch record here, no --dialogue on the launch line = the request's details decide
        b2=self.post_args(); b2[b2.index('--session')+1]='role-eproj-coauthor'
        out=self.cli('request',*b2,'--thread','2026-01-01-dlg-b','--to','claude','--to-session','role-eproj-talk2','--surface','background','--no-launch','--dialogue').stdout
        rid=self.rid(out)
        self.assertNotIn('push to main',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())
        for f in board.outbox_dir(self.root).glob(rid+'.*'): f.unlink()
        self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','desktop',
                 '--expect-model','claude-opus-5-5','--effort','xhigh')
        prompt=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt']
        self.assertIn('research dialogue window',prompt); self.assertNotIn('push to main',prompt)
        self.assertTrue(board.launch_record(self.root,rid)['dialogue'])
        p=self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','desktop',
                   '--worktree',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('--worktree',p.stderr)          # the mark read from the request refuses a worktree

    def test_refusals_before_posting(self):
        b=self.post_args()
        for extra,word in ((('--worktree',),'--worktree'),(('--surface','agent'),'subagent')):
            p=self.cli('request',*b,'--thread','2026-01-01-dlg-r','--to','claude','--to-session','role-eproj-talk','--dialogue',*extra,ok=False)
            self.assertNotEqual(p.returncode,0); self.assertIn(word,p.stderr)
        p=self.cli('request',*b,'--thread','2026-01-01-dlg-r','--to','codex','--to-session','role-eproj-talk','--dialogue',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('Claude',p.stderr)
        self.assertIn('係を自分で立て',p.stderr); self.assertIn('#research-dialogue-setup',p.stderr)  # how to go on without the mark
        p=self.cli('claim','--root',str(self.root),'--agent','claude','--session','role-x','--dialogue',ok=False)
        self.assertIn('--dialogue is for request and launch only',p.stderr)
        with board.snapshot(self.root,fresh=True) as snap: self.assertEqual(len([e for e in board.read(snap) if e['kind']=='request']),0)

    def test_a_name_only_prints_a_line(self):
        b=self.post_args()
        out=self.cli('request',*b,'--thread','2026-01-01-dlg-n','--to','claude','--to-session','role-eproj-dialogue','--surface','desktop').stdout
        rid=self.rid(out)
        self.assertIn('対話係に見えるが --dialogue が無い',out)
        self.assertIn('push to main',json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt'])
        self.assertNotIn(board.DIALOGUE_LINE,self.details(rid))


class OptionsFile(unittest.TestCase):
    """board.options.json: a setting an older engine does not know must not stop the board there (measured: an unknown
    field of board.json stopped every command), and the file must not move the board's boundary."""
    def setUp(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup); self.root=Path(td.name)
        self.base={'board_format':1,'audience':'owner','encryption':'none','labels':{'a':'b'}}
        (self.root/'board.json').write_text(json.dumps(self.base))
    def put(self, v): (self.root/'board.options.json').write_text(v if isinstance(v,str) else json.dumps(v))
    def test_known_names_are_read_and_unknown_ones_skipped(self):
        import board_config as bc
        before=bc.load(self.root)
        self.put({'codex_app_project':{'name':'P','hosts':['m']},'a_setting_of_a_later_engine':{'x':1}})
        self.assertEqual(bc.load(self.root),{**before,'codex_app_project':{'name':'P','hosts':['m']}})
        self.assertEqual(bc.options(self.root,self.base)[1],['a_setting_of_a_later_engine'])
        (self.root/'board.options.json').unlink(); self.assertEqual(bc.load(self.root),before)
    def test_a_known_name_is_still_checked(self):
        import board_config as bc
        self.put({'codex_app_project':{'name':''}})
        with self.assertRaisesRegex(ValueError,'codex_app_project'): bc.load(self.root)
    def test_the_boundary_and_doubles_are_refused(self):
        import board_config as bc
        for bad in ({'audience':'owner'},{'sources':['p']},{'readable':['x']},{'branch':'other'},{'labels':{'a':'c'}},
                    {'launch_effort_floor':{'effort':'low'}},{'delegation_roles':[]},{'accept_review_form':{}}):
            self.put(bad)
            with self.assertRaisesRegex(ValueError,'belong in board.json',msg=str(bad)): bc.load(self.root)
        for bad in ('[]','{'):
            self.put(bad)
            with self.assertRaisesRegex(ValueError,'board.options.json'): bc.load(self.root)
    def test_the_launch_reads_it(self):
        self.put({'codex_app_project':{'name':'P','hosts':[board.this_host()]}})
        self.assertEqual(board.codex_app_project(self.root,board.this_host()),'P')
        self.assertIsNone(board.codex_app_project(self.root,'another-machine'))
    def test_the_command_names_what_it_skipped(self):
        import sys
        run=lambda: subprocess.run([sys.executable,str(Path(board.__file__).with_name('board_config.py')),'options',str(self.root)],capture_output=True,text=True)
        self.put({'codex_app_project':{'name':'P'}}); ok=run(); self.assertEqual((ok.returncode,'codex_app_project' in ok.stdout),(0,True),ok.stderr)
        self.put({'codex_app_projct':{'name':'P'}}); typo=run(); self.assertEqual((typo.returncode,'codex_app_projct' in typo.stdout),(1,True),typo.stderr)


class OwnerAppSettings(unittest.TestCase):
    """What the owner's own Codex app shows is written on the owner board only; a worker started from a board shared with
    collaborators reads it there (a shared board cannot name one person's app, so its workers opened outside the project)."""
    def setUp(self):
        from unittest import mock
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup); self.ws=Path(td.name).resolve(); self.mock=mock
        self.app={'codex_app_project':{'name':'P','hosts':[board.this_host()]},'codex_sections':{'hosts':[board.this_host()]}}
        self.owner={'board_format':1,'audience':'owner','encryption':'none',**self.app}
        self.mine=self.make('mine',self.owner)
        self.shared=self.make('paper/board',{'board_format':1,'audience':'collaborators','encryption':'none','sources':['paper']})
        env=mock.patch.dict('os.environ',{'AGENT_BOARD_WORKSPACE':str(self.ws)}); env.start(); self.addCleanup(env.stop)
    def make(self, path, cfg):
        d=self.ws/path; d.mkdir(parents=True); subprocess.run(['git','init','-q','-b','main',str(self.ws/path.split('/')[0])],check=True)
        (d/'board.json').write_text(json.dumps(cfg)); return d
    def test_a_shared_board_takes_the_owner_boards(self):
        here=board.this_host()
        self.assertEqual(board.codex_app_project(self.shared,here),'P')
        self.assertIsNone(board.codex_app_project(self.shared,'another-machine'))
        self.assertEqual(board.codex_app_setting(self.shared,here,'codex_sections')[0],self.mine)
        self.make('second',self.owner)
        self.assertIsNone(board.codex_app_project(self.shared,here))   # two owner boards say it: none is taken
        self.assertEqual(board.codex_app_project(self.mine,here),'P')  # an owner board speaks for itself
    def test_without_an_owner_board(self):
        (self.mine/'board.json').unlink(); self.assertIsNone(board.codex_app_project(self.shared,board.this_host()))
    def test_the_hand_off_names_the_owner_board(self):
        (self.ws/'codex-window-section.py').write_text('')
        with self.mock.patch.dict('os.environ',{'AGENT_BOARD_CODEX_LAUNCHER':str(self.ws/'launcher.py')}):
            self.assertIn(f'place --board {self.mine} --project paper`',board.codex_section_handoff(self.shared,{},'paper'))
            self.assertEqual(board.codex_section_handoff(self.shared,{'listed':'yes'},'paper'),'')
    def test_the_shared_note_has_no_name_from_the_app(self):
        placed={'project':'P','work':str(self.ws/'paper')}
        self.assertIn('「P」',board.codex_place_words(self.mine,placed)); self.assertNotIn('「P」',board.codex_place_words(self.shared,placed))
        self.assertIn('中 (仕事をする dir',board.codex_place_words(self.shared,placed)); self.assertIn('指定なし',board.codex_place_words(self.shared,None))
    def test_the_sections_setting(self):
        bc=board.bc; ok={'board_format':1,'audience':'owner','encryption':'none'}
        for good in ({},{'hosts':['m'],'folded':{'name':'雑務','projects':['a']},'rule':'x.md#y'}): bc.validate({**ok,'codex_sections':good})
        for bad in ('x',{'hosts':'m'},{'folded':{'name':'雑務'}},{'folded':{'name':' ','projects':[]}},{'folded':{'name':'a'*31,'projects':[]}},{'more':1}):
            with self.assertRaisesRegex(ValueError,'codex_sections',msg=str(bad)): bc.validate({**ok,'codex_sections':bad})
        with self.assertRaisesRegex(ValueError,'owner boards'):
            bc.validate({'board_format':1,'audience':'collaborators','encryption':'none','sources':['p'],'codex_sections':{'hosts':['m']}})


class TitleLabel(unittest.TestCase):
    """The worker's name in the app's list = the title, then the model's family in brackets (window_name.py), whatever
    model, version or effort the given title already ends with; the part itself is tested by its own --selftest."""
    def git_root(self):
        td=tempfile.TemporaryDirectory(); self.addCleanup(td.cleanup)
        root=Path(td.name); (root/'board.json').write_text(json.dumps({'board_format':1,'audience':'owner','encryption':'none'}))
        subprocess.run(['git','init','-q',str(root)],check=True)
        return root
    def title(self, root, title, model, effort):
        args,_=board.desktop_plan(root,'role-proj-talk','20260101T000000Z-claude-abcdef','(the request itself)',model,'sess-1',
                                  title=title,project='proj',effort=effort)
        return args['title']
    def test_desktop_title(self):
        root=self.git_root()
        for given in ('X の直し','X の直し · fable xhigh','X の直し · Fable 5.1 max','[local推奨] [model: opus xhigh] X の直し','X の直し [opus]'):
            self.assertEqual(self.title(root,given,'claude-fable-5-2','xhigh'),'X の直し [fable]',given)
        self.assertEqual(self.title(root,'fable の検証','opus','max'),'fable の検証 [opus]')   # a model's word inside the work stays
    def test_codex_thread_name(self):
        root=self.git_root(); f={'host':board.this_host(),'cwd':'~','model':'gpt-6.1-astra','effort':'xhigh'}
        name=lambda t: (lambda argv: argv[argv.index('--name')+1])(board.codex_plan(root,'role-proj-talk','20260101T000000Z-codex-abcdef',None,f,title=t)[0])
        self.assertEqual((name('X の直し'),name('X の直し · astra xhigh')),('X の直し [astra]',)*2)
    def test_case_names(self):
        import board_config as bc
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        bc.validate({**ok,'case_names':{'proj-a':'例の案件'}})
        for bad in ([],{'proj-a':''},{'proj-a':' x'},{'Proj A':'x'},{'proj-a':'x'*31},{'proj-a':1}):
            with self.assertRaisesRegex(ValueError,'case_names'): bc.validate({**ok,'case_names':bad})
    def test_case_joints(self):
        import board_config as bc, sys, window_name
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        bc.validate({**ok,'case_joints':{'proj-a':'','proj-b':' の'}})
        for bad in ([],{'Proj A':'の'},{'proj-a':'xxxxx'},{'proj-a':'['},{'proj-a':'\n'},{'proj-a':1},{'proj-a':None}):
            with self.assertRaisesRegex(ValueError,'case_joints'): bc.validate({**ok,'case_joints':bad})
        # the command a person uses for a title typed by hand reads the same tables as the board
        root=self.git_root()
        (root/'board.options.json').write_text(json.dumps({'case_names':{'proj':'なんでも例'},'case_joints':{'proj':''}}))
        said=lambda *a: subprocess.run([sys.executable,window_name.__file__,'standing',*a,'--model','fable','--board',str(root)],capture_output=True,text=True).stdout.strip()
        self.assertEqual((said('proj','対話所'),said('other','対話所')),('なんでも例対話所 [fable]','otherの対話所 [fable]'))
    def test_the_part_itself(self):
        import window_name
        self.assertEqual(window_name.selftest(),0)

class EffortFloor(EffortFlag):
    """A board whose board.json sets launch_effort_floor refuses a Claude role's worker below it on `request` and
    `launch --request`, in one line naming where the rule is, before anything is posted or written; at or above the
    floor, and with no --effort when the default is at the floor, nothing changes. The owner's own words naming the
    lower effort (--effort-quote) let it through and go to the launch record. A board without the field refuses nothing.
    A Codex role's request is not refused; the floor raises only its default (test_codex_default_is_raised_to_the_floor)."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    RULE='owner-notes/workers.md#effort-floor'
    QUOTE='この確認は high の worker でよい'

    def setUp(self):
        super().setUp()
        cfg=json.loads((self.root/'board.json').read_text()); cfg['launch_effort_floor']={'effort':'xhigh','rule':self.RULE}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Set an effort floor'); board.run(self.root,'push','-q','origin','main')

    def requests(self):
        with board.snapshot(self.root,fresh=True) as snap: return len([e for e in board.read(snap) if e['kind']=='request'])

    def refused(self, p, effort):
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); err=p.stderr.strip()
        self.assertEqual(len(err.splitlines()),1,err)
        for s in (f'effort {effort} ','下限 xhigh ',self.RULE,'--effort-quote'): self.assertIn(s,err)

    def test_request_below_the_floor_is_refused(self):
        import os
        b=self.post_args()
        req=lambda t,*x: self.cli('request',*b,'--thread',t,'--to','claude','--to-session','role-eproj-'+t[-1],*x,ok=False)
        for t,surface,effort in (('2026-01-01-fl-a','desktop','low'),('2026-01-01-fl-b','background','medium'),
                                 ('2026-01-01-fl-c','agent','high'),('2026-01-01-fl-d','desktop','high')):
            self.refused(req(t,'--surface',surface,'--effort',effort),effort)
        self.refused(req('2026-01-01-fl-e','--surface','desktop','--effort','high','--preview'),'high')
        self.refused(req('2026-01-01-fl-f','--surface','desktop','--effort','high','--effort-quote','  '),'high')   # blank words are no words
        os.environ['CLAUDE_EFFORT']='high'   # no --effort and no owner default: the requester's own effort would be the worker's
        self.refused(req('2026-01-01-fl-g','--surface','desktop'),'high')
        self.assertEqual(self.requests(),0); self.assertEqual(list(board.outbox_dir(self.root).glob('*.launch.json')),[])

    def test_at_or_above_the_floor_is_unchanged(self):
        import os
        os.environ['AGENT_BOARD_LAUNCH_EFFORT']='xhigh'
        b=self.post_args()
        for t,x in (('2026-01-01-fu-a',('--effort','xhigh')),('2026-01-01-fu-b',('--effort','max','--reason','新しい極限を worker が導出する')),
                    ('2026-01-01-fu-c',())):
            out=self.cli('request',*b,'--thread',t,'--to','claude','--to-session','role-eproj-'+t[-1],'--surface','desktop',*x).stdout
            self.assertNotIn('下限',out); self.assertEqual(board.launch_record(self.root,self.rid(out))['effort'],(x[1] if x else 'xhigh'))
        # an effort named for a Codex role is used as given
        self.cli('request',*b,'--thread','2026-01-01-fu-d','--to','codex','--to-session','role-eproj-cx','--effort','low','--launch-host','elsewhere')
        self.assertEqual(self.requests(),4)

    def test_codex_default_is_raised_to_the_floor(self):
        import os
        from unittest import mock
        floor={'launch_effort_floor':{'effort':'xhigh'}}
        for own,want in (('','xhigh'),('minimal','xhigh'),('low','xhigh'),('high','xhigh'),('xhigh','xhigh'),('max','max'),('newer-level','newer-level')):
            self.assertEqual(board.codex_default_effort(floor,own),want,own)
            self.assertEqual(board.codex_default_effort({},own),own)   # no floor: the machine's own default, as before
        home=self.base/'codex-home'; home.mkdir(); (home/'config.toml').write_text('model_reasoning_effort = "low"\n')
        b=self.post_args(); b[b.index('--expect-model')+1]='gpt-fixture'
        def effort_of(t,*x):
            out=self.cli('request',*b,'--thread',t,'--to','codex','--to-session','role-eproj-'+t[-1],'--launch-host','elsewhere',*x).stdout
            with board.snapshot(self.root,fresh=True) as snap: ev=next(e for e in board.read(snap) if e['event_id']==self.rid(out))
            return board.parse_codex_details(ev['details']).get('effort')
        with mock.patch.dict(os.environ,{'CODEX_HOME':str(home)}):
            os.environ.pop('AGENT_BOARD_CODEX_EFFORT',None)
            self.assertEqual(effort_of('2026-01-01-fc-a'),'xhigh')                  # config.toml says low
            self.assertEqual(effort_of('2026-01-01-fc-b','--effort','low'),'low')   # an effort the request names
            os.environ['AGENT_BOARD_CODEX_EFFORT']='max'
            self.assertEqual(effort_of('2026-01-01-fc-c'),'max')                    # a higher default is not lowered

    def test_owner_words_let_a_lower_effort_through(self):
        b=self.post_args()
        out=self.cli('request',*b,'--thread','2026-01-01-fq-a','--to','claude','--to-session','role-eproj-a','--surface','desktop',
                     '--effort','high','--effort-quote',self.QUOTE).stdout
        rec=board.launch_record(self.root,self.rid(out))
        self.assertEqual((rec['effort'],rec['effort_quote']),('high',self.QUOTE)); self.assertIn(f'本人の名指し「{self.QUOTE}」',out)
        self.assertIn('--effort high --effort-quote',out)   # the Remote Control fallback line carries the words too
        self.assertIn('at high effort',(board.outbox_dir(self.root)/(self.rid(out)+'.handoff.txt')).read_text())
        p=self.cli('claim','--root',str(self.root),'--agent','claude','--session','role-x','--effort-quote',self.QUOTE,ok=False)
        self.assertIn('--effort-quote is for request and launch only',p.stderr)

    def test_launch_existing_request(self):
        rid=LaunchClaudeRole.incoming(self,'2026-01-01-fl-l')   # posted with no --effort and no default: nothing to refuse
        base=('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--expect-model','claude-opus-5-5')
        for surface in ('desktop','background'):
            self.refused(self.cli(*base,'--surface',surface,'--effort','medium',ok=False),'medium')
        self.assertIsNone(board.launch_record(self.root,rid))
        out=self.cli(*base,'--surface','background','--effort','medium','--effort-quote',self.QUOTE).stdout
        self.assertIn('--effort medium',out); self.assertEqual(board.launch_record(self.root,rid)['effort_quote'],self.QUOTE)
        self.cli(*base,'--surface','desktop','--effort','xhigh'); self.assertNotIn('effort_quote',board.launch_record(self.root,rid))

    def test_config(self):
        import board_config as bc
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        bc.validate({**ok,'launch_effort_floor':{'effort':'xhigh','rule':'x.md#y'}}); bc.validate({**ok,'launch_effort_floor':{'effort':'high'}})
        for bad in ('xhigh',{'effort':'huge'},{'effort':'xhigh','by':'x'},{'effort':'xhigh','rule':3}):
            with self.assertRaisesRegex(ValueError,'launch_effort_floor'): bc.validate({**ok,'launch_effort_floor':bad})
        # a board without the field (the engine's default, a collaborators board) refuses nothing
        board.check_effort_floor(ok,'low',None)
        board.check_effort_floor({'board_format':1,'audience':'collaborators','encryption':'none','sources':['p']},'low',None)
        board.check_effort_floor({**ok,'launch_effort_floor':{'effort':'xhigh'}},'',None)   # no known effort: nothing to compare
        with self.assertRaisesRegex(ValueError,'board.json の launch_effort_floor'):   # no rule written: the field is named
            board.check_effort_floor({**ok,'launch_effort_floor':{'effort':'xhigh'}},'high',None)


class ModelAllow(EffortFlag):
    """A board whose board.json sets launch_model_allow refuses a Claude role's worker on a tier it does not list, on
    `request` (all three surfaces) and `launch --request`, in one line naming where the rule is, before anything is
    posted or written; a listed tier changes nothing. The owner's own words naming that model (--model-quote) let it
    through and go to the launch record (and the Remote Control fallback line). A board without the field, a worker
    with no known model, and a Codex role are not checked."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    RULE='owner-notes/workers.md#opus-only'
    QUOTE='この導出は Fable Max でやって'
    # the requester's transcript is a fixture: the session running the tests must not be read
    KEYS=EffortFlag.KEYS+(board.REQUESTER_TRANSCRIPT_ENV,'CLAUDE_CODE_SESSION_ID')

    def setUp(self):
        import os
        super().setUp()
        cfg=json.loads((self.root/'board.json').read_text()); cfg['launch_model_allow']={'tiers':['opus'],'rule':self.RULE}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Allow Opus only'); board.run(self.root,'push','-q','origin','main')
        self._tx=tempfile.TemporaryDirectory(); self.transcript=Path(self._tx.name)/'requester.jsonl'
        os.environ[board.REQUESTER_TRANSCRIPT_ENV]=str(self.transcript)
        self.owner_said(self.QUOTE)

    def tearDown(self):
        super().tearDown(); self._tx.cleanup()

    def need_reader(self):
        """The words are read by the layer-1 companion (claude-config scripts/lib/owner_turn.py next to this engine, or
        AGENT_BOARD_OWNER_TURN_LIB): a checkout without it cannot let any words through."""
        import os
        if not (os.environ.get(board.OWNER_TURN_LIB_ENV)
                or (board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'owner_turn.py').is_file()):
            self.skipTest('layer-1 owner_turn.py not installed')

    def owner_said(self, *typed, queued=()):
        """The requester's transcript: each typed prompt starts a turn (an assistant reply after it), then the prompts
        the owner typed while the last turn ran."""
        rows=[]; n=0
        def ts():
            nonlocal n; n+=1; return f'2026-01-01T00:{n:02d}:00Z'
        for t in typed:
            rows.append({'type':'user','timestamp':ts(),'message':{'role':'user','content':t}})
            rows.append({'type':'assistant','timestamp':ts(),'message':{'content':[{'type':'text','text':'ok'}]}})
        for t in queued:
            rows.append({'type':'attachment','timestamp':ts(),'attachment':{'type':'queued_command','commandMode':'prompt',
                                                                            'origin':{'kind':'human'},'prompt':t}})
        self.transcript.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')

    def requests(self):
        with board.snapshot(self.root,fresh=True) as snap: return len([e for e in board.read(snap) if e['kind']=='request'])

    def post_fable(self):
        return [x if x!='claude-opus-5-5' else 'claude-fable-5-1' for x in self.post_args()]

    def refused(self, p, model):
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); err=p.stderr.strip()
        self.assertEqual(len(err.splitlines()),1,err)
        for s in (f'model {model} ','(opus)',self.RULE,'--model-quote'): self.assertIn(s,err)

    def test_unlisted_tier_is_refused(self):
        import os
        b=self.post_fable()
        req=lambda t,*x: self.cli('request',*b,'--thread',t,'--to','claude','--to-session','role-eproj-'+t[-1],*x,ok=False)
        for t,surface in (('2026-01-01-ma-a','desktop'),('2026-01-01-ma-b','background'),('2026-01-01-ma-c','agent')):
            self.refused(req(t,'--surface',surface,'--effort','xhigh','--reason','worker が導出する'),'claude-fable-5-1')
        self.refused(req('2026-01-01-ma-d','--surface','desktop','--effort','xhigh','--model-quote','  '),'claude-fable-5-1')   # blank words are no words
        # no --expect-model: the owner's default decides, and it is refused the same way
        b2=[x for i,x in enumerate(self.post_args()) if x!='--expect-model' and self.post_args()[i-1]!='--expect-model']
        os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-fable-5-1'
        self.refused(self.cli('request',*b2,'--thread','2026-01-01-ma-e','--to','claude','--to-session','role-eproj-e','--surface','desktop',
                              '--effort','xhigh',ok=False),'claude-fable-5-1')
        self.assertEqual(self.requests(),0); self.assertEqual(list(board.outbox_dir(self.root).glob('*.launch.json')),[])

    def test_listed_tier_is_unchanged(self):
        b=self.post_args()
        for t,surface in (('2026-01-01-mu-a','desktop'),('2026-01-01-mu-b','background')):
            out=self.cli('request',*b,'--thread',t,'--to','claude','--to-session','role-eproj-'+t[-1],'--surface',surface,'--effort','xhigh').stdout
            self.assertNotIn('掲示板が起こす model',out)
            rec=board.launch_record(self.root,self.rid(out)); self.assertEqual(rec['model'],'claude-opus-5-5'); self.assertNotIn('model_quote',rec)
        # a Codex role is not checked (its models are not Claude tiers)
        self.cli('request',*b[:-2],'--thread','2026-01-01-mu-c','--to','codex','--to-session','role-eproj-cx','--expect-model','gpt-x','--launch-host','elsewhere')
        self.assertEqual(self.requests(),3)

    def test_owner_words_let_another_model_through(self):
        self.need_reader()
        b=self.post_fable()
        out=self.cli('request',*b,'--thread','2026-01-01-mq-a','--to','claude','--to-session','role-eproj-a','--surface','desktop',
                     '--effort','xhigh','--reason','worker が導出する','--model-quote',self.QUOTE).stdout
        rec=board.launch_record(self.root,self.rid(out))
        self.assertEqual((rec['model'],rec['model_quote']),('claude-fable-5-1',self.QUOTE)); self.assertIn(f'本人の名指し「{self.QUOTE}」',out)
        self.assertIn('本人の最後の入力の中の発言と照らした',out)
        self.assertIn('--model-quote',out)   # the Remote Control fallback line carries the words too
        p=self.cli('claim','--root',str(self.root),'--agent','claude','--session','role-x','--model-quote',self.QUOTE,ok=False)
        self.assertIn('--model-quote is for request, launch and codex-reconcile',p.stderr)   # wording since codex-reconcile took the option

    def req_fable(self, thread, quote, *extra):
        return self.cli('request',*self.post_fable(),'--thread',thread,'--to','claude','--to-session','role-eproj-'+thread[-1],
                        '--surface','desktop','--effort','xhigh','--reason','worker が導出する','--model-quote',quote,*extra,ok=False)

    def test_words_from_an_earlier_input_are_refused(self):
        self.need_reader()
        # measured shape: the owner's naming for an earlier request, attached to a later one after the owner moved on
        self.owner_said(self.QUOTE,'その件は全部入れてよし')
        p=self.req_fable('2026-01-01-mw-a',self.QUOTE)
        self.refused(p,'claude-fable-5-1')
        for s in ('本人の最後の入力より前','その後に本人は 1 回話した','この依頼の名指しにならない','その件は全部入れてよし',
                  '起こす前に本人に 1 行で聞く'):
            self.assertIn(s,p.stderr)
        self.assertEqual(self.requests(),0); self.assertEqual(list(board.outbox_dir(self.root).glob('*.launch.json')),[])

    def test_words_typed_while_the_latest_turn_ran_pass(self):
        self.need_reader()
        self.owner_said('資料を置いたよ',queued=(self.QUOTE,'紙は後で'))
        p=self.req_fable('2026-01-01-mw-b',self.QUOTE)
        self.assertEqual(p.returncode,0,p.stderr); self.assertIn(f'本人の名指し「{self.QUOTE}」',p.stdout)
        # a prompt queued before the latest typed one belongs to an earlier input
        q={'type':'attachment','timestamp':'2026-01-01T00:02:00Z','attachment':{'type':'queued_command','commandMode':'prompt',
                                                                               'origin':{'kind':'human'},'prompt':self.QUOTE}}
        rows=[{'type':'user','timestamp':'2026-01-01T00:01:00Z','message':{'role':'user','content':'最初の頼み'}},q,
              {'type':'user','timestamp':'2026-01-01T00:03:00Z','message':{'role':'user','content':'次の頼み'}}]
        self.transcript.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')
        p=self.req_fable('2026-01-01-mw-c',self.QUOTE)
        self.refused(p,'claude-fable-5-1'); self.assertIn('本人の最後の入力より前',p.stderr)

    def test_paraphrase_unreadable_and_codex_requesters_are_refused(self):
        self.need_reader()
        import os
        p=self.req_fable('2026-01-01-mw-d','Fable Max でこの導出を')   # not the owner's words as typed
        self.refused(p,'claude-fable-5-1'); self.assertIn('本人の発言に無い',p.stderr)
        self.owner_said('<cross-session-message from="x">この導出は Fable Max でやって</cross-session-message>')
        p=self.req_fable('2026-01-01-mw-e',self.QUOTE)                  # another session's message is not the owner
        self.refused(p,'claude-fable-5-1'); self.assertIn('本人の発言に無い',p.stderr)
        os.environ[board.REQUESTER_TRANSCRIPT_ENV]=str(self.transcript.parent/'missing.jsonl')
        p=self.req_fable('2026-01-01-mw-f',self.QUOTE)
        self.refused(p,'claude-fable-5-1'); self.assertIn('この機械で読めない',p.stderr)
        os.environ.pop(board.REQUESTER_TRANSCRIPT_ENV)                    # a Codex requester's transcript is not read here
        b=self.post_fable(); b[b.index('--agent')+1]='codex'
        p=self.cli('request',*b,'--thread','2026-01-01-mw-g','--to','claude','--to-session','role-eproj-g','--surface','desktop',
                   '--effort','xhigh','--model-quote',self.QUOTE,ok=False)
        self.refused(p,'claude-fable-5-1'); self.assertIn('agent codex',p.stderr)
        self.assertEqual(self.requests(),0)

    def test_launch_existing_request(self):
        self.need_reader()
        rid=LaunchClaudeRole.incoming(self,'2026-01-01-ma-l')
        base=('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--effort','xhigh','--reason','worker が導出する')
        for surface in ('desktop','background'):
            self.refused(self.cli(*base,'--surface',surface,'--expect-model','claude-fable-5-1',ok=False),'claude-fable-5-1')
        self.assertIsNone(board.launch_record(self.root,rid))
        self.owner_said(self.QUOTE,'別のこと')   # the launcher's words are checked the same way
        self.refused(self.cli(*base,'--surface','background','--expect-model','claude-fable-5-1','--model-quote',self.QUOTE,ok=False),
                     'claude-fable-5-1')
        self.assertIsNone(board.launch_record(self.root,rid))
        self.owner_said(self.QUOTE)
        self.cli(*base,'--surface','background','--expect-model','claude-fable-5-1','--model-quote',self.QUOTE)
        self.assertEqual(board.launch_record(self.root,rid)['model_quote'],self.QUOTE)

    def test_config(self):
        import board_config as bc
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        bc.validate({**ok,'launch_model_allow':{'tiers':['opus'],'rule':'x.md#y'}}); bc.validate({**ok,'launch_model_allow':{'tiers':['opus','sonnet']}})
        for bad in ('opus',{'tiers':[]},{'tiers':'opus'},{'tiers':['opus'],'by':'x'},{'tiers':['opus'],'rule':3},{'tiers':['']}):
            with self.assertRaisesRegex(ValueError,'launch_model_allow'): bc.validate({**ok,'launch_model_allow':bad})
        board.check_model_allow(ok,'claude-fable-5-1',None)                                  # no field: every tier
        board.check_model_allow({**ok,'launch_model_allow':{'tiers':['opus']}},'',None)       # no known model: nothing to compare
        board.check_model_allow({**ok,'launch_model_allow':{'tiers':['opus']}},'claude-opus-5-5',None)
        with self.assertRaisesRegex(ValueError,'board.json の launch_model_allow'):         # no rule written: the field is named
            board.check_model_allow({**ok,'launch_model_allow':{'tiers':['opus']}},'claude-fable-5-1',None)


class VisibleLaunch(EffortFlag):
    """A board with launch_visible starts a Claude role's worker where its owner sees it: --surface background needs the
    owner's own words from the owner's latest input in the requester's window (--background-quote), checked on `request`
    and `launch --request` before anything is posted or written, and a request by one of its card_agents starts nothing:
    the worker opens from a card the owner presses, put up by a Claude desktop session. A board without the field, the
    Remote Control fallback and a requester that did not choose the surface are unchanged."""
    test_order = test_three_surfaces = test_refusals_and_live_note = test_preview_writes_nothing_to_the_outbox = None   # EffortFlag's tests run once, in EffortFlag
    RULE='owner-notes/workers.md#visible'
    QUOTE='今回は見えない形で起こしていいよ'
    KEYS=EffortFlag.KEYS+(board.REQUESTER_TRANSCRIPT_ENV,'CLAUDE_CODE_SESSION_ID','CODEX_THREAD_ID')
    owner_said,need_reader,requests=ModelAllow.owner_said,ModelAllow.need_reader,ModelAllow.requests

    def setUp(self):
        import os
        super().setUp()
        self.configure({'card_agents':['codex'],'rule':self.RULE})
        stub=self.base/'claude-stub'; stub.write_text('#!/bin/sh\necho backgrounded deadbeef\n'); stub.chmod(0o755)
        os.environ.update({'AGENT_BOARD_LAUNCH_DEFAULT':'1','AGENT_BOARD_LAUNCH_CLI':str(stub),'AGENT_BOARD_LAUNCH_EFFORT':'xhigh'})   # the owner's wiring: a CLI worker starts at once
        self._tx=tempfile.TemporaryDirectory(); self.transcript=Path(self._tx.name)/'requester.jsonl'
        os.environ[board.REQUESTER_TRANSCRIPT_ENV]=str(self.transcript)
        self.owner_said('この照合を頼む',self.QUOTE)

    def tearDown(self):
        super().tearDown(); self._tx.cleanup()

    def configure(self, value):
        """The field stands in board.options.json (an engine without it skips it instead of stopping the board)."""
        (self.root/'board.options.json').write_text(json.dumps({'launch_visible':value} if value else {}))
        board.run(self.root,'add','board.options.json'); board.run(self.root,'commit','-q','-m','Set where workers open'); board.run(self.root,'push','-q','origin','main')

    def ask(self, thread, *extra, agent='claude', session='claude-win-9', ok=True):
        b=self.post_args(); b[b.index('--agent')+1]=agent; b[b.index('--session')+1]=session
        return self.cli('request',*b,'--thread','2026-01-01-vis-'+thread,'--to','claude','--to-session','role-eproj-'+thread,*extra,ok=ok)

    def refused(self, p, *words):
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); err=p.stderr.strip()
        self.assertEqual(len(err.splitlines()),1,err)
        for s in (self.RULE,'--background-quote')+words: self.assertIn(s,err)

    def nothing_written(self):
        self.assertEqual(self.requests(),0); self.assertEqual(list(board.outbox_dir(self.root).glob('*.launch.json')),[])

    def test_background_without_the_owners_words_is_refused(self):
        self.need_reader()
        self.refused(self.ask('a','--surface','background',ok=False),'一覧に出ない','desktop')
        self.refused(self.ask('b','--surface','background','--reason','隔離のため',ok=False))                    # the requester's reason is no word of the owner's
        self.refused(self.ask('c','--surface','background','--background-quote','  ',ok=False))
        self.refused(self.ask('d','--surface','background','--background-quote','見えない形で起こす許可を得た',ok=False),'本人の発言に無い')
        self.refused(self.ask('e','--surface','background','--preview',ok=False))
        self.owner_said(self.QUOTE,'次は別の仕事')                                                              # an answer to an earlier question
        self.refused(self.ask('f','--surface','background','--background-quote',self.QUOTE,ok=False),'前の発言')
        self.nothing_written()

    def test_the_owners_words_start_it_and_are_recorded(self):
        self.need_reader()
        out=self.ask('a','--surface','background','--background-quote',self.QUOTE).stdout
        self.assertIn('起動した: backgrounded deadbeef',out); self.assertIn('左の一覧に出ない',out)
        self.assertEqual(board.launch_record(self.root,self.rid(out))['background_quote'],self.QUOTE)

    def test_codex_request_opens_by_a_card(self):
        import os
        os.environ['CLAUDE_CODE_ENTRYPOINT']='claude-desktop'                                                     # inherited by a Codex process a Claude window started
        out=self.ask('a','--expect-model','claude-fable-5-1','--title','照合',agent='codex',session='codex-win-1').stdout
        self.assertNotIn('起動した',out); self.assertIn('card',out); self.assertNotIn('"prompt"',out)            # nothing started, no arguments a Codex window cannot use
        rid=self.rid(out)
        self.assertIn(f'--request {rid} --surface card',out); self.assertEqual(self.requests(),1)
        rec=board.launch_record(self.root,rid); self.assertEqual((rec['surface'],rec['model'],rec['effort']),('desktop','claude-fable-5-1','xhigh'))
        # the Claude window puts the card up: a proposal, with the model, effort and hand-off the request was made with
        base=['--root',str(self.root),'--agent','claude','--session','claude-win-2','--request',rid]
        card=self.cli('launch',*base,'--surface','card').stdout; self.assertNotIn('起動した',card)
        args=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())
        self.assertEqual((args['initiation'],args['model'],args['effort'],args['title']),('own_initiative','claude-fable-5-1','xhigh','照合 [fable]'))
        self.assertIn(rid,args['prompt']); self.assertIn(json.dumps(args,ensure_ascii=False),card)
        self.cli('launch',*base,'--surface','desktop')
        self.assertEqual(json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['initiation'],'user_asked')
        # a Codex window's own `launch` starts nothing either
        again=self.cli('launch','--root',str(self.root),'--agent','codex','--session','codex-win-1','--request',rid).stdout
        self.assertNotIn('起動した',again); self.assertIn('card',again)

    def test_codex_background_needs_the_words_too(self):
        from unittest import mock
        p=self.ask('a','--surface','background','--background-quote',self.QUOTE,agent='codex',session='codex-win-1',ok=False)
        self.refused(p,'card'); self.nothing_written()                                                            # this process is not that Codex window: its owner's words cannot be read
        with mock.patch.object(board,'codex_owner_turns',lambda s: ['前の問い','うん、'+self.QUOTE]):
            self.assertEqual(board.owner_latest_words('codex','codex-win-1',self.QUOTE),(True,''))
            self.assertFalse(board.owner_latest_words('codex','codex-win-1','前の問い')[0])

    def test_unchanged_elsewhere(self):
        import os
        # a requester that did not choose the surface keeps its default (a terminal: the CLI line), said to be unlisted
        out=self.ask('a').stdout; self.assertIn('起動した: backgrounded deadbeef',out); self.assertIn('左の一覧に出ない',out)
        # the Remote Control fallback of a desktop request needs no words: that worker is listed where the owner reads
        desk=self.ask('b','--surface','desktop').stdout
        line=next(l for l in desk.splitlines() if 'AGENT_BOARD_LAUNCH_REMOTE_CONTROL=follow' in l)
        ran=subprocess.run(line.strip(),shell=True,capture_output=True,text=True)
        self.assertEqual(ran.returncode,0,ran.stderr); self.assertIn('起動した',ran.stdout); self.assertNotIn('左の一覧に出ない',ran.stdout)
        # ... the same line without that mark is a hidden start
        rid=self.rid(self.ask('c','--surface','desktop').stdout)
        self.refused(self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','background',ok=False))
        # a board without the field: as before
        self.configure(None)
        self.assertIn('起動した',self.ask('d','--surface','background').stdout)
        self.assertIn('起動した',self.ask('e',agent='codex',session='codex-win-1').stdout)

    def test_option_and_field(self):
        import board_config as bc
        p=self.ask('a','--surface','desktop','--background-quote',self.QUOTE,ok=False); self.assertEqual(p.returncode,2); self.assertIn('--surface background',p.stderr)
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        bc.validate({**ok,'launch_visible':{'card_agents':['codex'],'rule':'x.md#y'}}); bc.validate({**ok,'launch_visible':{}})
        for bad in ('yes',{'card_agents':'codex'},{'card_agents':['']},{'agents':['codex']},{'rule':3}):
            with self.assertRaisesRegex(ValueError,'launch_visible'): bc.validate({**ok,'launch_visible':bad})
        with self.assertRaisesRegex(ValueError,'owner boards'):
            bc.validate({'board_format':1,'audience':'collaborators','encryption':'none','sources':['p'],'launch_visible':{}})


class ProjectModelAllow(ModelAllow):
    """launch_model_by_project narrows the model list for a listed project's requests (CONTRACT.md#launch-model-by-project):
    a Claude role's worker on Fable for the listed project is refused on `request` and `launch --request` unless the
    owner's own words of this request are in --model-quote; another project, and a board without the field, keep the
    board-wide list; a Codex role's worker on a family the project does not list is refused the same way."""
    test_unlisted_tier_is_refused = test_listed_tier_is_unchanged = test_owner_words_let_another_model_through = None
    test_words_from_an_earlier_input_are_refused = test_words_typed_while_the_latest_turn_ran_pass = None
    test_paraphrase_unreadable_and_codex_requesters_are_refused = test_launch_existing_request = test_config = None
    RULE='owner-notes/workers.md#paperwork-on-opus'
    BY={'projects':{'oproj':{'tiers':['opus'],'codex':['sol']}},'rule':RULE}

    def setUp(self):
        super().setUp()
        self.set_cfg(allow={'tiers':['opus','fable'],'rule':'owner-notes/workers.md#opus-and-fable'},by=self.BY)

    def set_cfg(self, allow=None, by=None):
        board.run(self.root,'pull','--ff-only','--quiet')   # the clone transport's posts land on the remote first (measured: the push was rejected)
        cfg=json.loads((self.root/'board.json').read_text())
        for k,v in (('launch_model_allow',allow),('launch_model_by_project',by)):
            if v is None: cfg.pop(k,None)
            else: cfg[k]=v
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Project model list'); board.run(self.root,'push','-q','origin','main')

    def args_for(self, project, model='claude-opus-5-5'):
        b=self.post_args(); src=self.base/project
        if not src.exists(): subprocess.run(['git','init','-q','-b','main',str(src)],check=True)
        b[b.index('--source')+1]=str(src); b[b.index('--project')+1]=project; b[b.index('--expect-model')+1]=model
        return b

    def req(self, project, thread, model, *extra, ok=False):
        return self.cli('request',*self.args_for(project,model),'--thread',thread,'--to','claude','--to-session','role-'+project+'-w',
                        '--surface','desktop','--effort','xhigh','--reason','worker が書く',*extra,ok=ok)

    def codex(self, project, thread, model, *extra, ok=False):
        b=self.args_for(project); i=b.index('--expect-model'); b[i+1]=model
        return self.cli('request',*b,'--thread',thread,'--to','codex','--to-session','role-'+project+'-cx','--launch-host','elsewhere',*extra,ok=ok)

    def test_office_project_refuses_fable(self):
        p=self.req('oproj','2026-01-01-pm-a','claude-fable-5-1')
        self.refused(p,'claude-fable-5-1'); self.assertIn('project oproj の依頼で',p.stderr)
        p=self.req('oproj','2026-01-01-pm-b','claude-fable-5-1','--model-quote','  ')   # blank words are no words
        self.refused(p,'claude-fable-5-1')
        self.assertEqual(self.requests(),0); self.assertEqual(list(board.outbox_dir(self.root).glob('*.launch.json')),[])
        out=self.req('oproj','2026-01-01-pm-c','claude-opus-5-5',ok=True).stdout                  # the listed tier is unchanged
        self.assertNotIn('掲示板が',out); self.assertEqual(board.launch_record(self.root,self.rid(out))['model'],'claude-opus-5-5')

    def test_owner_words_pass_in_office_project(self):
        self.need_reader()
        out=self.req('oproj','2026-01-01-pm-d','claude-fable-5-1','--model-quote',self.QUOTE,ok=True).stdout
        self.assertIn(f'project oproj の依頼で起こす model (opus) に無い claude-fable-5-1 で起こす = 本人の名指し「{self.QUOTE}」',out)
        self.assertEqual(board.launch_record(self.root,self.rid(out))['model_quote'],self.QUOTE)
        p=self.req('oproj','2026-01-01-pm-e','claude-fable-5-1','--model-quote','Fable Max でこの導出を')   # a paraphrase
        self.refused(p,'claude-fable-5-1'); self.assertIn('本人の発言に無い',p.stderr)

    def test_other_projects_keep_the_board_list(self):
        out=self.req('pproj','2026-01-01-pm-f','claude-fable-5-1',ok=True).stdout                 # a project not listed
        self.assertEqual(board.launch_record(self.root,self.rid(out))['model'],'claude-fable-5-1'); self.assertNotIn('本人の名指し',out)
        self.set_cfg(allow={'tiers':['opus','fable'],'rule':'x.md#y'},by=None)                     # a board without the field
        out=self.req('oproj','2026-01-01-pm-g','claude-fable-5-1',ok=True).stdout
        self.assertEqual(board.launch_record(self.root,self.rid(out))['model'],'claude-fable-5-1')

    def test_codex_family_in_office_project(self):
        p=self.codex('oproj','2026-01-01-pc-a','gpt-6.2-astra')
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); err=p.stderr.strip(); self.assertEqual(len(err.splitlines()),1,err)
        for s in ('Codex の worker の系統 astra','project oproj の依頼で','(sol)',self.RULE,'--expect-model sol','--model-quote'): self.assertIn(s,err)
        self.assertEqual(self.requests(),0)
        self.codex('oproj','2026-01-01-pc-b','gpt-6.2-sol',ok=True)                                # the listed family
        self.codex('pproj','2026-01-01-pc-c','gpt-6.2-astra',ok=True)                              # a project not listed
        self.codex('oproj','2026-01-01-pc-d','gpt-x',ok=True)                                      # no family to read: not checked
        self.assertEqual(self.requests(),3)
        self.need_reader()
        p=self.codex('oproj','2026-01-01-pc-e','gpt-6.2-astra','--model-quote','Astra でやって')    # not the owner's words
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); self.assertIn('本人が今回の依頼で指定した版を確認できない',p.stderr)
        self.owner_said('この件は gpt-6.2-astra でやって')
        out=self.codex('oproj','2026-01-01-pc-f','gpt-6.2-astra','--model-quote','この件は gpt-6.2-astra でやって',ok=True).stdout
        self.assertIn('本人の名指し「この件は gpt-6.2-astra でやって」',out); self.assertEqual(self.requests(),4)

    def incoming_for(self, project, thread):
        b=self.args_for(project); b[b.index('--session')+1]='role-'+project+'-coauthor'
        out=self.cli('request',*b,'--thread',thread,'--to','claude','--to-session','role-'+project+'-r','--surface','background','--no-launch').stdout
        rid=self.rid(out)
        for f in board.outbox_dir(self.root).glob(rid+'.*'): f.unlink()   # the poster's machine kept those, not this one
        return rid

    def test_launch_refuses_in_office_project(self):
        base=lambda rid: ('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,
                          '--effort','xhigh','--reason','worker が書く','--surface','background','--expect-model','claude-fable-5-1')
        rid=self.incoming_for('oproj','2026-01-01-pl-a')                                           # posted on Opus, launched on Fable
        p=self.cli(*base(rid),ok=False); self.refused(p,'claude-fable-5-1'); self.assertIn('project oproj の依頼で',p.stderr)
        self.assertIsNone(board.launch_record(self.root,rid))
        rid=self.incoming_for('pproj','2026-01-01-pl-b')
        self.cli(*base(rid)); self.assertEqual(board.launch_record(self.root,rid)['model'],'claude-fable-5-1')

    def test_project_list_only_narrows_and_config(self):
        import board_config as bc
        ok={'board_format':1,'audience':'owner','encryption':'none'}
        wide={'tiers':['opus'],'rule':'x.md#y'}
        narrow={'projects':{'oproj':{'tiers':['opus','fable']}},'rule':'x.md#z'}
        with self.assertRaisesRegex(ValueError,r'model claude-fable-5-1 .*project oproj の依頼で起こす model \(opus\)'):   # fable is not widened in
            board.check_model_allow({**ok,'launch_model_allow':wide,'launch_model_by_project':narrow},'claude-fable-5-1',None,project='oproj')
        board.check_model_allow({**ok,'launch_model_by_project':narrow},'claude-fable-5-1',None,project='oproj')   # no board-wide list: the project's
        with self.assertRaisesRegex(ValueError,'x.md#z'):
            board.check_model_allow({**ok,'launch_model_by_project':{'projects':{'oproj':{'tiers':['opus']}},'rule':'x.md#z'}},
                                    'claude-fable-5-1',None,project='oproj')
        board.check_model_allow({**ok,'launch_model_by_project':narrow},'claude-sonnet-5',None,project='pproj')   # not listed
        bc.validate({**ok,'launch_model_by_project':narrow}); bc.validate({**ok,'launch_model_allow':wide,'launch_model_by_project':narrow})
        bc.validate({**ok,'launch_model_by_project':{'projects':{'oproj':{'codex':['sol']}}}})
        for bad in ('x',{'projects':{}},{'projects':{'oproj':['opus']}},{'projects':{'oproj':{}}},{'projects':{'oproj':{'tiers':[]}}},
                    {'projects':{'oproj':{'model':['opus']}}},{'projects':{'Bad Key':{'tiers':['opus']}}},
                    {'projects':{'oproj':{'tiers':['opus']}},'rule':3},{'projects':{'oproj':{'tiers':['opus']}},'by':'x'}):
            with self.assertRaisesRegex(ValueError,'launch_model_by_project'): bc.validate({**ok,'launch_model_by_project':bad})
        with self.assertRaisesRegex(ValueError,'重ならない'):
            bc.validate({**ok,'launch_model_allow':wide,'launch_model_by_project':{'projects':{'oproj':{'tiers':['fable']}}}})


class PolicyStage(EffortFlag):
    """A request's policy stage (CONTRACT.md#policy-stage-check): --stage policy|implement|exempt and its quote, file
    or reason go into the request's details; a board whose board.json sets policy_stage_check prints one notice line
    for an unmarked request, an implementation quoting no confirmed policy, an exempt mark without its item number, and
    names the reply-drafting case. A board without the field says nothing, and nothing is ever refused. Every worker's
    hand-off text starts step 3 with the policy-first stop."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    RULE='owner-notes/policy.md'

    def turn_on(self):
        cfg=json.loads((self.root/'board.json').read_text()); cfg['policy_stage_check']={'rule':self.RULE,'confirmed_words':['FIXTURE-OK']}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Turn the policy stage check on'); board.run(self.root,'push','-q','origin','main')

    def details(self, rid):
        with board.snapshot(self.root,fresh=True) as snap:
            return next(e for e in board.read(snap) if e['event_id']==rid).get('details') or ''

    def test_off_by_default_and_marks_recorded(self):
        b=self.post_args()
        p=self.cli('request',*b,'--thread','2026-01-01-ps-a','--to','codex','--to-session','codex-x')
        self.assertNotIn('段の印',p.stderr)                                   # no board.json field: no notice
        p=self.cli('request',*b,'--thread','2026-01-01-ps-b','--to','codex','--to-session','codex-x',
                   '--policy-quote','その案で  進めて')                       # a quote alone means implement
        d=self.details(self.rid(p.stdout))
        self.assertIn('policy-stage: implement',d); self.assertIn('policy-quote: その案で 進めて',d)

    def test_notices(self):
        self.turn_on(); b=self.post_args()
        req=lambda t,*x: self.cli('request',*b,'--thread',t,'--to','codex','--to-session','codex-x',*x)
        err=req('2026-01-01-ps-c').stderr                                       # unmarked
        self.assertIn('段の印が無い',err); self.assertIn(self.RULE,err)
        self.assertEqual(len([l for l in err.splitlines() if '段の印' in l]),1)
        self.assertIn('確認済みの方針の引用',req('2026-01-01-ps-d','--stage','implement').stderr)   # implement, no quote or file
        self.assertIn('見つからない',req('2026-01-01-ps-e','--stage','implement','--policy-ref','no/such/policy.md').stderr)
        self.assertIn('--stage-reason',req('2026-01-01-ps-f','--stage','exempt').stderr)
        for k,reason in enumerate(('もう決まっている','9: 範囲外の番号')):
            self.assertIn('--stage-reason',req(f'2026-01-01-ps-f{k}','--stage','exempt','--stage-reason',reason).stderr)
        for k,x in enumerate((('--stage','policy'),('--stage','exempt','--stage-reason','1: 記録の書き換えだけ'),
                              ('--stage','implement','--policy-quote','この方針でいい'))):
            err=req(f'2026-01-01-ps-g{k}',*x).stderr
            self.assertNotIn('⚠️',err); self.assertNotIn('段の印',err)
        self.assertIn('返信・返答の起草',req('2026-01-01-ps-h','--summary','共同研究者への返信案を書く').stderr)
        self.assertNotIn('返信・返答の起草',req('2026-01-01-ps-i','--summary','共同研究者への返信の方針だけを出す').stderr)
        self.assertNotIn('返信・返答の起草',req('2026-01-01-ps-j','--summary','返信案を書く (FIXTURE-OK)').stderr)   # the board's own words

    def test_handoff_starts_step_three_with_the_stop(self):
        texts=[board.codex_handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',
                                        'fixture/spec.md',{'model':'fixture-model','effort':'high'})]
        for surface in ('desktop','background','agent'):
            texts.append(board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-claude-000001',
                                            'fixture/spec.md','fixture-model','high',surface=surface))
        for t in texts:
            step3=t.split('\n3. ',1)[1]
            self.assertTrue(step3.startswith('If the spec asks for an implementation'),step3[:80])
            self.assertIn('policy-before-implementation.md#delegating',step3)
            self.assertIn('Otherwise do the work the spec asks for; when done',step3)


class ClaimModelCheck(unittest.TestCase):
    """A claim that does not match the request's launch record is refused: another model tier (the transcript decides,
    not the label in --session-name; --model-ok passes), and a subagent (Agent tool) claiming a request launched for a
    desktop window (--subagent-ok passes; --surface agent is the request for a subagent). A subagent shares its parent's
    session id, so the actor is the transcript whose last tool call is the claim (the parent's or a subagents/ file)."""
    def test_claim_model_against_launch_record(self):
        import os, argparse
        companion=board.ENGINE.parent.parent/'claude-config'/'scripts'/'lib'/'session_model.py'
        if not companion.is_file(): self.skipTest('the claude-config companion is not next to this engine')
        td=tempfile.TemporaryDirectory(); base=Path(td.name)
        root=base/'board'; (root/'.local').mkdir(parents=True)
        sdir,pdir,adir=base/'sessions',base/'projects',base/'app'; sdir.mkdir(); (pdir/'-w').mkdir(parents=True); adir.mkdir()
        native='abcdef01-0000-4000-8000-000000000001'
        rid='20260101T000000Z-claude-0000aa'
        def line(model,cmd=None,ts='2026-01-01T00:00:00Z'):
            content=[{'type':'tool_use','name':'Bash','input':{'command':cmd}}] if cmd else [{'type':'text','text':'x'}]
            return json.dumps({'type':'assistant','message':{'model':model,'content':content},'timestamp':ts})+'\n'
        def parent(model,cmd='git status'): (pdir/'-w'/(native+'.jsonl')).write_text(line(model)+line(model,cmd))
        def subagent(model,cmd):
            d=pdir/'-w'/native/'subagents'; d.mkdir(parents=True,exist_ok=True)
            (d/'agent-a1.jsonl').write_text(line(model)+line(model,cmd,'2026-01-01T00:00:05Z'))
        claim_cmd=f'python3 board.py claim --request {rid} --session role-p-w'
        keys=('CLAUDE_SESSIONS_DIR','CLAUDE_PROJECTS_DIR','CLAUDE_DESKTOP_SESSIONS_DIR','CLAUDE_CODE_SESSION_ID')
        saved={k:os.environ.get(k) for k in keys}
        os.environ.update({'CLAUDE_SESSIONS_DIR':str(sdir),'CLAUDE_PROJECTS_DIR':str(pdir),'CLAUDE_DESKTOP_SESSIONS_DIR':str(adir),
                           'CLAUDE_CODE_SESSION_ID':native})
        a=argparse.Namespace(command='claim',agent='claude',model_ok=False,subagent_ok=False,request=rid,root=root,session='role-p-w',
                             session_name='abcdef01 (claude-fable-5-1)')
        try:
            parent('claude-opus-5-5',claim_cmd)
            board.claim_model_check(a)   # no launch record = nothing to compare
            board.write_launch_record(root,rid,model='claude-fable-5-1',effort='high',surface='desktop')
            with self.assertRaises(ValueError) as cm: board.claim_model_check(a)
            self.assertIn('claude-opus-5-5',str(cm.exception)); self.assertIn('--model-ok',str(cm.exception))
            a.model_ok=True; board.claim_model_check(a)
            a.model_ok=False; parent('claude-fable-5-1',claim_cmd); board.claim_model_check(a)
            # a Fable subagent of an Opus parent claims (measured shape): the subagent is the actor
            parent('claude-opus-5-5'); subagent('claude-fable-5-1',claim_cmd)
            with self.assertRaises(ValueError) as cm: board.claim_model_check(a)   # a desktop request claimed by a subagent
            self.assertIn('subagent',str(cm.exception)); self.assertIn('--subagent-ok',str(cm.exception))
            a.subagent_ok=True; board.claim_model_check(a)                          # accepted, and its model (fable) matches
            a.subagent_ok=False
            board.write_launch_record(root,rid,model='claude-fable-5-1',effort='high',surface='agent')
            board.claim_model_check(a)                                               # a request meant for a subagent
            subagent('claude-opus-5-5',claim_cmd)
            with self.assertRaises(ValueError) as cm: board.claim_model_check(a)   # the subagent's own model is compared
            self.assertIn('this subagent',str(cm.exception))
        finally:
            for k,v in saved.items():
                if v is None: os.environ.pop(k,None)
                else: os.environ[k]=v
            td.cleanup()


class OptimisticPost(Transport):
    """A post right after this machine fetched or pushed does not fetch again (one round trip saved); when the remote
    moved meanwhile, the rejected push makes it fetch and revalidate, and a competing claim is still refused."""
    def _count_fetches(self):
        import board_transport as bt
        calls=[]; orig=bt.Repo.fetch
        def counted(repo): calls.append(1); return orig(repo)
        bt.Repo.fetch=counted
        return calls, (lambda: setattr(bt.Repo,'fetch',orig))
    def test_fresh_machine_posts_without_a_fetch_and_a_moved_remote_still_lands(self):
        if bt.transport()=='clone': self.skipTest('clone transport always clones')
        r,c,sub=chain()
        board.post(self.root,r)                                    # stamps last-fetch via the push
        calls,restore=self._count_fetches()
        try:
            board._FETCHED.clear()
            board.post(self.root,c)                                # optimistic: no fetch
            self.assertEqual(calls,[])
            # the remote moves (a raw commit through the clone transport), then an optimistic post is rejected once and lands
            note=event('note',5,agent='claude',thread='2026-09-06-other'); note['request_id']=note['event_id']
            self.import_record(note)
            board._FETCHED.clear()
            board.post(self.root,sub)
            self.assertEqual(len(calls),1)                         # exactly one fetch, after the rejection
            with board.snapshot(self.root,fresh=True) as snap:
                es=board.read(snap); self.assertEqual(len(es),4)
                self.assertEqual(reduce_workflow([e for e in es if e['thread_id']==r['thread_id']],NOW+dt.timedelta(seconds=30))['status'],'submitted')
        finally: restore()
    def test_competing_claim_is_refused_even_when_the_first_read_was_optimistic(self):
        if bt.transport()=='clone': self.skipTest('clone transport always clones')
        r,c,_=chain(); board.post(self.root,r)
        competitor=event('claim',2); competitor['actor']['instance']='codex@fixture/competitor'
        self.import_record(competitor)                             # lands on the remote behind this machine's back
        board._FETCHED.clear()
        with self.assertRaisesRegex(ValueError,'live claim'):
            board.post(self.root,c)                                # optimistic read lacks it; the push is rejected; fresh read refuses


class TransportClone(Transport):
    """The previous transport (AGENT_BOARD_TRANSPORT=clone) still passes the transport tests."""
    def setUp(self):
        import os
        self._saved=os.environ.get('AGENT_BOARD_TRANSPORT'); os.environ['AGENT_BOARD_TRANSPORT']='clone'
        super().setUp()
    def tearDown(self):
        import os
        super().tearDown()
        if self._saved is None: os.environ.pop('AGENT_BOARD_TRANSPORT',None)
        else: os.environ['AGENT_BOARD_TRANSPORT']=self._saved


class CollaboratorBoardsClone(CollaboratorBoards):
    """A board inside a project through the previous transport."""
    def setUp(self):
        import os
        self._saved=os.environ.get('AGENT_BOARD_TRANSPORT'); os.environ['AGENT_BOARD_TRANSPORT']='clone'
        super().setUp()
    def tearDown(self):
        import os
        super().tearDown()
        if self._saved is None: os.environ.pop('AGENT_BOARD_TRANSPORT',None)
        else: os.environ['AGENT_BOARD_TRANSPORT']=self._saved


class ReviewFormUnit(unittest.TestCase):
    """The accept review form (CONTRACT.md#accept-review-form) judged on its own: a check that only names an artifact,
    a missing check, unsorted questions, a ground outside the closed list and a malformed leftover line are refused in
    one message naming the rule; a full form is written as review-* lines with the posts elsewhere that build on the
    request, the reviewing window's count and compactions, and a warning when the requesting window accepts its own
    request."""
    CFG={'accept_review_form':{'rule':'owner-notes/review.md#review-desk'}}

    def ns(self, req, **kw):
        import argparse
        base=dict(command='accept',policy='ordinary',session_name='abcd1234 (opus)',checked=[],decided=[],owner_ruling=[],
                  no_questions=False,leftover=[],request=req['event_id'],verdict=['提出が足した 3 点 → 選択肢 (ii)'])
        base.update(kw); return argparse.Namespace(**base)

    def form(self, events, **kw):
        from unittest import mock
        with mock.patch.object(board,'_compactions',return_value=None):
            return board.review_form(self.ns(events[0],**kw),events,self.CFG,{'details':None})

    def refused(self, events, needle, **kw):
        with self.assertRaises(ValueError) as cm: self.form(events,**kw)
        msg=str(cm.exception)
        self.assertIn('owner-notes/review.md#review-desk',msg); self.assertIn(needle,msg)
        return msg

    def test_refusals(self):
        ev=list(chain())
        self.refused(ev,'--checked',no_questions=True)                                   # no check at all
        for bare in ('proj@1a2b3c4d','results/example.md','plans/x.md#sec-2','https://example.org/r/1'):
            self.refused(ev,'指すだけ',checked=[bare],no_questions=True)                    # an artifact named, nothing checked
        self.refused(ev,'--no-questions',checked=['回した x.py → 12 件で合う'])              # questions not sorted
        self.refused(ev,'一緒に',checked=['回した x.py → 合う'],no_questions=True,decided=['A か B => A (理由)'])
        self.refused(ev,'ground',checked=['回した x.py → 合う'],owner_ruling=['urgent: 送るか'])
        self.refused(ev,'ground',checked=['回した x.py → 合う'],owner_ruling=['outbound:   '])
        self.refused(ev,"'in ",checked=['回した x.py → 合う'],no_questions=True,leftover=['maybe: 残りの道具の直し'])
        self.refused(ev,'長すぎる',checked=['回した x.py → 合う '+'x'*4100],no_questions=True)
        # the conclusion is not re-picked from the submission's facts (measured: every check confirmed facts, none the choice)
        self.refused(ev,'--verdict',checked=['回した x.py → 合う'],no_questions=True,verdict=[])
        for bad in ('選択肢 (i)','提出の 3 点 →','→ (ii)','none:','none:   '):
            self.refused(ev,"'none: <理由>'",checked=['回した x.py → 合う'],no_questions=True,verdict=[bad])

    def test_precedent_reason_without_premise_warns(self):
        # a question closed "as the earlier decision says" with no word for that decision's premise: a warning and a
        # count in the event, never a refusal (claude-config conventions/actor-attribution.md#premise-before-rank)
        import contextlib, io
        ev=list(chain())
        bare='机の置き場を替えるか => 今のまま (台帳 D7 の 2 = 本人の裁定が会場の机と決めている)'
        with_premise='椅子の数を替えるか => 今のまま (依頼元の判断どおり。 その前提 = 参加者の数は変わっておらず今も成り立つ)'
        err=io.StringIO()
        with contextlib.redirect_stderr(err):
            d=self.form(ev,checked=['回した count.py → 合う'],decided=[bare,with_premise,'A か B => A (中身の理由)'])
        self.assertIn('review-premise-unshown: 1',d.splitlines())
        self.assertIn('前の決定の参照だけ',err.getvalue()); self.assertIn('机の置き場',err.getvalue())
        self.assertNotIn('椅子の数',err.getvalue())
        err=io.StringIO()
        with contextlib.redirect_stderr(err):
            d=self.form(ev,checked=['回した count.py → 合う'],decided=[with_premise,'X => Y (推す答えどおり、 何も変えない)'])
        self.assertNotIn('review-premise-unshown',d)
        self.assertNotIn('前の決定の参照だけ',err.getvalue())

    def test_leftover_waiting_on_the_owner_without_carrier_warns(self):
        # a leftover that waits on the owner's action outside the chat and names no open request, TODO or question:
        # a warning, never a refusal (measured: the leftover of an accepted request waited for the owner to fold a
        # section, nothing carried it, and the trial stalled for a day)
        import contextlib, io
        from unittest import mock
        ev=list(chain())
        bare='in plans/p.md 6 節: 畳みの試し (甲野さんが試しの区画を 1 回畳む) → 通れば設定'
        carried=bare+' = 次の依頼 20260101T000000Z-claude-0000aa'
        owner_word='out: 本人が見出しを押したら続ける (TODO 2026-12-21-tsugi-no-shiken)'
        plain='out: 試験 6〜14 と知らせ'
        err=io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.dict(self.CFG,{'owner_names':['甲野']}):
            d=self.form(ev,checked=['回した x.py → 合う'],no_questions=True,leftover=[bare,carried,owner_word,plain])
        self.assertIn('review-leftover: '+bare,d.splitlines())
        self.assertEqual(err.getvalue().count('担い手'),1); self.assertIn('甲野さんが試しの区画',err.getvalue())
        err=io.StringIO()
        with contextlib.redirect_stderr(err):
            self.form(ev,checked=['回した x.py → 合う'],no_questions=True,leftover=[bare])
        self.assertNotIn('担い手',err.getvalue(),'without owner_names a name is not the owner (the general word still is)')
        self.assertEqual(board.leftover_without_carrier(['out: 本人が区画を畳むまで待つ'],{}),['out: 本人が区画を畳むまで待つ'])
        self.assertFalse(board._CARRIER_RE.search('in plans/2026-01-02-an-example-policy.md 6 節'))

    def test_full_form_is_recorded(self):
        ev=list(chain())
        d=self.form(ev,checked=['回した python3 count.py → 12 件で数が合う'],decided=['A か B => A (中身の理由)'],
                    owner_ruling=['outbound: 共著者に送るか'],leftover=['in plans/p.md#5: 道具の段','out: 別の面の網'])
        for line in ('review-check: 回した python3 count.py → 12 件で数が合う','review-decided: A か B => A (中身の理由)',
                     'review-owner: outbound: 共著者に送るか','review-leftover: in plans/p.md#5: 道具の段','review-leftover: out: 別の面の網',
                     'review-prior: 0','review-nth: 1','review-compactions: unknown (no transcript on this machine)'):
            self.assertIn(line,d.splitlines())
        self.assertNotIn('review-self',d)
        self.assertIn('review-verdict: 提出が足した 3 点 → 選択肢 (ii)',d.splitlines())
        d=self.form(ev,checked=['照らした §2 の数 → 合う'],no_questions=True,
                    verdict=['none: 依頼は結論を選ばせていない','足したもの無し -> そのまま'])
        self.assertIn('review-verdict: none: 依頼は結論を選ばせていない',d.splitlines())
        self.assertIn('review-verdict: 足したもの無し -> そのまま',d.splitlines())
        self.assertIn('review-questions: none',self.form(ev,checked=['照らした §2 の数 → 合う'],no_questions=True).splitlines())
        from unittest import mock
        with mock.patch.object(board,'_compactions',return_value=3):
            d=board.review_form(self.ns(ev[0],checked=['照らした → 合う'],no_questions=True),ev,self.CFG,{'details':'policy-stage: exempt'})
        self.assertEqual(d.splitlines()[0],'policy-stage: exempt')                      # earlier details are kept first
        self.assertIn('review-compactions: 3',d.splitlines())
        import os
        with mock.patch.dict(os.environ,{'CLAUDE_CODE_SESSION_ID':'','CODEX_THREAD_ID':''}):
            d=self.form(ev,checked=['照らした → 合う'],no_questions=True,session_name=None)
        self.assertIn('review-nth: unknown (no --session-name, no session environment)',d.splitlines())
        self.assertNotIn('review-window',d)
        # Without --session-name the session environment names the window (measured: such receipts were all `unknown`)
        with mock.patch.dict(os.environ,{'CLAUDE_CODE_SESSION_ID':'feed1234-0000-4000-8000-000000000009'}):
            d=self.form(ev,checked=['照らした → 合う'],no_questions=True,session_name=None).splitlines()
        self.assertIn('review-nth: 1',d); self.assertIn('review-window: feed1234',d)

    def test_prior_decisions_and_window_count(self):
        r,c,sub=chain()
        r['references']=['proj/plans/2026-01-06-tool-fixes-results.md','proj/SESSION.md']
        later=event('request',9,thread='2026-01-07-tool-fixes-implement')
        later['references']=['other/plans/2026-01-06-tool-fixes-results.md#next']           # built on the same results file
        later['details']='policy-stage: implement\npolicy-quote: それで進めて'
        named=event('note',10,thread='2026-01-08-elsewhere'); named['summary']=f"{r['event_id']} の続き"   # names the request
        generic=event('note',11,thread='2026-01-08-generic'); generic['references']=['x/SESSION.md']      # a generic name only
        same=event('note',12); same['references']=['proj/plans/2026-01-06-tool-fixes-results.md']  # this thread
        old=event('accept',13,thread='2026-01-01-old'); old['actor']['task']='abcd1234 (opus)'           # this window's earlier review
        ev=[r,c,sub,later,named,generic,same,old]
        prior=board.review_prior(ev,r,[sub])
        self.assertEqual([e['event_id'] for e,_ in prior],[later['event_id'],named['event_id']])
        d=self.form(ev,checked=['照らした → 合う'],no_questions=True).splitlines()
        self.assertIn(f"review-prior: 2 ({later['event_id']}, {named['event_id']})",d)
        self.assertIn('review-nth: 2',d)

    def test_prior_decision_named_only_in_another_request_spec(self):
        # The follow-up request that carried the owner's answer named only its own spec, and only that spec named the
        # results file under review (measured): one hop through a referenced spec finds it. Files are read, never run;
        # a path outside the workspace, a link and a commit are not opened.
        with tempfile.TemporaryDirectory(prefix='review-prior-') as tmp:
            ws=Path(tmp)
            (ws/'proj/plans').mkdir(parents=True)
            (ws/'proj/plans/2026-01-07-impl-spec.md').write_text('基準 = proj/plans/2026-01-06-fixes-results.md の推す答え')
            (ws/'proj/plans/2026-01-07-other-spec.md').write_text('関係の無い依頼書')
            outside=Path(tmp+'-outside.md'); outside.write_text('2026-01-06-fixes-results.md')
            try:
                r,c,sub=chain(); sub['deliverables']=['proj/plans/2026-01-06-fixes-results.md']
                impl=event('request',9,thread='2026-01-07-impl'); impl['references']=['proj/plans/2026-01-07-impl-spec.md']
                impl['details']='policy-stage: implement\npolicy-quote: それで進めて'
                other=event('request',10,thread='2026-01-07-other')
                other['references']=['proj/plans/2026-01-07-other-spec.md',str(outside),'https://example.org/x','proj@1a2b3c4d']
                ev=[r,c,sub,impl,other]
                self.assertEqual(board.review_prior(ev,r,[sub]),[])                            # without the workspace: events only
                prior=board.review_prior(ev,r,[sub],ws)
                self.assertEqual([(e['event_id'],h) for e,h in prior],
                                 [(impl['event_id'],['spec:2026-01-07-impl-spec.md:2026-01-06-fixes-results.md'])])
            finally:
                outside.unlink()

    def test_requesting_window_accepting_its_own_request_is_marked(self):
        r,c,sub=chain(); r['actor']['task']='abcd1234 (opus)'
        self.assertIn('review-self: yes',self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True).splitlines())
        # The measured form: a request posted without --session-name carries task `workflow` and the requesting window's
        # native id in session_id. The earlier check read the task only and never fired on it.
        r,c,sub=chain(); r['actor'].update(task='workflow',session_id='abcd1234-0000-4000-8000-000000000001')
        self.assertIn('review-self: yes',self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True).splitlines())
        r['actor']['session_id']='99991234-0000-4000-8000-000000000001'                        # another window requested
        self.assertNotIn('review-self',self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True))

    def test_separate_reviewer_refuses_the_requesting_window(self):
        r,c,sub=chain(); r['actor'].update(task='workflow',session_id='abcd1234-0000-4000-8000-000000000001')
        r['details']='policy-stage: implement\n'+board.SEPARATE_REVIEWER_LINE
        with self.assertRaises(ValueError) as cm: self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True)
        self.assertIn('--self-review',str(cm.exception)); self.assertIn('separate-reviewer',str(cm.exception))
        with self.assertRaisesRegex(ValueError,'8 字以上'):
            self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True,self_review='落ちた')
        d=self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True,
                    self_review='検収係の窓が止まった、 起こし直した窓 = 12345678').splitlines()
        self.assertIn('review-self: yes (検収係の窓が止まった、 起こし直した窓 = 12345678)',d)
        d=self.form([r,c,sub],checked=['照らした → 合う'],no_questions=True,session_name='77771234 (opus)')
        self.assertNotIn('review-self',d)                                                     # the reviewer's window accepts

    def test_grounds_are_the_owner_asks_list(self):
        spec=importlib.util.spec_from_file_location('board_asks',board.ENGINE/'board_asks.py'); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertEqual(set(board._owner_grounds()),set(m.GROUNDS))

    def test_config_field(self):
        import board_config as bc
        base={'board_format':1,'audience':'owner','encryption':'none'}
        self.assertEqual(bc.validate({**base,'accept_review_form':{'rule':'x.md'}})['accept_review_form'],{'rule':'x.md'})
        for bad in ({'rule':1},{'rule':'x','other':2},'on'):
            with self.assertRaisesRegex(ValueError,'accept_review_form'): bc.validate({**base,'accept_review_form':bad})


class AcceptReviewForm(EffortFlag):
    """A board whose board.json sets accept_review_form refuses, from the command line and before anything is posted, an
    ordinary accept without the review form, and records the form in the accepted event's details. A board without the
    field accepts with one --reference as before."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    RULE='owner-notes/review.md#review-desk'

    def flow(self, thread):
        b=self.post_args()
        rid=self.rid(self.cli('request',*b,'--thread',thread,'--to','codex','--to-session','codex-w-9').stdout)
        src=b[b.index('--source')+1]
        w=['--root',str(self.root),'--agent','codex','--session','codex-w-9','--source',src,'--policy','ordinary']
        cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受ける').stdout)
        sid=self.rid(self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--summary','出した','--deliverable','results/x.md').stdout)
        acc=['accept','--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',src,'--policy','ordinary',
             '--request',rid,'--reply-to',sid,'--summary','受け取る','--reference','results/x.md','--session-name','abcd1234 (opus)']
        return rid,acc

    def accepted(self):
        with board.snapshot(self.root,fresh=True) as snap: return [e for e in board.read(snap) if e['kind']=='accept']

    def test_off_by_default(self):
        _,acc=self.flow('2026-01-01-rf-a')
        self.cli(*acc); self.assertEqual(len(self.accepted()),1)
        self.assertNotIn('review-check',self.accepted()[0].get('details') or '')

    def test_on_refuses_and_records(self):
        cfg=json.loads((self.root/'board.json').read_text()); cfg['accept_review_form']={'rule':self.RULE}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Turn the review form on'); board.run(self.root,'push','-q','origin','main')
        _,acc=self.flow('2026-01-01-rf-b')
        p=self.cli(*acc,ok=False)
        self.assertEqual(p.returncode,1,p.stdout+p.stderr)
        for s in (self.RULE,'--checked','--no-questions','--verdict'): self.assertIn(s,p.stderr)
        self.assertEqual(self.accepted(),[])                                              # nothing posted
        self.cli(*acc,'--checked','回した python3 count.py → 12 件で合う','--verdict','足したもの 0 件 → 選択肢 (i)',
                 '--no-questions')
        d=(self.accepted()[0].get('details') or '').splitlines()
        self.assertIn('review-check: 回した python3 count.py → 12 件で合う',d)
        self.assertIn('review-verdict: 足したもの 0 件 → 選択肢 (i)',d)
        self.assertIn('review-questions: none',d)
        self.assertIn('review-nth: 1',d)

    def test_separate_reviewer(self):
        """A request posted with AGENT_BOARD_REVIEWER_SEPARATE=1 carries the mark, its reviewer handover says the requesting
        window does not receive, and an accept from the requesting window (under the reviewer's role id) is refused
        before anything is posted unless --self-review says why; another window accepts as before. A request posted
        without the variable is accepted by its requesting window with the review-self line only."""
        import os
        native='abcd1234-0000-4000-8000-000000000001'
        b=self.post_args(); b[b.index('--session')+1]=native
        src=b[b.index('--source')+1]
        def run(thread, separate):
            if separate: os.environ[board.SEPARATE_REVIEWER_ENV]='1'
            try: rid=self.rid(self.cli('request',*b,'--thread',thread,'--to','codex','--to-session','codex-w-9',
                                       '--reviewer','role-eproj-reviewer').stdout)
            finally: os.environ.pop(board.SEPARATE_REVIEWER_ENV,None)
            w=['--root',str(self.root),'--agent','codex','--session','codex-w-9','--source',src,'--policy','ordinary']
            cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受ける').stdout)
            sid=self.rid(self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--summary','出した','--deliverable','results/x.md').stdout)
            return rid,['accept','--root',str(self.root),'--agent','claude','--session','role-eproj-reviewer','--source',src,
                        '--policy','ordinary','--request',rid,'--reply-to',sid,'--summary','受け取る','--reference','results/x.md']
        rid,acc=run('2026-01-01-rf-c',True)
        with board.snapshot(self.root,fresh=True) as snap: evs=board.read(snap)
        req=next(e for e in evs if e['event_id']==rid)
        self.assertIn(board.SEPARATE_REVIEWER_LINE,(req.get('details') or '').splitlines())
        hand=next(e for e in evs if e['kind']=='handover' and e.get('request_id')==rid)
        self.assertIn('依頼元の窓は受け取らない',hand['summary'])
        p=self.cli(*acc,'--session-name','abcd1234 (opus)',ok=False)                       # the requesting window
        self.assertEqual(p.returncode,1,p.stdout+p.stderr); self.assertIn('--self-review',p.stderr)
        self.assertEqual(self.accepted(),[])
        self.cli(*acc,'--session-name','abcd1234 (opus)','--self-review','検収係の窓が止まった、 起こし直した窓 = 12345678')
        d=(self.accepted()[0].get('details') or '').splitlines()
        self.assertIn('review-self: yes (検収係の窓が止まった、 起こし直した窓 = 12345678)',d)
        rid2,acc2=run('2026-01-01-rf-d',True)
        self.cli(*acc2,'--session-name','77771234 (opus)')                                  # the reviewer's window
        self.assertEqual(len(self.accepted()),2)
        rid3,acc3=run('2026-01-01-rf-e',False)                                               # no mark: as before
        with board.snapshot(self.root,fresh=True) as snap:
            req3=next(e for e in board.read(snap) if e['event_id']==rid3)
        self.assertNotIn(board.SEPARATE_REVIEWER_LINE,req3.get('details') or '')
        self.cli(*acc3,'--session-name','abcd1234 (opus)')
        last=max(self.accepted(),key=lambda e:e['created_at'])
        self.assertIn('review-self: yes',(last.get('details') or '').splitlines())


class StandingRequest(EffortFlag):
    """A standing request of an owner board's request desk (request --standing, CONTRACT.md#standing-request): only the
    desk's tools post the mark; its reviewer handover says the requesting window receives the closing submission; that
    window's accept or revise under its own address is posted under the reviewer's role id with the
    review-standing-requester line. The exception holds nowhere else: a request without the mark, another window's own
    address, the requester's address from another window."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    NATIVE='abcd1234-0000-4000-8000-000000000001'
    OTHER='ffff0000-0000-4000-8000-000000000002'
    REVIEWER='role-eproj-owner-review'

    def setUp(self):
        import os
        super().setUp()
        self.saved={k:os.environ.pop(k,None) for k in (board.REQUEST_DESK_ENV,board.SEPARATE_REVIEWER_ENV)}

    def tearDown(self):
        import os
        for k,v in self.saved.items():
            os.environ.pop(k,None)
            if v is not None: os.environ[k]=v
        super().tearDown()

    def flow(self, thread, standing=True, separate=False):
        """A request from the window NATIVE to a worker, its claim and submission; returns (request id, submission id,
        the receipt's command line without --session)."""
        import os
        b=self.post_args(); b[b.index('--session')+1]=self.NATIVE
        src=b[b.index('--source')+1]
        os.environ[board.REQUEST_DESK_ENV]='0'
        if separate: os.environ[board.SEPARATE_REVIEWER_ENV]='1'
        try:
            out=self.cli('request',*b,'--thread',thread,'--to','codex','--to-session','codex-w-9','--reviewer',self.REVIEWER,
                         *(['--standing'] if standing else [])).stdout
        finally:
            os.environ.pop(board.REQUEST_DESK_ENV,None); os.environ.pop(board.SEPARATE_REVIEWER_ENV,None)
        rid=self.rid(out)
        w=['--root',str(self.root),'--agent','codex','--session','codex-w-9','--source',src,'--policy','ordinary']
        cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受ける').stdout)
        sid=self.rid(self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--summary','務めを締める','--deliverable','results/x.md').stdout)
        base=['--root',str(self.root),'--agent','claude','--source',src,'--policy','ordinary','--request',rid,'--reply-to',sid]
        return rid,sid,base,out

    def events(self):
        with board.snapshot(self.root,fresh=True) as snap: return board.read(snap)

    def test_requester_receives_closing_submission(self):
        rid,sid,base,out=self.flow('2026-01-01-st-a',separate=True)   # the separate-reviewer mark gives way to the standing one
        evs=self.events()
        req=next(e for e in evs if e['event_id']==rid)
        d=(req.get('details') or '').splitlines()
        self.assertIn(board.STANDING_LINE,d); self.assertNotIn(board.SEPARATE_REVIEWER_LINE,d)
        hand=next(e for e in evs if e['kind']=='handover' and e.get('request_id')==rid)
        self.assertIn('CONTRACT.md#standing-request',hand['summary']); self.assertIn('CONTRACT.md#standing-request',out)
        p=self.cli('accept',*base,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary','締めを受け取る',
                   '--reference','results/x.md')
        self.assertIn('review-standing-requester',p.stderr)
        acc=[e for e in self.events() if e['kind']=='accept' and e.get('request_id')==rid]
        self.assertEqual(len(acc),1)
        self.assertEqual(acc[0]['actor']['session_id'],self.REVIEWER)                      # passes the reviewer check on every reader
        self.assertEqual(acc[0]['actor']['task'].split(' ')[0],'abcd1234')
        d=(acc[0].get('details') or '').splitlines()
        self.assertIn(board.STANDING_RECEIPT_PREFIX+'abcd1234',d); self.assertNotIn('review-self: yes',d)
        st=board.reduce_workflow([e for e in self.events() if e.get('request_id')==rid],board.view.now_utc())
        self.assertEqual(st['status'],'accepted')

    def test_requester_revises_and_the_role_path_is_marked(self):
        rid,sid,base,_=self.flow('2026-01-01-st-b')
        self.cli('revise',*base,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary','一覧の file が無い')
        rev=[e for e in self.events() if e['kind']=='revise' and e.get('request_id')==rid]
        self.assertEqual(len(rev),1); self.assertEqual(rev[0]['actor']['session_id'],self.REVIEWER)
        self.assertIn(board.STANDING_RECEIPT_PREFIX+'abcd1234',(rev[0].get('details') or '').splitlines())
        # the requesting window posting under the reviewer's role id itself is marked the same way, without the warning
        rid2,sid2,base2,_=self.flow('2026-01-01-st-c')
        p=self.cli('accept',*base2,'--session',self.REVIEWER,'--session-name','abcd1234 (opus)','--summary','締めを受け取る',
                   '--reference','results/x.md')
        self.assertNotIn('⚠️ 受け取る窓が依頼を出した窓と同じ',p.stderr)
        acc=next(e for e in self.events() if e['kind']=='accept' and e.get('request_id')==rid2)
        self.assertIn(board.STANDING_RECEIPT_PREFIX+'abcd1234',(acc.get('details') or '').splitlines())

    def test_exception_holds_nowhere_else(self):
        # a request without the mark: the requesting window's own address is refused as before
        rid,sid,base,_=self.flow('2026-01-01-st-d',standing=False)
        req=next(e for e in self.events() if e['event_id']==rid)
        self.assertNotIn(board.STANDING_LINE,(req.get('details') or ''))
        p=self.cli('accept',*base,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary','受け取る',
                   '--reference','results/x.md',ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('only designated reviewer',p.stderr)
        # a standing request: another window's own address, the requester's address from another window, and another
        # address that names the requesting window
        rid2,sid2,base2,_=self.flow('2026-01-01-st-e')
        for session,name in ((self.OTHER,'ffff0000 (opus)'),(self.NATIVE,'ffff0000 (opus)'),(self.OTHER,'abcd1234 (opus)')):
            p=self.cli('accept',*base2,'--session',session,'--session-name',name,'--summary','受け取る',
                       '--reference','results/x.md',ok=False)
            self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('only designated reviewer',p.stderr)
        self.assertEqual([e for e in self.events() if e['kind'] in ('accept','revise')],[])

    def test_mark_only_from_the_request_desk(self):
        import os
        b=self.post_args(); b[b.index('--session')+1]=self.NATIVE
        p=self.cli('request',*b,'--thread','2026-01-01-st-f','--to','codex','--to-session','codex-w-9','--standing',ok=False)
        self.assertNotEqual(p.returncode,0); self.assertIn('request_desk',p.stderr)
        os.environ[board.REQUEST_DESK_ENV]='0'
        try:
            p=self.cli('note',*b[:b.index('--project')],'--project','eproj','--thread','2026-01-01-st-f','--summary','x','--standing',ok=False)
        finally: os.environ.pop(board.REQUEST_DESK_ENV,None)
        self.assertNotEqual(p.returncode,0); self.assertIn('request_desk',p.stderr)
        self.assertEqual([e for e in self.events() if e.get('thread_id')=='2026-01-01-st-f'],[])


class RequesterWithdraw(EffortFlag):
    """The requesting window withdraws its own request (CONTRACT.md#requester-withdraw): an `abandoned` under its own
    address, of a request whose reviewer is a role id, is posted under that role id with the withdraw-by-requester line,
    while no submission, question or live claim waits and --summary says where the work went. Refused otherwise, and
    for another window: the reducer's refusal names the route."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    NATIVE='abcd1234-0000-4000-8000-000000000001'
    OTHER='ffff0000-0000-4000-8000-000000000002'
    REVIEWER='role-eproj-owner-review'
    REASON='仕事は TODO の道具の直しの依頼に引き継いだので取り下げる'

    def setUp(self):
        import os
        super().setUp()
        self.saved={k:os.environ.pop(k,None) for k in (board.REQUEST_DESK_ENV,board.SEPARATE_REVIEWER_ENV)}

    def tearDown(self):
        import os
        for k,v in self.saved.items():
            os.environ.pop(k,None)
            if v is not None: os.environ[k]=v
        super().tearDown()

    def ask(self, thread, reviewer=None):
        """A request from the window NATIVE to a worker, with a separate reviewer; returns (request id, worker args,
        the withdrawal's command line without --session)."""
        import os
        b=self.post_args(); b[b.index('--session')+1]=self.NATIVE
        src=b[b.index('--source')+1]
        os.environ[board.SEPARATE_REVIEWER_ENV]='1'
        try:
            rid=self.rid(self.cli('request',*b,'--thread',thread,'--to','codex','--to-session','codex-w-9',
                                  '--reviewer',reviewer or self.REVIEWER).stdout)
        finally:
            os.environ.pop(board.SEPARATE_REVIEWER_ENV,None)
        w=['--root',str(self.root),'--agent','codex','--session','codex-w-9','--source',src,'--policy','ordinary']
        base=['--root',str(self.root),'--agent','claude','--source',src,'--policy','ordinary','--request',rid]
        return rid,w,base

    def events(self, rid):
        with board.snapshot(self.root,fresh=True) as snap: return [e for e in board.read(snap) if e.get('request_id')==rid]

    def state(self, rid):
        return board.reduce_workflow(self.events(rid),board.view.now_utc())

    def test_requester_withdraws_unclaimed_and_released(self):
        rid,w,base=self.ask('2026-01-01-rw-a')
        p=self.cli('abandoned',*base,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary',self.REASON)
        self.assertIn('requester-withdraw',p.stderr)
        ab=[e for e in self.events(rid) if e['kind']=='abandoned']
        self.assertEqual(len(ab),1)
        self.assertEqual(ab[0]['actor']['session_id'],self.REVIEWER)                     # passes the reviewer check on every reader
        self.assertEqual(ab[0]['actor']['task'].split(' ')[0],'abcd1234')
        self.assertIn(board.REQUESTER_WITHDRAW_PREFIX+'abcd1234',(ab[0].get('details') or '').splitlines())
        self.assertEqual(self.state(rid)['status'],'abandoned')
        # a claim released by the worker: nothing waits on the reviewer any more
        rid2,w2,base2=self.ask('2026-01-01-rw-b')
        cid=self.rid(self.cli('claim',*w2,'--request',rid2,'--summary','引き受ける').stdout)
        self.cli('release',*w2,'--request',rid2,'--reply-to',cid,'--summary','手を離す')
        self.cli('abandoned',*base2,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary',self.REASON)
        self.assertEqual(self.state(rid2)['status'],'abandoned')

    def test_refused_while_the_reviewer_has_a_part(self):
        own=('--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary',self.REASON)
        rid,w,base=self.ask('2026-01-01-rw-c')                                              # a live claim
        cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受ける').stdout)
        p=self.cli('abandoned',*base,*own,ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('引き受けが生きている',p.stderr)
        self.cli('blocker',*w,'--request',rid,'--reply-to',cid,'--summary','どちらの式で検算するか')  # a question to the reviewer
        p=self.cli('abandoned',*base,*own,ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('担当の問い',p.stderr)
        rid2,w2,base2=self.ask('2026-01-01-rw-d')                                           # a submission awaits receipt
        cid2=self.rid(self.cli('claim',*w2,'--request',rid2,'--summary','引き受ける').stdout)
        self.cli('submit',*w2,'--request',rid2,'--reply-to',cid2,'--summary','検算した','--deliverable','results/x.md')
        p=self.cli('abandoned',*base2,*own,ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('提出が受け取りを待っている',p.stderr)
        for r in (rid,rid2): self.assertEqual([e for e in self.events(r) if e['kind']=='abandoned'],[])

    def test_refused_without_a_reason_and_for_others(self):
        rid,w,base=self.ask('2026-01-01-rw-e')
        p=self.cli('abandoned',*base,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary','やめる',ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('--summary に理由',p.stderr)
        # another window's own address, and the requester's address from another window: the reducer refuses and names the route
        for session,name in ((self.OTHER,'ffff0000 (opus)'),(self.NATIVE,'ffff0000 (opus)')):
            p=self.cli('abandoned',*base,'--session',session,'--session-name',name,'--summary',self.REASON,ok=False)
            self.assertNotEqual(p.returncode,0,p.stdout+p.stderr)
            self.assertIn('only the reviewer session can withdraw',p.stderr); self.assertIn('#requester-withdraw',p.stderr)
        # a reviewer that is another window's own id: that window withdraws
        rid2,w2,base2=self.ask('2026-01-01-rw-f',reviewer=self.OTHER)
        p=self.cli('abandoned',*base2,'--session',self.NATIVE,'--session-name','abcd1234 (opus)','--summary',self.REASON,ok=False)
        self.assertNotEqual(p.returncode,0,p.stdout+p.stderr); self.assertIn('検収役が別の窓',p.stderr)
        for r in (rid,rid2): self.assertEqual([e for e in self.events(r) if e['kind']=='abandoned'],[])
        # the reviewer itself still withdraws as before, with no requester mark
        self.cli('abandoned',*base,'--session',self.REVIEWER,'--session-name','77771234 (opus)','--summary',self.REASON)
        ab=next(e for e in self.events(rid) if e['kind']=='abandoned')
        self.assertNotIn(board.REQUESTER_WITHDRAW_PREFIX,ab.get('details') or '')


class RequestDesk(EffortFlag):
    """A board whose board.json names a request desk (CONTRACT.md#request-desk) runs it before a request is built, also
    when the engine is called directly: the desk gets the command line after `--`, the board directory and the mark that
    keeps its own posts from running it again, and only the reviewer default and the separate-reviewer mark it returns
    are applied. Without the field, with the off switch, or when the desk fails, the request is posted as before.
    validate refuses a malformed field and the field on a collaborators board."""
    test_order = test_three_surfaces = test_refusals_and_live_note = None   # EffortFlag's tests run once, in EffortFlag
    DESK=('import json, os, sys\n'
          'log = os.path.join(os.path.dirname(os.path.abspath(__file__)), "desk.log")\n'
          'with open(log, "a") as f:\n'
          '    f.write(json.dumps({"argv": sys.argv[1:], "root": os.environ.get("AGENT_BOARD_ROOT"),'
          ' "off": os.environ.get("AGENT_BOARD_REQUEST_DESK")}) + "\\n")\n'
          'if os.environ.get("DESK_FAIL"): sys.exit(1)\n'
          'print("ℹ️ desk note", file=sys.stderr)\n'
          'print(json.dumps({"env": {"AGENT_BOARD_DEFAULT_REVIEWER": "role-eproj-desk-reviewer",'
          ' "AGENT_BOARD_REVIEWER_SEPARATE": "1", "AGENT_BOARD_LAUNCH_MODEL": "other",'
          ' "AGENT_BOARD_DIALOGUE_DESK": os.environ.get("DESK_DIALOGUE", "")}}))\n')

    def setUp(self):
        super().setUp()
        import os
        self.desk=self.base/'desk.py'; self.desk.write_text(self.DESK); self.log=self.base/'desk.log'
        self.saved_off=os.environ.pop(board.REQUEST_DESK_ENV,None)

    def tearDown(self):
        import os
        os.environ.pop(board.REQUEST_DESK_ENV,None); os.environ.pop('DESK_FAIL',None)
        if self.saved_off is not None: os.environ[board.REQUEST_DESK_ENV]=self.saved_off
        super().tearDown()

    def turn_on(self):
        cfg=json.loads((self.root/'board.json').read_text())
        cfg['request_desk']={'command':['../desk.py','board-desk'],'rule':'owner-notes/review.md#desk'}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'commit','-q','-am','Name the request desk'); board.run(self.root,'push','-q','origin','main')

    def post(self, thread, *extra, ok=True):
        p=self.cli('request',*self.post_args(),'--thread',thread,'--to','codex','--to-session','codex-w-9',*extra,ok=ok)
        with board.snapshot(self.root,fresh=True) as snap: evs=board.read(snap)
        rid=self.rid(p.stdout)
        return p,next(e for e in evs if e['event_id']==rid),[e for e in evs if e['kind']=='handover' and e.get('request_id')==rid]

    def calls(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_off_by_default(self):
        _,req,hand=self.post('2026-01-01-desk-a')
        self.assertEqual(self.calls(),[]); self.assertEqual(hand,[])
        self.assertNotIn(board.SEPARATE_REVIEWER_LINE,req.get('details') or '')

    def test_on_applies_only_the_reviewer_keys(self):
        self.turn_on()
        p,req,hand=self.post('2026-01-01-desk-b')
        (c,)=self.calls()
        self.assertEqual(c['argv'][:3],['board-desk','--','request'])        # the request's own command line after `--`
        self.assertIn('--thread',c['argv']); self.assertEqual(c['off'],'0')    # its own posts do not run it again
        self.assertEqual(Path(c['root']),self.root.resolve())
        self.assertIn('desk note',p.stderr)                                    # the desk's lines reach the requester
        self.assertEqual([h['target']['session_id'] for h in hand],['role-eproj-desk-reviewer'])
        self.assertIn(board.SEPARATE_REVIEWER_LINE,(req.get('details') or '').splitlines())
        self.assertEqual(board.DESK_ENV_KEYS,(board.DEFAULT_REVIEWER_ENV,board.SEPARATE_REVIEWER_ENV,board.DIALOGUE_DESK_ENV))
        self.assertFalse(any(l.startswith(board.DIALOGUE_DESK_PREFIX) for l in (req.get('details') or '').splitlines()))  # not a dialogue request

    def test_explicit_block_leaves_no_request_or_launch(self):
        self.turn_on()
        result = {'env': {}, 'block': 'reviewer has not claimed'}
        self.desk.write_text(f'import json\nprint(json.dumps({result!r}))\n')
        p = self.cli('request', *self.post_args(), '--thread', '2026-01-01-desk-blocked',
                     '--to', 'codex', '--to-session', 'codex-w-9', ok=False)
        self.assertIn('reviewer has not claimed', p.stderr)
        self.assertNotIn('event_id=', p.stdout)
        with board.snapshot(self.root, fresh=True) as snap:
            self.assertFalse(any(e['thread_id']=='2026-01-01-desk-blocked' for e in board.read(snap)))

    def dialogue(self, thread, role, *extra):
        p=self.cli('request',*self.post_args(),'--thread',thread,'--to','claude','--to-session',role,'--dialogue',*extra)
        rid=self.rid(p.stdout)
        with board.snapshot(self.root,fresh=True) as snap: req=next(e for e in board.read(snap) if e['event_id']==rid)
        return p,rid,req

    def test_dialogue_desk_names_the_receiver(self):
        """CONTRACT.md#dialogue-desk: the desk's role id goes into the dialogue request's details and into the window's
        hand-off text as the receiver of its hand-overs; `launch --request` elsewhere reads it from the details; a value
        that is not a role id is dropped; without the desk's value the text names the requester as before."""
        import os
        self.turn_on()
        os.environ['DESK_DIALOGUE']='role-eproj-build-desk'
        try:
            p,rid,req=self.dialogue('2026-01-01-desk-dlg-a','role-eproj-dialogue','--surface','desktop')
        finally: os.environ.pop('DESK_DIALOGUE',None)
        lines=(req.get('details') or '').splitlines()
        self.assertIn(board.DIALOGUE_LINE,lines); self.assertIn(board.DIALOGUE_DESK_PREFIX+'role-eproj-build-desk',lines)
        prompt=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt']
        self.assertIn('copy-and-typeset desk (role `role-eproj-build-desk`)',prompt)
        self.assertIn('sends you the desk\'s session id',prompt); self.assertNotIn('send its path to the requester',prompt)
        self.assertEqual(board.launch_record(self.root,rid)['dialogue'],'role-eproj-build-desk')
        # another machine: no launch record, no --dialogue on the launch line = the details name the desk
        for f in board.outbox_dir(self.root).glob(rid+'.*'): f.unlink()
        self.cli('launch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--surface','desktop',
                 '--expect-model','claude-opus-5-5','--effort','xhigh')
        prompt=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt']
        self.assertIn('copy-and-typeset desk (role `role-eproj-build-desk`)',prompt)
        # a value that is not a role id is dropped; no value = the requester receives, as before
        for val,thread in (('not a role; rm -rf /','2026-01-01-desk-dlg-b'),('','2026-01-01-desk-dlg-c')):
            os.environ['DESK_DIALOGUE']=val
            try: p,rid,req=self.dialogue(thread,'role-eproj-dialogue2','--surface','desktop')
            finally: os.environ.pop('DESK_DIALOGUE',None)
            self.assertFalse(any(l.startswith(board.DIALOGUE_DESK_PREFIX) for l in (req.get('details') or '').splitlines()))
            prompt=json.loads((board.outbox_dir(self.root)/(rid+'.start_session.json')).read_text())['prompt']
            self.assertIn('send its path to the requester',prompt); self.assertNotIn('copy-and-typeset desk',prompt)

    def test_explicit_reviewer_wins(self):
        self.turn_on()
        _,_,hand=self.post('2026-01-01-desk-c','--reviewer','role-eproj-named')
        self.assertEqual([h['target']['session_id'] for h in hand],['role-eproj-named'])

    def test_off_switch_and_failure_post_as_before(self):
        import os
        self.turn_on()
        os.environ[board.REQUEST_DESK_ENV]='0'
        _,req,hand=self.post('2026-01-01-desk-d')
        self.assertEqual(self.calls(),[]); self.assertEqual(hand,[])
        os.environ.pop(board.REQUEST_DESK_ENV); os.environ['DESK_FAIL']='1'
        p,req,hand=self.post('2026-01-01-desk-e')
        self.assertEqual(len(self.calls()),1); self.assertEqual(hand,[])
        self.assertIn('request_desk を回せなかった',p.stderr)
        self.assertNotIn(board.SEPARATE_REVIEWER_LINE,req.get('details') or '')
        os.environ.pop('DESK_FAIL'); self.desk.unlink()
        p,_,hand=self.post('2026-01-01-desk-f')
        self.assertIn('request_desk の script が無い',p.stderr); self.assertEqual(hand,[])

    def test_validate(self):
        import board_config as bc
        base={'board_format':1,'audience':'owner','encryption':'git-crypt'}
        good={'command':['../x/desk.py','board-desk'],'rule':'x.md#y'}
        self.assertEqual(bc.validate({**base,'request_desk':good})['request_desk'],good)
        for bad in ({'command':[]},{'command':'desk.py'},{'command':['']},{'command':['d.py'],'other':1},{'command':['d.py'],'rule':2},'on'):
            with self.assertRaisesRegex(ValueError,'request_desk'): bc.validate({**base,'request_desk':bad})
        collab={'board_format':1,'audience':'collaborators','encryption':'none','sources':['eproj']}
        with self.assertRaisesRegex(ValueError,'request_desk is for owner boards'): bc.validate({**collab,'request_desk':good})

    def test_validate_delegation_roles(self):
        # approve-edit reads the approving roles through the rule guard by the command board.json names (CONTRACT.md#approver-role-check)
        import board_config as bc
        base={'board_format':1,'audience':'owner','encryption':'git-crypt'}
        good={'command':['../x/guard.py','delegation','--json'],'rule':'x.md#y'}
        self.assertEqual(bc.validate({**base,'delegation_roles':good})['delegation_roles'],good)
        for bad in ({'command':[]},{'command':'g.py'},{'command':['']},{'command':['g.py'],'other':1},'on'):
            with self.assertRaisesRegex(ValueError,'delegation_roles'): bc.validate({**base,'delegation_roles':bad})
        collab={'board_format':1,'audience':'collaborators','encryption':'none','sources':['eproj']}
        with self.assertRaisesRegex(ValueError,'delegation_roles is for owner boards'): bc.validate({**collab,'delegation_roles':good})

    def test_delegation_roles_from_board_config(self):
        # without the test override the engine runs the command board.json names, relative to the board directory
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'board'; root.mkdir()
            (Path(td)/'stub.py').write_text('import json; print(json.dumps({"enabled": True, "reviewer_roles": ["role-z-chore-reviewer"]}))\n')
            cfg={'audience':'owner','delegation_roles':{'command':['../stub.py']}}
            with mock.patch.dict(_os.environ,{board.DELEGATION_CMD_ENV:''}):
                self.assertEqual(board.delegation_roles(cfg,root)[0],['role-z-chore-reviewer'])
                self.assertIsNone(board.delegation_roles({'audience':'owner'},root)[0])                      # no field
                self.assertIsNone(board.delegation_roles({**cfg,'audience':'collaborators'},root)[0])      # not the owner's board
                self.assertIsNone(board.delegation_roles({'audience':'owner','delegation_roles':{'command':['none.py']}},root)[0])
                self.assertIn('承認を書ける役でない',board.reviewer_handover_notice('role-z-owner-review',cfg,root))

    def test_validate_ask_prior_search(self):
        # board_asks.py runs the named search with the asked words (CONTRACT.md#owner-asks, the prior record)
        import board_config as bc
        base={'board_format':1,'audience':'owner','encryption':'git-crypt'}
        good={'command':['../x/lookup.py'],'hit_line':r'^[^\s:]+:\d+:','rule':'x.md#y'}
        self.assertEqual(bc.validate({**base,'ask_prior_search':good})['ask_prior_search'],good)
        for bad in ({'command':[]},{'command':'lookup.py'},{'command':['l.py'],'hit_line':'('},{'command':['l.py'],'other':1},'on'):
            with self.assertRaisesRegex(ValueError,'ask_prior_search'): bc.validate({**base,'ask_prior_search':bad})
        collab={'board_format':1,'audience':'collaborators','encryption':'none','sources':['eproj']}
        with self.assertRaisesRegex(ValueError,'ask_prior_search is for owner boards'): bc.validate({**collab,'ask_prior_search':good})


class EditApprovalUnit(unittest.TestCase):
    """approve-edit (CONTRACT.md#edit-approval) judged on its own: a full approval writes the fields the rule guard
    checks (the base version and the candidate's SHA-256 computed here) and the look-back's before → after for a change
    stopped on a relaxing word; the board refuses a collaborators' board, a request that is not an implementation of a
    confirmed policy, a poster that is not the request's reviewer, the worker's role, the requester's or the worker's
    window, a missing native id, a request with no submission waiting, and missing fields."""
    NATIVE='bbbbbbbb-1111-2222-3333-444444444444'

    def setUp(self):
        self.td=tempfile.TemporaryDirectory(); root=Path(self.td.name)
        self.repo=root/'work'; self.repo.mkdir()
        env=dict(GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',GIT_AUTHOR_NAME='f',GIT_AUTHOR_EMAIL='f@example.invalid',
                 GIT_COMMITTER_NAME='f',GIT_COMMITTER_EMAIL='f@example.invalid',PATH='/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin')
        g=lambda *a: subprocess.run(['git',*a],cwd=self.repo,env=env,check=True,capture_output=True)
        self.g=g
        g('init','-q'); (self.repo/'rules.md').write_text('# r\n- 検収は検収係。\n'); (self.repo/'plans').mkdir()
        (self.repo/'plans'/'policy.md').write_text('# 方針\n'); g('add','-A'); g('commit','-qm','x')
        self.cand=root/'cand.txt'; self.cand.write_text('# r\n- 検収は検収係。\n- 例外として、 追記は検収係の承認で当てる。\n')
        self.events=self.chain()

    def tearDown(self): self.td.cleanup()

    def chain(self, details='policy-stage: implement\npolicy-ref: work/plans/policy.md', submit=True, req_actor=None):
        r,c,sub=chain()
        r['details']=details; r['actor']['task']='cccccccc (opus)'
        if req_actor: r['actor'].update(req_actor)
        r['assignee']={'agent':'codex','session_id':'role-example-fix'}
        for e in (c,sub): e['actor'].update(task='aaaaaaaa (opus)',session_id='role-example-fix')
        h=event('handover',7,agent='claude',reply=r)
        h.update(target={'agent':'claude','session_id':'role-example-chore-reviewer'},handover_role='reviewer')
        return [r,h,c,sub] if submit else [r,h,c]

    def ns(self, **kw):
        import argparse
        base=dict(policy='ordinary',agent='claude',session='role-example-chore-reviewer',request=self.events[0]['event_id'],
                  reply_to=None,file=str(self.repo/'rules.md'),candidate=str(self.cand),region=['authority:file'],
                  stopped='承認なしで通らない理由: 緩和の語「例外」',checked=['止める文を前後で並べた → 数も範囲も同じ'],
                  nothing_lost='足した 1 文は手続きの説明で、 止める文・求める文は減らない',relax_why='「例外」 は手続きの名で、 何も外さない',
                  target_mode=None)
        base.update(kw); return argparse.Namespace(**base)

    def run_form(self, events=None, cfg=None, native=None, delegation=('role-example-chore-reviewer',), **kw):
        from unittest import mock
        import contextlib
        import io
        import os as _os
        env={'CLAUDE_CODE_SESSION_ID':self.NATIVE if native is None else native,
             board.DELEGATION_CMD_ENV:json.dumps(['false']) if delegation is None else delegation_stub(delegation)}
        with mock.patch.dict(_os.environ,env), mock.patch.object(board,'touch_base',return_value=Path(self.td.name)), \
                contextlib.redirect_stderr(io.StringIO()):
            return board.edit_approval_details(self.ns(**kw),events or self.events,cfg or {'audience':'owner'},{})

    def refused(self, needle, **kw):
        with self.assertRaises(ValueError) as cm: self.run_form(**kw)
        self.assertIn(needle,str(cm.exception)); return str(cm.exception)

    def test_full_approval(self):
        d=self.run_form().splitlines()
        import hashlib
        blob=subprocess.run(['git','rev-parse','HEAD:rules.md'],cwd=self.repo,capture_output=True,text=True).stdout.strip()
        self.assertEqual(d[0],board.EDIT_APPROVAL_HEAD)
        for line in (f'reviewer-native: {self.NATIVE}','repo: work','file: rules.md',f'base-blob: {blob}',
                     f"candidate-sha256: {hashlib.sha256(self.cand.read_bytes()).hexdigest()}",'mode: 100644',
                     'regions: authority:file','worker-role: role-example-fix','policy: work/plans/policy.md',
                     'check: 止める文を前後で並べた → 数も範囲も同じ'):
            self.assertIn(line,d)
        self.assertTrue(any(x.startswith('after: ') and '例外として' in x for x in d))
        self.assertNotIn('relax-why: ','\n'.join(x for x in self.run_form(stopped='既存の文を変えた',relax_why='').splitlines()))

    def test_refusals(self):
        self.refused('owner の掲示板',cfg={'audience':'collaborators'})
        self.refused('Claude の検収所',agent='codex')
        self.refused('CLAUDE_CODE_SESSION_ID',native='')
        self.refused('検収役',session='claude-session-001')                           # the requester, after the reviewer handover
        self.refused('worker の役',session='role-example-fix')
        self.refused('指揮役',native='cccccccc-1111-2222-3333-444444444444')
        self.refused('引き受けた worker',native='aaaaaaaa-1111-2222-3333-444444444444')
        self.refused('実装の段',events=self.chain(details='policy-stage: policy'))
        self.refused('--policy-ref',events=self.chain(details='policy-stage: implement\npolicy-quote: それで'))
        self.refused('HEAD に無い',events=self.chain(details='policy-stage: implement\npolicy-ref: work/plans/none.md'))
        self.refused('依頼を出した窓の native',events=self.chain(req_actor={'task':'workflow'}))
        self.refused('提出 (submit) が検収を待っている',events=self.chain(submit=False))
        self.refused('--checked',checked=[])
        self.refused('指すだけ',checked=['plans/x.md'])
        self.refused('--nothing-lost',nothing_lost='')
        self.refused('--relax-why',relax_why='')
        self.refused('--region',region=['abstract'])
        self.refused('--candidate',candidate=str(self.repo/'missing.txt'))

    def test_eight_character_requester(self):
        # measured: requests filed with `--session <8 hex>` (and the default session name `workflow`) left the gate
        # unable to read the requesting window; the 8 characters are the same head the gate compares
        eight=self.chain(req_actor={'session_id':'cccccccc','task':'workflow'})
        eight[1]['actor'].update(session_id='cccccccc',task='workflow')             # the requester hands the review over
        try: self.run_form(events=eight)                                             # an 8-character request is approved
        except ValueError as ex: self.fail(f'an 8-character request was refused: {ex}')
        self.refused('指揮役',events=eight,native='cccccccc-1111-2222-3333-444444444444')   # still not by the requesting window
        self.refused('依頼を出した窓の native',events=self.chain(req_actor={'session_id':'cccccccz','task':'workflow'}))
        self.refused('依頼を出した窓の native',events=self.chain(req_actor={'session_id':'cccccccc0','task':'workflow'}))

    def test_approver_role(self):
        # measured twice: an approval the guard refuses at apply was asked for (a role outside the delegation, or a
        # window opened for another role); the board says so before anything is posted
        self.refused('承認を書ける役でない',delegation=('role-example-other',))
        self.refused('書ける役 = 無し',delegation=())
        self.run_form(delegation=None)                                    # the guard cannot answer: left to its apply
        def window_claim(role):
            c=event('claim',2,agent='claude',thread='2026-09-06-other'); c['actor'].update(session_id=role,task='bbbbbbbb (opus)')
            return c
        why=self.refused('最初に role-example-chore-approver',events=[window_claim('role-example-chore-approver')]+self.events)
        self.assertIn('その役で起こして',why)
        self.run_form(events=[window_claim('role-example-chore-reviewer-0a1b2c3d')]+self.events)   # the role's standing instance
        self.run_form(events=[window_claim('role-example-chore-reviewer')]+self.events)
        self.refused('最初に role-example-chore-reviewer-extra',events=[window_claim('role-example-chore-reviewer-extra')]+self.events)
        rec=event('note',3,agent='claude',thread='2026-09-06-other'); rec['actor']['session_id']='role-example-second-reviewer'
        rec['details']='review-window: bbbbbbbb'                          # an accept's record names the window as well
        self.refused('最初に role-example-second-reviewer',events=[rec]+self.events)

    def test_crlf_candidate_hash_matches_the_guard(self):
        import hashlib
        self.cand.write_bytes('# r\r\n- 検収は検収係。\r\n- 足す。\r\n'.encode())
        d=self.run_form(stopped='既存の文を変えた',relax_why='').splitlines()
        want=hashlib.sha256('# r\n- 検収は検収係。\n- 足す。\n'.encode()).hexdigest()
        self.assertIn(f'candidate-sha256: {want}',d)        # the guard reads the candidate as text with newlines unified

    def test_excerpt_picks_the_relaxing_line(self):
        self.cand.write_text('# r (改)\n- 検収は検収係。\n- 例外として、 追記は検収係の承認で当てる。\n')
        d=self.run_form(stopped='承認なしで通らない理由: 足した文に緩和の語「例外」がある').splitlines()
        after=next(x for x in d if x.startswith('after: '))
        self.assertIn('例外として',after); self.assertNotIn('(改)',after)   # the unrelated first change is not the one shown

    def test_policy_path_forms(self):
        # blind review: a parent repository and a directory spelled with `/` were read as the policy file
        self.refused('作業ルートの直下',events=self.chain(details='policy-stage: implement\npolicy-ref: ../work/plans/policy.md'))
        self.refused('作業ルートの直下',events=self.chain(details='policy-stage: implement\npolicy-ref: work/plans/'))
        (self.repo/'plans'/'link.md').symlink_to('policy.md'); self.g('add','-A'); self.g('commit','-qm','link')
        self.refused('普通の file',events=self.chain(details='policy-stage: implement\npolicy-ref: work/plans/link.md'))

    def test_excerpt_keeps_plus_lines_and_counts_the_rest(self):
        before,after=board._excerpt('plain\n','+++ bypass guard\n','bypass')
        self.assertIn('+++ bypass guard',after); self.assertIn('L1',after)      # a source line starting with +++ is kept
        many=''.join(f'- 例外 {i}\n' for i in range(4))
        _,after=board._excerpt('',many,'例外')
        self.assertIn('ほか 2 か所',after)                                   # the rest is counted, not dropped
        _,after=board._excerpt('old\n','x'*500+' bypass guard\n','bypass')
        self.assertTrue(after.startswith('L1 ') and 'bypass' in after)      # a cut keeps the line number (blind review)

    def test_listing_rows(self):
        n=event('note',4,agent='claude',reply=self.events[3])
        n['details']=self.run_form(); n['actor']['session_id']='role-example-chore-reviewer'
        rows=board.edit_approvals(self.events+[n])
        self.assertEqual([(r['repo'],r['file'],len(r['checks'])) for r in rows],[('work','rules.md',1)])
        self.assertIn('例外として',rows[0]['after'])
        self.assertEqual(board.edit_approvals(self.events+[n],since='2999-01-01'),[])


class StageAndApproverRole(unittest.TestCase):
    """The hand-off text names the reviewer's approval only for an implementation of a committed policy file, the owner's
    way for the other stages, and no protected-file step for a policy-only request (measured: an exempt request's worker
    was told of an approval the board then refused); a reviewer handover names a role outside the owner's delegation."""
    RID='20260101T000000Z-claude-000001'

    def text(self, **kw):
        return board.handoff_text(Path('/fixture/board'),'role-fixture-worker',self.RID,None,'fixture-model','high',surface='desktop',**kw)

    def test_request_stage(self):
        s=board.request_stage
        self.assertEqual(s('policy-stage: implement\npolicy-ref: work/plans/p.md'),'implement-ref')
        self.assertEqual(s('policy-stage: implement\npolicy-quote: それで'),'other')
        self.assertEqual(s('policy-stage: exempt\npolicy-stage-reason: x'),'other')
        self.assertEqual(s('policy-stage: policy'),'policy')
        self.assertEqual((s(None),s('launch-host: x')),('other','other'))

    def test_paragraph_by_stage(self):
        ref,other,pol=self.text(stage='implement-ref'),self.text(stage='other'),self.text(stage='policy')
        owner="--owner-session claude:<the requester's session id>"
        self.assertIn('--reviewer-approval <event id>',ref); self.assertIn(owner,ref)
        self.assertNotIn('--reviewer-approval <event id>',other); self.assertIn('the board refuses the reviewer',other)
        self.assertIn(owner,other); self.assertIn('implementation-stage request quoting the policy file',other)
        self.assertIn('asks for a policy only: change no protected file',pol)
        self.assertNotIn('--owner-session',pol); self.assertNotIn('--reviewer-approval',pol)
        for t in (ref,other,pol): self.assertIn("is not applied on another window's answer",t)
        self.assertEqual(self.text(),other)                              # no stage given = the owner's way
        self.assertNotIn('approve-edit',board.handoff_text(Path('/fixture/board'),'role-fixture-worker',self.RID,None,
                                                           'fixture-model','high',stage='implement-ref'))   # CLI: no such paragraph

    def test_handover_notice(self):
        from unittest import mock
        with mock.patch.dict(_os.environ,{board.DELEGATION_CMD_ENV:delegation_stub(['role-x-chore-reviewer'])}):
            self.assertIn('承認を書ける役でない',board.reviewer_handover_notice('role-x-owner-review'))
            self.assertEqual(board.reviewer_handover_notice('role-x-chore-reviewer'),'')
        with mock.patch.dict(_os.environ,{board.DELEGATION_CMD_ENV:delegation_stub([],enabled=False)}):
            self.assertIn('書ける役 = 無し',board.reviewer_handover_notice('role-x-chore-reviewer'))   # delegation off
        with mock.patch.dict(_os.environ,{board.DELEGATION_CMD_ENV:json.dumps(['false'])}):
            self.assertEqual(board.reviewer_handover_notice('role-x-owner-review'),'')   # the guard cannot answer: nothing said
        with mock.patch.dict(_os.environ,{board.DELEGATION_CMD_ENV:delegation_stub(['role-x-chore-reviewer'])}):
            ref='policy-stage: implement\npolicy-ref: x/plans/p.md'
            self.assertIn('承認を書ける役でない',board.reviewer_handover_notice('role-x-owner-review',details=ref))
            for other in ('policy-stage: exempt','policy-stage: policy',''):   # approve-edit is refused there anyway
                self.assertEqual(board.reviewer_handover_notice('role-x-owner-review',details=other),'',other)


# ---------------------------------------------------------------- small fixes to the board tool (views, gates, watch, launch)

class VanishingPathProse(unittest.TestCase):
    """The archive-folder warning reads a word of the summary or the acceptance as a path only with a slash next to the
    folder's name; the bare name in a sentence is the folder spoken of (measured: such a summary drew the warning). A
    reference or a deliverable is a path field whatever its form, and real paths in the text still warn."""
    def note(self, **kw):
        n=event('note',3,agent='claude'); n.update(kw); return n

    def test_bare_name_in_running_text_is_not_a_path(self):
        for said in ('候補は side-session-notes の下に置かず repo に写した',
                     'notes folder (side-session-notes) は archive で消える',
                     'side-session-notesの下は使わない'):
            self.assertEqual(board.vanishing_path_hints(self.note(summary=said)),[],said)
            self.assertEqual(board.vanishing_path_hints(self.note(summary='ok',acceptance=said)),[],said)

    def test_real_paths_still_warn(self):
        for said in ('候補は side-session-notes/local_2/cand.md に置いた',
                     '置き場 = ~/Library/Application Support/Claude/side-session-notes',
                     '候補はside-session-notes/local_2/x.mdに置いた'):
            h=board.vanishing_path_hints(self.note(summary=said))
            self.assertEqual(len(h),1,said); self.assertIn('1 件',h[0])
        self.assertEqual(len(board.vanishing_path_hints(self.note(summary='ok',references=['side-session-notes']))),1)   # a path field
        self.assertEqual(len(board.vanishing_path_hints(self.note(summary='ok',deliverables=['side-session-notes/a.md']))),1)


class ReviewPriorEngineMarks(unittest.TestCase):
    """accept's review-prior leaves out the engine's own notes (a touch / untouch declaration, a launch or pickup mark):
    measured, an untouch note that only listed the deliverables' file names came out as a decision built on the work.
    A plain note naming the same file in another thread is still found."""
    def test_marks_left_out_plain_note_kept(self):
        r,c,sub=chain(); key='proj/plans/2026-01-06-tool-fixes-results.md'; sub['deliverables']=[key]
        untouch=event('note',5,agent='claude',thread='2026-01-08-other'); untouch.update(touches=['(none)'],summary='手放す: '+key)
        touch=event('note',6,agent='claude',thread='2026-01-08-other'); touch.update(touches=[key],summary='触る: '+key)
        pick=event('note',7,agent='claude',thread='2026-01-08-other2'); pick['summary']=f"{board.PICKUP} {key} を検収する"
        plain=event('note',8,agent='claude',thread='2026-01-08-plain'); plain['summary']='2026-01-06-tool-fixes-results.md の推す答えで決めた'
        prior=board.review_prior([r,c,sub,untouch,touch,pick,plain],r,[sub])
        self.assertEqual([e['event_id'] for e,_ in prior],[plain['event_id']])
        self.assertTrue(board.engine_mark(untouch) and board.engine_mark(touch) and board.engine_mark(pick))
        self.assertFalse(board.engine_mark(plain) or board.engine_mark(sub))


class SubmitReviewFormFlags(unittest.TestCase):
    """The review form's fields (--checked, --leftover, ...) belong to the receipt: submit refuses them instead of
    dropping them without a word (measured: a worker's checks and leftovers passed to submit were not kept). The refusal
    comes before anything is read or posted."""
    def test_refused_on_submit(self):
        import sys
        base=[sys.executable,str(board.ENGINE/'board.py'),'submit','--root','/nonexistent-board','--agent','claude',
              '--session','claude-x','--request','20990101T000000Z-claude-000001','--summary','出した']
        for flag,val in (('--checked','回した x → 合う'),('--leftover','out: 残り'),('--verdict','a → b'),
                         ('--decided','問い => 答え (理由)'),('--owner-ruling','policy: 問い'),('--no-questions',None)):
            p=subprocess.run(base+[flag]+([val] if val else []),capture_output=True,text=True)
            self.assertEqual(p.returncode,2,p.stderr); self.assertIn(flag,p.stderr)
            self.assertIn('受け取り (accept) の欄なので submit では使えない',p.stderr)
        p=subprocess.run(base,capture_output=True,text=True)                  # a submit without them reaches the board
        self.assertNotIn('受け取り (accept) の欄',p.stderr)


class PostWatchLine(EffortFlag):
    """The watch line printed after a submit keeps watching through notes (--quiet-kind note): the worker waits for the
    receipt or a question, and pickup marks posted while the submission waits had woken it again and again (measured).
    The lines after a request and a claim still wake on notes (a requester's note may change the work)."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None

    def watch_line(self, out): return next(l for l in out.splitlines() if 'background で見張る' in l)

    def test_submit_line_is_quiet_on_notes(self):
        b=self.post_args()
        p=self.cli('request',*b,'--thread','2026-01-01-pw-a','--to','claude','--to-session','claude-worker-pw')
        rid=self.rid(p.stdout); self.assertNotIn('--quiet-kind',self.watch_line(p.stdout))
        w=['--root',str(self.root),'--agent','claude','--session','claude-worker-pw','--source',str(self.base/'eproj'),'--policy','ordinary']
        c=self.cli('claim',*w,'--request',rid,'--summary','引き受けた'); cid=self.rid(c.stdout)
        self.assertNotIn('--quiet-kind',self.watch_line(c.stdout))
        s=self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--summary','出した','--deliverable','results/x.md')
        line=self.watch_line(s.stdout)
        self.assertTrue(line.endswith(f'--request {rid} --quiet-kind note'),line)


class PolicyMarksInViews(EffortFlag):
    """inbox and show (text and --json) carry a request's policy-stage marks (CONTRACT.md#policy-stage-check): measured,
    the views did not show them and a worker told to check the mark wrote that the request had none. An ordinary request
    without marks says so; a restricted request carries none (its marks live in the spec)."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None

    def test_unit(self):
        v=board.view
        self.assertEqual(v.policy_marks({'details':'policy-stage: implement\npolicy-ref: proj/plans/p.md\nother: x'}),
                         {'stage':'implement','ref':'proj/plans/p.md'})
        self.assertEqual(v.policy_marks({'details':''}),{})
        self.assertIsNone(v.policy_marks({'source_policy':'encrypted-metadata-only','details':'policy-stage: implement'}))
        self.assertIsNone(v.policy_mark_line(None))
        line=v.policy_mark_line(v.policy_marks({'details':'policy-stage: exempt\npolicy-stage-reason: 1: 記録の書き換えだけ'}))
        self.assertEqual(line,'    方針の段の印: exempt / 段を立てない理由 = 1: 記録の書き換えだけ')
        self.assertTrue(v.policy_mark_line(v.policy_marks({'details':'policy-quote: '+'あ'*400})).endswith('…」'))
        # the derived workflow carries them (its request is a brief without details)
        r,c,sub=chain(); r['details']='policy-stage: implement\npolicy-quote: それで'
        w=v.derive([r],NOW+dt.timedelta(seconds=30))[('example',r['thread_id'])]['workflow']
        self.assertEqual(w.get('policy_stage'),{'stage':'implement','quote':'それで'})
        self.assertIn('    方針の段の印: implement / 本人の確認 =「それで」',v.handoff_lines(w))

    def test_inbox_and_show(self):
        b=self.post_args()
        rid=self.rid(self.cli('request',*b,'--thread','2026-01-01-pm-a','--to','claude','--to-session','claude-worker-pm',
                              '--policy-quote','その方針で進めて').stdout)
        rid2=self.rid(self.cli('request',*b,'--thread','2026-01-01-pm-b','--to','claude','--to-session','claude-worker-pm').stdout)
        rd=['--root',str(self.root),'--agent','claude','--session','claude-worker-pm','--sync']
        self.assertIn('方針の段の印: implement / 本人の確認 =「その方針で進めて」',self.cli('show',*rd,'--request',rid).stdout)
        self.assertIn('方針の段の印: なし',self.cli('show',*rd,'--request',rid2).stdout)
        row=json.loads(self.cli('show',*rd,'--request',rid,'--json').stdout)
        self.assertEqual(row.get('policy_stage'),{'stage':'implement','quote':'その方針で進めて'})
        inbox=self.cli('inbox',*rd).stdout
        self.assertIn('方針の段の印: implement',inbox); self.assertIn('方針の段の印: なし',inbox)
        rows=json.loads(self.cli('inbox',*rd,'--json').stdout)
        self.assertEqual({r['request_id']:r.get('policy_stage') for r in rows},{rid:{'stage':'implement','quote':'その方針で進めて'},rid2:{}})


class PolicyRefAtPost(EffortFlag):
    """A request's --policy-ref is read when it is posted the way the reviewer's approval reads it later: `<repo>/<path>`
    committed at HEAD in a repository directly under the work root (measured: a path without the repository's name
    passed the post and was refused at the approval, and the path with it drew "not found" at the post). The form
    the approval reads posts without a notice; a missing file is still reported; a collaborators board has no
    approval, so a path relative to the source is enough there."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None
    KEYS=EffortFlag.KEYS+('AGENT_BOARD_WORKSPACE','AGENT_BOARD_PATH_BASE')

    def test_reading(self):
        import types
        self.post_args(); src=self.base/'eproj'
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(src,'config',k,v)
        (src/'plans').mkdir(); (src/'plans'/'p.md').write_text('確認済みの方針\n'); (src/'plans'/'q.md').write_text('まだ\n')
        board.run(src,'add','plans/p.md'); board.run(src,'commit','-qm','policy')
        owner={'audience':'owner'}; ref=lambda r: types.SimpleNamespace(policy_ref=r,root=self.root,source=src)
        self.assertEqual(board.policy_ref_problem(owner,ref('eproj/plans/p.md')),'')              # the approval's reading
        self.assertEqual(board.policy_ref_problem(owner,ref('eproj/plans/p.md#section')),'')
        for r in ('plans/p.md',str(src/'plans'/'p.md')):
            why=board.policy_ref_problem(owner,ref(r))
            self.assertIn('承認の時に読めない',why,r); self.assertIn('--policy-ref eproj/plans/p.md',why,r)
        self.assertIn('--policy-ref eproj/plans/p.md#sec',board.policy_ref_problem(owner,ref('plans/p.md#sec')))   # the section is kept
        why=board.policy_ref_problem(owner,ref('plans/q.md'))                                   # found, not committed
        self.assertIn('承認の時に読めない',why); self.assertIn('HEAD に無い',why)
        self.assertIn('見つからない',board.policy_ref_problem(owner,ref('no/such/policy.md')))
        self.assertEqual(board.policy_ref_problem({'audience':'collaborators'},ref('plans/p.md')),'')
        # through the posting command, on a board that turns the notice on
        cfg=json.loads((self.root/'board.json').read_text()); cfg['policy_stage_check']={'rule':'owner-notes/policy.md'}
        (self.root/'board.json').write_text(json.dumps(cfg)); board.run(self.root,'commit','-q','-am','check on'); board.run(self.root,'push','-q','origin','main')
        b=self.post_args()
        req=lambda t,r: self.cli('request',*b,'--thread',t,'--to','codex','--to-session','codex-x','--stage','implement','--policy-ref',r).stderr
        self.assertNotIn('⚠️',req('2026-01-01-pr-a','eproj/plans/p.md'))
        self.assertIn('承認の時に読めない',req('2026-01-01-pr-b','plans/p.md'))
        self.assertIn('見つからない',req('2026-01-01-pr-c','no/such/policy.md'))


class LaunchAfterHandover(EffortFlag):
    """launch --request reads the addressee after an assignee handover (the reducer's value): measured, a request first
    sent to a live session and then handed over to a role was refused as not addressed to a role. A request still
    addressed to a live session is refused as before."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None

    def test_role_after_handover_opens(self):
        import os
        os.environ['AGENT_BOARD_LAUNCH_MODEL']='claude-model-y'
        b=self.post_args()
        rid=self.rid(self.cli('request',*b,'--thread','2026-01-01-lh-a','--to','claude','--to-session','claude-live-lh').stdout)
        rd=['--root',str(self.root),'--agent','claude','--session','claude-win-9']
        refused=self.cli('launch',*rd,'--request',rid,'--surface','background',ok=False)
        self.assertNotEqual(refused.returncode,0); self.assertIn('役割 id 宛ての依頼だけ',refused.stderr)
        self.cli('handover',*rd,'--source',str(self.base/'eproj'),'--policy','ordinary','--request',rid,'--role','assignee',
                 '--to','claude','--to-session','role-eproj-lh-worker','--summary','役に渡す')
        out=self.cli('launch',*rd,'--request',rid,'--surface','background').stdout
        self.assertIn(f'既にある依頼 {rid} の worker を起こす 1 行',out)
        hand=(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text()
        self.assertIn('role-eproj-lh-worker',hand); self.assertNotIn('claude-live-lh',hand)


def _thread_events(thread, seq, to, *, by=None):
    """A request in `thread` addressed to `to` (a claude session or role), its request_id its own id."""
    r=event('request',seq,thread=thread); r['request_id']=r['event_id']; r['assignee']={'agent':'claude','session_id':to}
    if by: r['actor']['session_id']=by
    return r


def _in_thread(r, kind, seq, *, agent, session, reply=None):
    e=event(kind,seq,agent=agent,reply=reply,thread=r['thread_id']); e['request_id']=r['event_id']; e['actor']['session_id']=session
    return e


class SessionWatchUnit(unittest.TestCase):
    """watch --session (no --request): the turns of a session, the threads where an event can give it a turn, and the
    filter that keeps the watch from reading the whole board on every post (CONTRACT.md#watch-session)."""
    ME={'agent':'claude','session_id':'role-w-worker'}
    def threads(self, events): return board.view.derive(events,NOW+dt.timedelta(seconds=120))

    def test_turns_and_parts(self):
        a=_thread_events('2026-01-02-sw-a',0,'role-w-worker'); other=_thread_events('2026-01-02-sw-b',1,'role-other')
        t=board.session_turns(self.threads([a,other]),self.ME)
        self.assertEqual(t,{('example','2026-01-02-sw-a'):a['event_id']})
        c=_in_thread(a,'claim',2,agent='claude',session='role-w-worker')
        sub=_in_thread(a,'submit',3,agent='claude',session='role-w-worker',reply=c)
        self.assertEqual(board.session_turns(self.threads([a,other,c]),self.ME),{})          # its own claim: no turn
        self.assertEqual(board.session_parts(self.threads([a,other,c]),self.ME),{('example','2026-01-02-sw-a')})
        self.assertEqual(board.session_turns(self.threads([a,other,c,sub]),self.ME),{})      # the reviewer's turn
        self.assertEqual(board.session_parts(self.threads([a,other,c,sub]),self.ME),{('example','2026-01-02-sw-a')})
        rv=_in_thread(a,'revise',4,agent='claude',session='claude-session-001',reply=sub)
        self.assertEqual(board.session_turns(self.threads([a,other,c,sub,rv]),self.ME),{('example','2026-01-02-sw-a'):rv['event_id']})

    def test_filter(self):
        a=_thread_events('2026-01-02-sw-a',0,'role-w-worker'); parts={('example','2026-01-02-sw-a')}
        new=_thread_events('2026-01-02-sw-c',5,'role-w-worker'); stray=_thread_events('2026-01-02-sw-d',6,'role-other')
        hand=event('handover',7,agent='claude',thread='2026-01-02-sw-d'); hand.update(handover_role='assignee',target=dict(self.ME))
        evs={f'events/example/{e["thread_id"]}/{e["event_id"]}.json':e for e in (new,stray,hand)}
        load=lambda rel,blob: evs[rel]
        path=lambda e: f'events/example/{e["thread_id"]}/{e["event_id"]}.json'
        self.assertFalse(board.concerns_session([(path(stray),'b')],parts,self.ME,load))           # another session's request
        self.assertTrue(board.concerns_session([(path(new),'b')],parts,self.ME,load))              # a request to me
        self.assertTrue(board.concerns_session([(path(hand),'b')],parts,self.ME,load))             # a handover to me
        self.assertTrue(board.concerns_session([('events/example/2026-01-02-sw-a/x.json','b')],parts,self.ME,load))   # my thread
        def broken(rel,blob): raise ValueError('locked')
        self.assertTrue(board.concerns_session([(path(stray),'b')],parts,self.ME,broken))          # unreadable = read again


class SessionWatch(unittest.TestCase):
    """watch --session without --request, through the transport: the turns waiting at the start are known, a post that
    gives the session no turn does not wake it (and, on the default transport, does not make it read the whole board),
    and a new request addressed to it does."""
    def setUp(self):
        Transport.setUp(self); self.procs=[]; self.handles=[]
    def tearDown(self):
        for p in self.procs:
            if p.poll() is None: p.kill(); p.wait()
        for h in self.handles: h.close()
        Transport.tearDown(self)

    def start(self, *extra):
        import os, sys
        self.out=self.base/'watch.out'; self.err=self.base/'watch.err'
        env=dict(os.environ,AGENT_BOARD_WATCH_TRACE='1')
        o,e=self.out.open('w'),self.err.open('w'); self.handles+=[o,e]
        p=subprocess.Popen([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','claude',
                            '--session','role-w-worker','--interval','1','--max-minutes','2',*extra],
                           stdout=o,stderr=e,text=True,env=env)
        self.procs.append(p)
        return p

    def wait_for(self, cond, limit=60):
        import time
        end=time.time()+limit
        while time.time()<end:
            if cond(): return True
            time.sleep(0.3)
        return False

    def test_wakes_on_a_new_request_only(self):
        import time
        known=_thread_events('2026-01-02-sw-a',0,'role-w-worker'); board.post(self.root,known)
        p=self.start()
        self.assertTrue(self.wait_for(lambda: 'を既知として見張る' in self.err.read_text()),self.err.read_text())
        self.assertIn('1 件',self.err.read_text())
        board.post(self.root,_thread_events('2026-01-02-sw-b',1,'role-other'))      # another session's request
        n=event('note',2,agent='claude',thread='2026-01-02-sw-z'); n['request_id']=n['event_id']; board.post(self.root,n)
        time.sleep(6)
        self.assertIsNone(p.poll(),self.out.read_text()+self.err.read_text())
        if bt.transport()!='clone':
            self.assertEqual(self.err.read_text().count('watch: read '),1,self.err.read_text())   # no full read for those posts
        new=_thread_events('2026-01-02-sw-c',3,'role-w-worker'); board.post(self.root,new)
        self.assertTrue(self.wait_for(lambda: p.poll() is not None),self.err.read_text())
        out=self.out.read_text()
        self.assertEqual(p.returncode,0,self.err.read_text())
        self.assertIn(f"📨 example/2026-01-02-sw-c [引受待ち]",out); self.assertIn(f"--request {new['event_id']} --sync",out)
        self.assertNotIn(known['event_id'],out)
        self.assertIn('watch --root',out.splitlines()[-1]); self.assertNotIn('--request',out.splitlines()[-1])

    def test_thread_flags_need_request(self):
        import sys
        for extra in (['--since','x'],['--quiet-kind','note']):
            p=subprocess.run([sys.executable,str(board.ENGINE/'board.py'),'watch','--root',str(self.root),'--agent','claude',
                              '--session','role-w-worker',*extra],capture_output=True,text=True)
            self.assertEqual(p.returncode,2,p.stderr); self.assertIn('--request と使う',p.stderr)


class SubmitAckNewer(unittest.TestCase):
    """submit names, with --ack-newer, every post someone else wrote after the claim (CONTRACT.md#submit-ack-newer):
    measured, workers submitted without reading a note the requester had added after their claim (an added criterion,
    a corrected path), four times on one day. Counted from the claim, or after a revise from the worker's own last
    submission on it; engine marks and the worker's own posts are not counted; a restricted post is checked the same
    and carries no details."""
    def args(self, r, c, ack=(), policy='ordinary'):
        import argparse
        return argparse.Namespace(command='submit',policy=policy,source=Path('/nonexistent/example'),project=None,thread=None,
            repo=None,request=r['event_id'],summary=None if policy!='ordinary' else 'done',acceptance=None,agent='codex',
            session='codex-session-001',session_name=None,instance=None,event_id=None,reply_to=c['event_id'],lease_hours=12,
            reference=[],deliverable=[] if policy!='ordinary' else ['results/example.md'],to=None,to_session=None,role=None,
            ack_newer=list(ack))
    def other(self, kind, seq, summary, session='claude-session-001', agent='claude'):
        e=event(kind,seq,agent=agent); e['actor']['session_id']=session; e['summary']=summary; return e

    def test_requester_note_after_the_claim_is_named(self):
        r,c,_=chain()
        before=self.other('note',0,'Before the claim.',session='other-session-009',agent='other')
        added=self.other('note',3,'Add: also check the second table.')
        mine=event('note',4); mine['summary']='Stage 1 done.'                       # the worker's own note
        pick=self.other('note',5,'引き受けた: 受け持つ',session='other-session-009')   # an engine mark
        evs=[r,before,c,added,mine,pick]
        with self.assertRaises(ValueError) as cm: board.event_from(self.args(r,c),evs)
        msg=str(cm.exception)
        self.assertIn(f"submit refused: the thread has posts written after your claim {c['event_id']} by someone else",msg)
        self.assertIn(added['event_id'],msg); self.assertIn('also check the second table',msg)
        for e in (before,mine,pick): self.assertNotIn(e['event_id'],msg)
        ev=board.event_from(self.args(r,c,[added['event_id']]),evs)
        self.assertIn(f"ack-newer: {added['event_id']} (note, claude-session-001): Add: also check the second table.",ev['details'])
        self.assertEqual(errors(ev,SCHEMA),[])
        with self.assertRaises(ValueError) as cm2: board.event_from(self.args(r,c,[added['event_id'],before['event_id']]),evs)
        self.assertIn('named but not a post after your claim by someone else: '+before['event_id'],str(cm2.exception))

    def test_nothing_after_the_claim_needs_nothing(self):
        r,c,_=chain(); mine=event('note',3); mine['summary']='Stage 1 done.'
        ev=board.event_from(self.args(r,c),[r,c,mine])
        self.assertNotIn('ack-newer',ev.get('details') or '')
        with self.assertRaises(ValueError) as cm: board.event_from(self.args(r,c,['20990101T000000Z-x-000001']),[r,c])
        self.assertIn('leave --ack-newer off',str(cm.exception))

    def test_after_a_revise_counts_from_the_last_submission(self):
        r,c,sub=chain()
        early=self.other('note',1,'Before the first submission (named then).')
        rv=event('revise',3,reply=sub); late=self.other('note',4,'After the revise: keep the old header.')
        self.assertEqual(board.submit_base([r,c,early,sub,rv,late],r,c['event_id'],{'agent':'codex','session_id':'codex-session-001'}),sub['event_id'])
        evs=[r,c,early,sub,rv,late]
        with self.assertRaises(ValueError) as cm: board.event_from(self.args(r,c),evs)
        msg=str(cm.exception)
        self.assertIn(f"after your last submission {sub['event_id']}",msg); self.assertIn(late['event_id'],msg)
        self.assertNotIn(early['event_id'],msg)
        self.assertIn(late['event_id'],board.event_from(self.args(r,c,[late['event_id']]),evs)['details'])

    def test_branch_order_decides_both_the_boundary_and_newer_posts(self):
        r,c,sub=chain()
        before=self.other('note',10,'Already delivered before submission.')
        late=self.other('note',5,'Delivered after submission.')
        tied=self.other('note',6,'Delivered in the same second.')
        sub['created_at']=c['created_at']
        late['created_at']=r['created_at']
        tied['created_at']=sub['created_at']
        history=[r,c,before,sub,event('revise',8,reply=sub),late,tied]
        with self.assertRaises(ValueError) as ex:
            board.event_from(self.args(r,c),history)
        self.assertNotIn(before['event_id'],str(ex.exception))
        for n in (late,tied): self.assertIn(n['event_id'],str(ex.exception))
        result=board.event_from(self.args(r,c,[tied['event_id'],late['event_id']]),history)
        self.assertLess(result['details'].index(late['event_id']),result['details'].index(tied['event_id']))

    def test_restricted_is_checked_and_writes_no_details(self):
        r,c,_=chain(); r['source_policy']=c['source_policy']='encrypted-metadata-only'
        added=self.other('note',3,'Status noted.'); added['source_policy']='encrypted-metadata-only'
        with self.assertRaises(ValueError): board.event_from(self.args(r,c,policy='encrypted-metadata-only'),[r,c,added])
        ev=board.event_from(self.args(r,c,[added['event_id']],policy='encrypted-metadata-only'),[r,c,added])
        self.assertNotIn('details',ev)


class SpecChanges(unittest.TestCase):
    """A submit prints, and keeps in its details, the commits made after the request to its spec and the files the spec
    links (CONTRACT.md#submit-spec-changes): measured, an owner's ruling that came after the request reached the worker
    only as a commit to the decision record the spec pointed to, and the first version was submitted without it. The
    worker's own commits (named in the deliverables or the summary) and files named as deliverables are left out; a
    spec named only in the request's summary is read too."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='spec-changes-'); self.ws=Path(self.tmp.name)
        self.repo=self.ws/'proj'; (self.repo/'plans').mkdir(parents=True)
        subprocess.run(['git','init','-q','-b','main',str(self.repo)],check=True)
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(self.repo,'config',k,v)
        (self.repo/'plans/spec.md').write_text('依頼書。 判断の記録 = [decision](decision.md)、 外 = [x](https://example.org/x)、'
                                               ' 一般の規則 = [rules](../rules/general.md)\n')
        (self.repo/'plans/decision.md').write_text('判断 1\n'); (self.repo/'plans/work.md').write_text('作業\n')
        (self.repo/'rules').mkdir(); (self.repo/'rules/general.md').write_text('規則\n')
        (self.repo/'conventions').mkdir(); (self.repo/'conventions/rule.md').write_text('規則の文書。 関連 = [other](other.md)\n')
        (self.repo/'conventions/other.md').write_text('別の規則\n')
        self.commit('2026-01-01T00:00:00Z','spec and decision')
    def tearDown(self): self.tmp.cleanup()
    def commit(self, when, msg, *paths, sessions=()):
        import os
        board.run(self.repo,'add','-A')
        env=dict(os.environ,GIT_COMMITTER_DATE=when,GIT_AUTHOR_DATE=when)
        trailers=['-m','\n'.join(f'{board.SESSION_TRAILER}: {s}' for s in sessions)] if sessions else []
        subprocess.run(['git','-C',str(self.repo),'commit','-q','-m',msg,*trailers],check=True,env=env)
        return board.run(self.repo,'rev-parse','HEAD').stdout.decode().strip()
    def req(self, **kw):
        r=event('request',0); r.update(project={'key':'proj','repo':'o/proj'},created_at='2026-01-02T00:00:00Z',references=['proj/plans/spec.md']); r.update(kw)
        return r

    def test_commits_after_the_request(self):
        (self.repo/'rules/general.md').write_text('規則 (別の窓が直した)\n'); self.commit('2026-01-02T00:40:00Z','general rule edited')
        (self.repo/'plans/decision.md').write_text('判断 1\n判断 2 (依頼の後)\n'); h=self.commit('2026-01-02T01:00:00Z','ruling after the request')
        ch=board.spec_changes(self.req(),self.ws)                   # the general rule outside the spec's directory is not read
        self.assertEqual([(p,c) for p,c,_,_ in ch],[('proj/plans/decision.md',h[:8])])
        self.assertEqual(board.spec_changes(self.req(),self.ws,until='2026-01-02T00:30:00Z'),[])          # submitted before the ruling
        self.assertEqual([p for p,_,_,_ in board.spec_changes(self.req(references=[],summary='依頼書 = proj plans/spec.md'),self.ws)],
                         ['proj/plans/decision.md'])                                                  # named only in the summary
        self.assertEqual(board.spec_changes(self.req(references=[]),self.ws),[])                        # no spec named at all
        self.assertEqual([p for p,_,_,_ in board.spec_changes(self.req(summary='規則 = proj/rules/general.md'),self.ws)],
                         ['proj/plans/decision.md'])            # with references, a rule the summary names is not a spec
        hint=board.spec_change_hint(ch)
        self.assertEqual(len(hint),1); self.assertIn('proj/plans/decision.md',hint[0]); self.assertIn('ruling after the request',hint[0])

    def test_rule_documents_left_out(self):
        # A rule document the request names besides its spec (a conventions/ directory) is not watched: other sessions
        # edit them all the time. The spec itself is watched wherever it is, also when it is a rule document.
        (self.repo/'conventions/rule.md').write_text('規則の文書 (別の窓が直した)。 関連 = [other](other.md)\n')
        h_rule=self.commit('2026-01-02T00:40:00Z','rule edited by another session')
        with_rule=self.req(references=['proj/plans/spec.md','proj/conventions/rule.md'])
        self.assertEqual(board.spec_changes(with_rule,self.ws),[])
        (self.repo/'plans/spec.md').write_text('依頼書 (差し替え)。 判断の記録 = [decision](decision.md)\n')
        h_spec=self.commit('2026-01-02T01:00:00Z','spec replaced')
        self.assertEqual([(p,c) for p,c,_,_ in board.spec_changes(with_rule,self.ws)],[('proj/plans/spec.md',h_spec[:8])])
        (self.repo/'conventions/other.md').write_text('別の規則 (直した)\n'); self.commit('2026-01-02T01:10:00Z','other rule edited')
        spec_is_rule=self.req(references=['proj/conventions/rule.md'])
        self.assertEqual([(p,c) for p,c,_,_ in board.spec_changes(spec_is_rule,self.ws)],[('proj/conventions/rule.md',h_rule[:8])])
        # a summary that names the rule it follows (no references) does not make the rule the spec
        named=self.req(references=[],summary='規則 = proj/conventions/rule.md、 依頼書 = proj/plans/spec.md')
        self.assertEqual([p for p,_,_,_ in board.spec_changes(named,self.ws)],['proj/plans/spec.md'])
        self.assertEqual(board.spec_changes(self.req(references=[],summary='規則 = proj/conventions/rule.md のとおり'),self.ws),[])

    def test_own_work_is_left_out(self):
        (self.repo/'plans/decision.md').write_text('判断 1 (worker が直した)\n'); h=self.commit('2026-01-02T01:00:00Z','worker fix')
        self.assertEqual(board.spec_changes(self.req(),self.ws,skip=[f'proj@{h[:7]}']),[])
        self.assertEqual(board.spec_changes(self.req(),self.ws,own_text=f'直して push した ({h[:7]})'),[])
        self.assertEqual(board.spec_changes(self.req(),self.ws,skip=['proj/plans/decision.md']),[])
        self.assertEqual(len(board.spec_changes(self.req(),self.ws,skip=['proj/plans/work.md'])),1)        # another file named

    ME='claude:0123abcd-1111-2222-3333-444455556666'; OTHER='claude:fedcba98-7777-8888-9999-000011112222'

    def test_own_session_commits_only_no_warning(self):
        # Measured: a worker that committed to its spec's decision record itself was warned about its own commit. A commit
        # whose Agent-Session trailer names the submitting session is the worker's own work.
        (self.repo/'plans/decision.md').write_text('判断 1 (worker が直した)\n'); self.commit('2026-01-02T01:00:00Z','worker fix',sessions=[self.ME])
        (self.repo/'plans/spec.md').write_text('依頼書 (worker が直した)。 判断の記録 = [decision](decision.md)\n')
        self.commit('2026-01-02T01:10:00Z','worker fix 2',sessions=[self.ME])
        self.assertEqual(board.spec_changes(self.req(),self.ws,own=[('claude','0123abcd')]),[])          # --session-name head
        self.assertEqual(board.spec_changes(self.req(),self.ws,own=[('claude',self.ME.split(':')[1])]),[]) # the full id (env)
        self.assertEqual(len(board.spec_changes(self.req(),self.ws)),2)                                   # another submitter
        self.assertEqual(len(board.spec_changes(self.req(),self.ws,own=[('codex','0123abcd')])),2)       # another agent's id
        self.assertEqual(len(board.spec_changes(self.req(),self.ws,own=[('claude','9999ffff')])),2)      # another session
        self.assertEqual(len(board.spec_changes(self.req(),self.ws,own=[('claude','0123')])),2)          # too short to name one

    def test_other_session_commits_still_warned(self):
        own=[('claude','0123abcd')]
        (self.repo/'plans/decision.md').write_text('判断 1 (別の窓)\n'); h_other=self.commit('2026-01-02T00:50:00Z','ruling by another session',sessions=[self.OTHER])
        for i in range(board.SPEC_CHANGES_PER_FILE):   # the worker's own commits, newer: the cap counts after they are left out
            (self.repo/'plans/decision.md').write_text(f'判断 1 (worker {i})\n'); self.commit(f'2026-01-02T01:0{i}:00Z',f'worker fix {i}',sessions=[self.ME])
        (self.repo/'plans/spec.md').write_text('依頼書 (人が直した)。 判断の記録 = [decision](decision.md)\n')
        h_person=self.commit('2026-01-02T01:20:00Z','spec edited by a person')                       # no trailer = not own
        (self.repo/'plans/work.md').write_text('作業 (両方)\n'); h_both=self.commit('2026-01-02T01:30:00Z','shared commit',sessions=[self.ME,self.OTHER])
        ch=board.spec_changes(self.req(),self.ws,own=own)
        self.assertEqual(sorted((p,c) for p,c,_,_ in ch),[('proj/plans/decision.md',h_other[:8]),('proj/plans/spec.md',h_person[:8])])
        self.assertIn('ruling by another session',[s for *_,s in ch])
        named=self.req(references=['proj/plans/spec.md','proj/plans/work.md'])                       # a commit naming another session too
        self.assertIn(('proj/plans/work.md',h_both[:8]),[(p,c) for p,c,_,_ in board.spec_changes(named,self.ws,own=own)])

    def test_own_sessions(self):
        import os
        from types import SimpleNamespace as NS
        from unittest import mock
        keys=('CLAUDE_CONFIG_AGENT_SESSION','CLAUDE_CODE_SESSION_ID','CODEX_SESSION_ID','CODEX_THREAD_ID')
        with mock.patch.dict(os.environ,{k:'' for k in keys}):
            self.assertEqual(board.own_sessions(NS(agent='claude',session_name='')),[])
            self.assertEqual(board.own_sessions(NS(agent='claude',session_name='role-x (opus)')),[])       # not a native id
            self.assertEqual(board.own_sessions(NS(agent='codex',session_name='01a243ed (sol)')),[('codex','01a243ed')])
            os.environ.update({'CLAUDE_CODE_SESSION_ID':'0123abcd-1111-2222-3333-444455556666','CODEX_THREAD_ID':'not an id',
                               'CLAUDE_CONFIG_AGENT_SESSION':'codex:01a243ed-73c0-7141-941d-cf2a30bf8fb4'})
            self.assertEqual(board.own_sessions(NS(agent='claude',session_name='0123abcd (opus)')),
                             [('codex','01a243ed-73c0-7141-941d-cf2a30bf8fb4'),('claude','0123abcd-1111-2222-3333-444455556666'),
                              ('claude','0123abcd')])
        self.assertFalse(board.own_commit([''],[('claude','0123abcd')]))                                   # no trailer
        self.assertFalse(board.own_commit(['claude:0123abcd-1111'],[]))                                    # no own session known
        self.assertFalse(board.own_commit(['bad value'],[('claude','0123abcd')]))


class SpecChangesCLI(EffortFlag):
    """Through the posting command: the warning on stderr and the spec-changed-after-request line in the submission."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None
    KEYS=EffortFlag.KEYS+('AGENT_BOARD_WORKSPACE','AGENT_BOARD_PATH_BASE')

    def test_submit_warns_and_records(self):
        import os, datetime
        b=self.post_args(); src=self.base/'eproj'
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(src,'config',k,v)
        (src/'plans').mkdir(); (src/'plans'/'spec.md').write_text('依頼書\n')
        board.run(src,'add','-A'); board.run(src,'commit','-qm','spec')
        rid=self.rid(self.cli('request',*b,'--thread','2026-01-01-sc-a','--to','claude','--to-session','claude-worker-sc',
                              '--reference','eproj/plans/spec.md').stdout)
        later=(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=2)).strftime('%Y-%m-%dT%H:%M:%SZ')
        (src/'plans'/'spec.md').write_text('依頼書 (差し替え)\n'); board.run(src,'add','-A')
        subprocess.run(['git','-C',str(src),'commit','-qm','spec replaced'],check=True,env=dict(os.environ,GIT_COMMITTER_DATE=later,GIT_AUTHOR_DATE=later))
        w=['--root',str(self.root),'--agent','claude','--session','claude-worker-sc','--source',str(src),'--policy','ordinary']
        cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受けた').stdout)
        s=self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--summary','出した','--deliverable','results/x.md')
        self.assertIn('依頼の後に、 依頼書か依頼書が指す file が変わっている: eproj/plans/spec.md',s.stderr)
        with board.snapshot(self.root,fresh=True) as snap:
            sub=next(e for e in board.read(snap) if e['event_id']==self.rid(s.stdout))
        self.assertIn('spec-changed-after-request: eproj/plans/spec.md',sub.get('details') or '')

    def test_submit_leaves_out_own_session_commits(self):
        # The submitting window's own commits (Agent-Session = its --session-name head) give no warning; another
        # session's commit to the same spec does.
        import os, datetime
        b=self.post_args(); src=self.base/'eproj'
        for k,v in [('user.name','Fixture'),('user.email','fixture@example.invalid')]: board.run(src,'config',k,v)
        (src/'plans').mkdir(); (src/'plans'/'spec.md').write_text('依頼書\n'); board.run(src,'add','-A')
        before=(datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ')
        subprocess.run(['git','-C',str(src),'commit','-qm','spec'],check=True,   # before the request (a same-second commit is read as after it)
                       env=dict(os.environ,GIT_COMMITTER_DATE=before,GIT_AUTHOR_DATE=before))
        def commit(text, msg, session, minutes):
            when=(datetime.datetime.now(datetime.timezone.utc)+datetime.timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')
            (src/'plans'/'spec.md').write_text(text); board.run(src,'add','-A')
            subprocess.run(['git','-C',str(src),'commit','-qm',msg,'-m',f'{board.SESSION_TRAILER}: claude:{session}'],check=True,
                           env=dict(os.environ,GIT_COMMITTER_DATE=when,GIT_AUTHOR_DATE=when))
        w=['--root',str(self.root),'--agent','claude','--session','claude-worker-own','--source',str(src),'--policy','ordinary']
        for n,(other,warned) in enumerate([(False,False),(True,True)]):
            rid=self.rid(self.cli('request',*b,'--thread',f'2026-01-01-sc-own-{n}','--to','claude','--to-session','claude-worker-own',
                                  '--reference','eproj/plans/spec.md').stdout)
            commit(f'依頼書 (worker {n})\n','worker fix','0123abcd-1111-2222-3333-444455556666',2+4*n)
            if other: commit('依頼書 (別の窓)\n','ruling by another session','fedcba98-7777-8888-9999-000011112222',3+4*n)
            cid=self.rid(self.cli('claim',*w,'--request',rid,'--summary','引き受けた').stdout)
            s=self.cli('submit',*w,'--request',rid,'--reply-to',cid,'--session-name','0123abcd (opus)','--summary','出した',
                       '--deliverable','results/x.md')
            with board.snapshot(self.root,fresh=True) as snap:
                sub=next(e for e in board.read(snap) if e['event_id']==self.rid(s.stdout))
            self.assertEqual('依頼の後に、 依頼書か依頼書が指す file が変わっている' in s.stderr,warned,s.stderr)
            self.assertEqual('spec-changed-after-request: eproj/plans/spec.md' in (sub.get('details') or ''),warned)
            if warned: self.assertIn('ruling by another session',s.stderr); self.assertNotIn('worker fix',s.stderr)


class NewestModelOfFamily(unittest.TestCase):
    """A family word is the newest version of that family, and step 0 passes a newer one (CONTRACT.md#codex-model-family
    / #claude-model-floor). Measured: a Codex worker asked for an older version ran its later turns on the newer one and
    the exact-match check stopped it; a fixed id in the procedure started workers one version behind."""
    def setUp(self):
        import os
        self.tmp=Path(tempfile.mkdtemp(prefix='newest-model-'))
        self.saved={k:os.environ.get(k) for k in ('AGENT_BOARD_CODEX_LAUNCHER','CLAUDE_MODEL_LIST_FILES')}
        self.stub=self.tmp/'launch-stub.py'
        self.stub.write_text('import sys\n'
                             'if sys.argv[1:3]==["best-model","--family"]:\n'
                             '    best={"astra":"gpt-6.2-astra","sol":"gpt-6.2-sol"}.get(sys.argv[3])\n'
                             '    if best: print(best); sys.exit(0)\n'
                             '    print("分からない: no "+sys.argv[3],file=sys.stderr); sys.exit(1)\n'
                             'sys.exit(2)\n')
        os.environ['AGENT_BOARD_CODEX_LAUNCHER']=str(self.stub)
        self.models=self.tmp/'models.json'
        self.models.write_text(json.dumps({'additionalModelCostsCache':{'claude-opus-5':{},'claude-opus-5-5':{},'claude-fable-5-1':{}},
                                           'additionalModelOptionsCache':[{'value':'claude-fable-5-2[1m]'}]}))
        os.environ['CLAUDE_MODEL_LIST_FILES']=str(self.models)
    def tearDown(self):
        import os, shutil
        for k,v in self.saved.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        shutil.rmtree(self.tmp,ignore_errors=True)
    def test_codex_family_word_resolved_on_the_launch_host(self):
        here=board.this_host()
        self.assertEqual(board.resolve_codex_model('astra',here),'gpt-6.2-astra')
        self.assertEqual(board.resolve_codex_model('Sol',here),'gpt-6.2-sol')
        self.assertEqual(board.resolve_codex_model('astra','another-machine-x'),'astra')   # that machine's launch resolves it
        self.assertEqual(board.resolve_codex_model('gpt-6-astra',here),'gpt-6-astra')      # a versioned id stays as given
        self.assertEqual(board.resolve_codex_model('',here),'')
        with self.assertRaises(ValueError) as cm: board.resolve_codex_model('luna',here)
        self.assertIn('分からない',str(cm.exception)); self.assertIn('--expect-model',str(cm.exception))

    def test_governed_request_preserves_intent_for_delayed_launch_and_legacy_workers(self):
        from unittest.mock import patch
        with self.assertRaisesRegex(ValueError, 'chore は sol'):
            board.codex_model_intent('chore','gpt-6-astra',None)
        with self.assertRaisesRegex(ValueError, 'must name the exact version'):
            board.codex_model_intent('chore','gpt-6-astra','Astra 6.2で')
        pinned=board.codex_model_intent('chore','gpt-6-astra','Astra 6で')
        legacy={'model':'gpt-6-astra','host':board.this_host(),'effort':'xhigh'}
        with self.assertRaisesRegex(ValueError, '旧 Codex 依頼'):
            board.codex_resume_intent(legacy)
        latest=board.codex_resume_intent(legacy,'chore')
        deferred=dict(legacy,**latest)
        self.assertEqual(board.parse_codex_details(board.codex_details(deferred))['model'],'sol')
        self.assertEqual(board.codex_model_intent('physics',None,None)['model'],'astra')
        with patch.object(board,'codex_best_model',return_value='gpt-6.3-sol') as lookup:
            launch=board.codex_launch_fields(deferred)
            self.assertEqual((launch['model'],launch['model-selector']),('gpt-6.3-sol','sol'))
            self.assertEqual(board.codex_launch_fields(dict(legacy,**pinned))['model'],'gpt-6-astra')
            lookup.assert_called_once_with('sol','xhigh')
        self.assertEqual(board.codex_launch_fields(dict(deferred,host='another-machine-x'))['model'],'sol')
        with self.assertRaisesRegex(ValueError, '記録済み'):
            board.codex_resume_intent(deferred,'physics')

    def test_governed_worker_handoff_distinguishes_exact_version_from_latest(self):
        args=(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',None)
        latest=board.codex_handoff_text(*args, {'model':'gpt-6.2-sol','model-selector':'sol','model-mode':'latest','effort':'xhigh'})
        exact=board.codex_handoff_text(*args, {'model':'gpt-6.1-sol','model-selector':'gpt-6.1-sol','model-mode':'exact','effort':'xhigh'})
        self.assertIn('check-self --model gpt-6.2-sol --effort xhigh --latest-family sol --board-root /fixture/board',latest)
        self.assertIn('check-self --model gpt-6.1-sol --effort xhigh --exact-model --board-root /fixture/board',exact)
        self.assertNotIn('or a newer',exact)

    def test_reconcile_binds_the_existing_legacy_thread_and_requires_the_requester(self):
        import contextlib
        from types import SimpleNamespace
        from unittest.mock import patch
        root=self.tmp/'b'; (root/'.local').mkdir(parents=True)
        req=event('request',0)
        rid=req['event_id']
        req['details']='launch-model: gpt-6-astra\nlaunch-effort: xhigh'
        native='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        note=event('note',1,reply=req)
        note['summary']=f'{board.CODEX_LAUNCHED} {native} (fixture, gpt-6-astra xhigh)。'
        board.write_launch_record(root,rid,model='gpt-6-astra',effort='xhigh',codex_thread=native,surface='codex-app')
        a=SimpleNamespace(root=root,request=rid,codex_work='chore',expect_model=None,model_quote=None,agent='codex',session='another')
        with patch.object(board.bc,'load',return_value={'codex_model_policy':True}), \
                patch.object(board,'snapshot',return_value=contextlib.nullcontext(root)), \
                patch.object(board,'read',return_value=[req,note]):
            with self.assertRaisesRegex(ValueError,'元の依頼元'):
                board.cmd_codex_reconcile(a)
            a.agent=req['actor']['agent']; a.session=req['actor']['session_id']
            board.cmd_codex_reconcile(a)
            self.assertEqual(board.launch_record(root,rid)['model_policy'],{'work':'chore','mode':'latest','selector':'sol'})
            with self.assertRaisesRegex(ValueError,'記録済み'):
                board.cmd_codex_reconcile(a)
    def test_codex_handoff_names_the_family_and_reruns_step_zero(self):
        text=board.codex_handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',None,
                                      {'model':'gpt-6.2-astra','effort':'xhigh'})
        self.assertIn('The assigned work must run on the newest Astra (gpt-6.2-astra when it was started) or a newer Astra at xhigh effort',text)
        self.assertIn('check-self --model gpt-6.2-astra --effort xhigh',text)
        self.assertIn('at the start of each later assignment turn',text)
        self.assertIn('A routine queued notice or a quotation of /wrap stays an assignment turn',text)
        self.assertIn('--request 20990101T000000Z-codex-000001 --sync --wrap-ready',text)
        self.assertIn('the wrap skill’s model and effort',text)
        self.assertIn('does not stop the wrap',text)        # open work stops only the closing (CONTRACT.md#codex-worker-wrap-readiness)
        self.assertIn('Only closing this thread',text)
        self.assertNotIn('other work is still open, say what is pending and stop',text)
        self.assertNotIn('start of every later turn',text)
        self.assertIn('--session-name \'<your full thread id, typed out>',text)
        self.assertIn('post that line once as a `note`',text)
        other=board.codex_handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',None,
                                       {'model':'fixture-model','effort':'high'})
        self.assertIn('must run on fixture-model at high effort',other); self.assertNotIn('post that line once',other)
        restricted=board.codex_handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',None,
                                            {'model':'gpt-6.2-astra','effort':'xhigh'},policy='encrypted-metadata-only',source=Path('/fixture/src'))
        self.assertNotIn('post that line once',restricted)   # a restricted thread takes no free text
        self.assertNotIn('--wrap-ready',restricted)           # its board event has no native claim label
        self.assertIn("through the restricted request's source",restricted)

    def test_wrap_readiness_requires_acceptance_for_this_native_claim(self):
        native = 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        role = {'agent':'codex', 'session_id':'role-fixture-worker'}
        r, c, sub = chain()
        r['assignee'] = role
        for e in (c, sub):
            e['actor'].update(role, task=f'{native[:8]} (gpt-6.2-astra)')
        acc = event('accept', 3, reply=sub)
        reviewer = {'agent':'claude', 'session_id':'claude-session-001'}
        expected = NOW+dt.timedelta(seconds=30)
        state = lambda events: reduce_workflow(events, expected)
        verify = lambda prefix: native if prefix == native[:8] else None
        accepted = state([r,c,sub,acc])
        self.assertEqual(accepted['status'], 'accepted')
        self.assertIsNone(board.wrap_ready_error(accepted, [], role, native, verify))
        self.assertIsNotNone(board.wrap_ready_error(state([r,c,sub]), [], role, native, verify))
        self.assertIsNotNone(board.wrap_ready_error(state([r,c,sub,event('revise',3,reply=sub)]), [], role, native, verify))
        self.assertIsNotNone(board.wrap_ready_error(accepted, [], reviewer, native, verify))
        self.assertIsNotNone(board.wrap_ready_error(accepted, [], role, native, lambda _: None))
        launch = event('note',0,agent='claude',reply=r)
        launch['event_id'] = r['event_id'].removesuffix('000000')+'fffffe'
        launch['summary'] = f'{board.CODEX_LAUNCHED} {native} (fixture, gpt-6.2-astra xhigh)。'
        legacy = state([r,launch,c,sub,acc])
        self.assertIsNone(board.wrap_ready_error(legacy, [], role, native, lambda _: None))
        launch['actor']['session_id'] = 'unrelated-reviewer'
        self.assertIsNotNone(board.wrap_ready_error(state([r,launch,c,sub,acc]), [], role, native, lambda _: None))
        full_claim = dict(c,actor=dict(c['actor'],task=f'{native} (gpt-6.2-astra)'))
        self.assertIsNone(board.wrap_ready_error(state([r,full_claim,sub,acc]), [], role, native, lambda _: None))
        self.assertIsNotNone(board.wrap_ready_error(accepted, [], role, '', verify))
        self.assertIsNotNone(board.wrap_ready_error(accepted, [], role, 'not-a-native-id', verify))
        pending = {'status':'requested', 'assigned_to':role}
        self.assertIsNotNone(board.wrap_ready_error(accepted, [pending], role, native, verify))
        alien = {'agent':'codex', 'session_id':'role-other'}
        pending = {'status':'submitted', 'assigned_to':alien,
                   'claim':{'actor':dict(alien,task=f'{native[:8]} (gpt-6.2-astra)')}}
        self.assertIsNotNone(board.wrap_ready_error(accepted, [pending], role, native, verify))
        self.assertIsNotNone(board.wrap_ready_error(accepted, [pending], role, native, lambda _: None))
        self.assertIsNone(board.wrap_ready_error(accepted, [dict(pending, status='accepted')], role, native, verify))
        different = 'bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee'
        assigned_elsewhere = {'status':'working', 'assigned_to':role,
                              'claim':{'actor':dict(role,task=f'{different} (gpt-6.2-astra)')}}
        self.assertIsNone(board.wrap_ready_error(accepted, [assigned_elsewhere], role, native, verify))
    def test_claude_tier_word_gets_the_newest_as_step_zero_floor(self):
        import os
        need_companions(self, 'lib/session_model.py')
        text=board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-claude-000001',None,'opus','xhigh',surface='desktop')
        self.assertIn('must run on the newest opus (claude-opus-5-5 when this was written) or a newer opus at xhigh effort',text)
        self.assertIn('self --expect-model claude-opus-5-5 --expect-effort xhigh',text)
        self.assertIn('post that line once as a `note`',text)
        fab=board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-claude-000001',None,'fable','xhigh',surface='desktop')
        self.assertIn('self --expect-model claude-fable-5-2 ',fab)   # the options list counts, the context suffix dropped
        pinned=board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-claude-000001',None,'claude-fable-5-1','high',surface='desktop')
        self.assertIn('must run on claude-fable-5-1 at high effort',pinned); self.assertIn('self --expect-model claude-fable-5-1 ',pinned)
        self.assertNotIn('post that line once',pinned)
        os.environ['CLAUDE_MODEL_LIST_FILES']=''   # no readable list: step 0 on the tier word, as before
        bare=board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-claude-000001',None,'opus','xhigh',surface='desktop')
        self.assertIn('must run on opus at xhigh effort',bare); self.assertIn('self --expect-model opus ',bare)
    def test_claude_start_arguments_keep_the_tier_word(self):
        # the app and the CLI resolve the word to the newest version; a pinned id would start the next release one behind
        need_companions(self, 'lib/session_model.py')
        root=self.tmp/'b'; root.mkdir()
        (root/'.local').mkdir()
        args,_=board.desktop_plan(root,'role-proj-x','20990101T000000Z-claude-0000aa','(the request itself)','opus','sess-1',
                                  effort='xhigh',project='proj',summary='Fix the parser')
        self.assertEqual(args['model'],'opus'); self.assertIn('--expect-model claude-opus-5-5',args['prompt'])


class SessionWatchClone(SessionWatch):
    """The same through the previous transport (AGENT_BOARD_TRANSPORT=clone): a full read every interval."""
    def setUp(self):
        import os
        self._saved=os.environ.get('AGENT_BOARD_TRANSPORT'); os.environ['AGENT_BOARD_TRANSPORT']='clone'
        super().setUp()
    def tearDown(self):
        import os
        super().tearDown()
        if self._saved is None: os.environ.pop('AGENT_BOARD_TRANSPORT',None)
        else: os.environ['AGENT_BOARD_TRANSPORT']=self._saved


class UpperTierHandoff(unittest.TestCase):
    """A worker on the upper model tier (Claude Fable, Mythos counting as Fable; Codex Astra) gets the line on what is its
    own work and the work-package paragraph in step 3 of its hand-off (claude-config
    multi-session-coordination.md#upper-tier-scope-handback); the other models' hand-offs do not, and the policy line stays
    first in step 3. A research dialogue window on that tier gets the same line with where its bulk work goes, and one on
    another tier neither. No text names a kind of work the window should not do, and the board's own words follow the line."""
    RID='20990101T000000Z-claude-000001'
    MARK='This window runs on the upper model tier'
    LINE=("Anything you need in order to think is this window's own work, whatever kind of work it is: do it here, without asking"
          " the requester first; so is anything small, and anything you are in doubt about. Hand over only the bulk work that is left"
          " once the thinking is settled.")
    BANS=('do only the work that needs this model','Do not do a lower-tier item','when unsure, put','is not this window\'s','a script you would',
          'counting, splitting','in at most three lines','you are unsure about','lower-tier item you did yourself')

    def line_only(self, text):
        self.assertEqual(text.count(self.MARK),1); self.assertIn(self.MARK+'. '+self.LINE,text)
        for w in self.BANS: self.assertNotIn(w,text)

    def claude(self, model, **kw):
        return board.handoff_text(Path('/fixture/board'),'role-fixture-worker',self.RID,'fixture/spec.md',model,'xhigh',
                                  surface='desktop',project='fixture',policy='ordinary',**kw)

    def codex(self, model, **fields):
        return board.codex_handoff_text(Path('/fixture/board'),'role-fixture-worker','20990101T000000Z-codex-000001',None,
                                        dict({'model':model,'effort':'xhigh'},**fields))

    def test_claude_upper_tier_only(self):
        for m in ('claude-fable-5-2','claude-mythos-1'):
            step3=self.claude(m).split('\n3. ',1)[1]
            self.line_only(step3); self.assertIn('#upper-tier-scope-handback',step3)
            self.assertTrue(step3.startswith('If the spec asks for an implementation'),step3[:80])
            self.assertIn('send the requester one line that you wrote it',step3)
            self.assertIn('the check that shows it done with its command and passing value',step3)
            self.assertIn('a piece the spec already settles goes out right after your claim',step3)
        for m in ('claude-opus-5-5','fixture-model'):
            self.assertNotIn(self.MARK,self.claude(m),m)

    def test_the_boards_own_words_follow_the_line(self):
        import tempfile
        words='The owner (2099-01-01): "a script for its own thinking is fine."'
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/'board.json').write_text(json.dumps({'board_format':1,'audience':'owner','encryption':'none','branch':'main'}))
            opt=root/'board.options.json'; opt.write_text(json.dumps({'upper_tier_note':{'text':words+'\n','rule':'docs/x.md'}}))
            def claude(model,**kw):
                return board.handoff_text(root,'role-fixture-worker',self.RID,'fixture/spec.md',model,'xhigh',surface='desktop',
                                          project='fixture',policy='ordinary',**kw)
            for t in (claude('claude-fable-5-2'),claude('claude-fable-5-2',dialogue=True),claude('fable',dialogue='role-fixture-build-desk'),
                      board.codex_handoff_text(root,'role-fixture-worker','20990101T000000Z-codex-000001',None,{'model':'gpt-6.2-astra','effort':'xhigh'})):
                self.assertIn(self.LINE+' '+words+' ',t); self.assertEqual(t.count(words),1)
            for t in (claude('claude-opus-5-5'),claude('claude-opus-5-5',dialogue=True)): self.assertNotIn(words,t)
            for bad in ({'text':''},{'text':1},'words',{'text':'x','more':1}):
                opt.write_text(json.dumps({'upper_tier_note':bad}))
                with self.assertRaises(ValueError): board.bc.load(root)
                self.assertEqual(board.upper_tier_note(root),'')     # a hand-off is still written
            opt.unlink(); self.assertEqual(board.upper_tier_note(root),'')

    def test_dialogue_window_gets_its_own_line(self):
        for desk,to in ((True,'the requester'),('role-fixture-build-desk','the desk')):
            for m in ('claude-fable-5-2','claude-mythos-1','fable'):
                t=self.claude(m,dialogue=desk); first,rest=t.split('\n',1)
                self.assertEqual(t.count(self.MARK),1,m); self.assertNotIn('#upper-tier-scope-handback',t)   # not the worker's paragraph
                self.line_only(t); own=first[first.index(self.MARK):]
                for w in (f'Send that work to {to} in one message',f'give it to {to}, which puts it'):
                    self.assertIn(w,own)
                self.assertNotIn('the desk' if to=='the requester' else 'the requester, which puts it',own)
                self.assertNotIn('check script',t); self.assertIn('a check of a formula you ran',first)
            for m in ('claude-opus-5-5','fixture-model'):
                t=self.claude(m,dialogue=desk); self.assertNotIn(self.MARK,t,m); self.assertIn('a check of a formula you ran',t)

    def test_codex_astra_only(self):
        step3=self.codex('gpt-6.2-astra').split('\n3. ',1)[1]
        self.line_only(step3); self.assertIn('(the requester reads the board)',step3)
        self.assertNotIn('SendMessage',step3)
        self.assertTrue(step3.startswith('If the spec asks for an implementation'),step3[:80])
        self.assertIn(self.MARK,self.codex('gpt-6.2-astra',**{'model-selector':'astra','model-mode':'latest'}))
        for m in ('gpt-6.2-sol','fixture-model'):
            self.assertNotIn(self.MARK,self.codex(m),m)

    def test_premium_note_keeps_the_effort_baseline(self):
        top=board.premium_note('claude-fable-5-2','xhigh',None)
        self.assertNotIn('--expect-model / --effort を一段下げ',top)
        self.assertIn('#upper-tier-scope-handback',top)
        mx=board.premium_note('claude-opus-5-5','max','the worker derives the curve')
        self.assertIn('max なら --effort を既定の xhigh に戻して',mx)
        self.assertNotIn('#upper-tier-scope-handback',mx)
        self.assertEqual(board.premium_note('claude-opus-5-5','xhigh',None),'')



class SourceFetchHandoff(unittest.TestCase):
    """CONTRACT.md#source-fetch-handoff: every worker's step 3, on any model tier, tells it to read a paper that is not on
    disk but on arXiv in the HTML version, to list it in the submit and to ask the requester for the file, after the
    upper-tier paragraph whose work-package rule the text limits. It says not to download it in the worker's window. A
    research dialogue window keeps its own step 3."""
    MARK='A paper the work needs that is on arXiv but not on disk: read its HTML version without saving a file'
    RID=UpperTierHandoff.RID; claude=UpperTierHandoff.claude; codex=UpperTierHandoff.codex

    def step3(self, text, upper, tell):
        s=text.split('\n3. ',1)[1].split('\n4. ',1)[0]
        self.assertEqual(s.count(self.MARK),1,s[:400])
        own=s[s.index(self.MARK):].split('#arxiv-source-fetch)',1)[0]
        for w in ('https://arxiv.org/html/<id>vN','list its id and version in the submit',
                  'do not download it in this window unless the owner asks for it here: '+tell+' and go on',
                  'Do not leave the paper as unverified or write a work package for it'):
            self.assertIn(w,own)
        self.assertNotIn('without asking',own)
        self.assertEqual("(the app's rule on saving files, not a limit the owner set)" in own,'SendMessage' in tell)
        self.assertEqual('SendMessage' in own,'SendMessage' in tell)
        self.assertTrue(s.startswith('If the spec asks for an implementation'),s[:80])
        self.assertEqual(UpperTierHandoff.MARK in s,upper)
        if upper: self.assertLess(s.index('#upper-tier-scope-handback'),s.index(self.MARK))

    def test_every_claude_worker(self):
        tell='ask the requester in one line (SendMessage)'
        for m,upper in (('claude-fable-5-2',True),('claude-opus-5-5',False),('fixture-model',False)):
            for stage in ('policy','implement-ref','other'): self.step3(self.claude(m,stage=stage),upper,tell)
        self.step3(board.handoff_text(Path('/fixture/board'),'role-fixture-worker',self.RID,None,'claude-opus-5-5','xhigh',
                                      project='fixture',policy='encrypted-metadata-only'),False,tell)

    def test_every_codex_worker(self):
        for m,upper in (('gpt-6.3-astra',True),('gpt-6.2-sol',False)):
            self.step3(self.codex(m),upper,'ask the requester in a `note`')

    def test_dialogue_window_without_it(self):
        self.assertNotIn(self.MARK,self.claude('claude-fable-5-2',dialogue=True))


class BackgroundDelivery(EffortFlag):
    """CONTRACT.md#background-delivery: an owner board's request whose worker starts with the desktop app's start_session is
    saved and queued, the command prints the arguments and returns, and the deliverer posts the queue in save order. Why
    (measured): a post reads and rebuilds the whole board, three requests with their reviewer handovers outlived the Bash
    call's default timeout, the call went to the background, and the turn its result started could not start sessions."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None
    KEYS = EffortFlag.KEYS + ('AGENT_BOARD_BACKGROUND_DELIVERY','AGENT_BOARD_DELIVER_SPAWN','AGENT_BOARD_DELIVER_WAIT_S','AGENT_BOARD_REQUEST_DESK')

    def setUp(self):
        import os
        if bt.transport()=='clone':   # off under the previous transport by design (board.background_delivery)
            self.skipTest('background delivery is for the default transport')
        EffortFlag.setUp(self)
        os.environ.update({'AGENT_BOARD_LAUNCH_SURFACE':'desktop','AGENT_BOARD_DEFAULT_REVIEWER':'role-<project>-owner-review',
                           'AGENT_BOARD_DELIVER_SPAWN':'0','AGENT_BOARD_DELIVER_WAIT_S':'0'})

    def remote_events(self):
        with board.snapshot(self.root,fresh=True) as snap: return list(board.read(snap))

    def queue(self, thread, *extra):
        p=self.cli('request',*self.post_args(),'--thread',thread,'--to','claude','--to-session','role-eproj-bgworker',*extra)
        rid=self.rid(p.stdout)
        hid=next(l.split()[1] for l in p.stdout.splitlines() if l.startswith('queued '))
        return p,rid,hid

    def test_queued_then_delivered_in_order(self):
        p,rid,hid=self.queue('2026-01-01-bg-a')
        self.assertIn('delivery=queued',p.stdout); self.assertNotIn('\nposted ',p.stdout)
        self.assertIn('"initiation": "user_asked"',p.stdout)                    # the start_session arguments are printed now
        self.assertIn(f'--wait-request {rid}',(board.outbox_dir(self.root)/(rid+'.handoff.txt')).read_text())
        self.assertNotIn(rid,{e['event_id'] for e in self.remote_events()})      # not on the board yet
        self.assertEqual([e['event_id'] for e,_ in board.queued_events(self.root)],[rid,hid])
        d=self.cli('deliver','--root',str(self.root))
        self.assertEqual([l for l in d.stdout.splitlines() if l.startswith('posted ')],[f'posted {rid}',f'posted {hid}'])
        ids=[e['event_id'] for e in self.remote_events()]
        self.assertLess(ids.index(rid),ids.index(hid))                             # the handover after its request
        self.assertEqual(board.queued_events(self.root),[])
        w=board.view.derive(self.remote_events(),board.view.now_utc())[('eproj','2026-01-01-bg-a')]['workflow']
        self.assertEqual(w['reviewer']['session_id'],'role-eproj-owner-review')
        self.assertIn('配送待ちは無い',self.cli('deliver','--root',str(self.root)).stdout)

    def test_worker_waits_for_the_request_then_reads_it(self):
        import sys, time
        p,rid,hid=self.queue('2026-01-01-bg-b')
        waiter=subprocess.Popen([sys.executable,str(board.ENGINE/'board.py'),'inbox','--root',str(self.root),'--agent','claude',
                                 '--session','role-eproj-bgworker','--sync','--wait-request',rid],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        time.sleep(3)
        self.assertIsNone(waiter.poll())                                           # still waiting: the request is queued here
        self.cli('deliver','--root',str(self.root))
        out,err=waiter.communicate(timeout=120)
        self.assertEqual(waiter.returncode,0,err); self.assertIn('掲示板に載っていない',err); self.assertIn(rid,out)
        # already on the board: returns at once
        q=self.cli('inbox','--root',str(self.root),'--agent','claude','--session','role-eproj-bgworker','--sync','--wait-request',rid)
        self.assertIn(rid,q.stdout)
        # the requester's show --sync right after its request waits the same way while the request is queued here
        p2,rid2,hid2=self.queue('2026-01-01-bg-b2')
        shower=subprocess.Popen([sys.executable,str(board.ENGINE/'board.py'),'show','--root',str(self.root),'--agent','claude',
                                 '--session','claude-win-9','--request',rid2,'--sync'],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        time.sleep(3); self.assertIsNone(shower.poll())
        self.cli('deliver','--root',str(self.root))
        out2,err2=shower.communicate(timeout=120)
        self.assertEqual(shower.returncode,0,err2); self.assertIn(rid2,out2)
        bad=self.cli('inbox','--root',str(self.root),'--agent','claude','--session','role-eproj-bgworker','--wait-request',rid,ok=False)
        self.assertNotEqual(bad.returncode,0); self.assertIn('--wait-request is for inbox / show with --sync',bad.stderr)

    def test_failed_delivery_reaches_requester_and_worker(self):
        p,rid,hid=self.queue('2026-01-01-bg-c')
        good=board.run(self.root,'remote','get-url','origin').stdout.decode().strip()
        board.run(self.root,'remote','set-url','origin',str(self.base/'no-such-remote.git'))
        try:
            d=self.cli('deliver','--root',str(self.root),ok=False)
            self.assertEqual(d.returncode,1); self.assertIn(f'配送に失敗: {rid}',d.stdout)
            self.assertEqual(board.delivery_state(self.root,rid),'failed'); self.assertEqual(board.delivery_state(self.root,hid),'failed')
            self.assertIn(rid,board.delivery_failure(self.root,hid)['why'])     # the handover failed because its request did
            self.assertEqual(board.queued_events(self.root),[])
            log=(board.outbox_dir(self.root)/board.DELIVER_LOG).read_text()
            self.assertIn(f'retry request {rid}',log); self.assertIn(f'failed request {rid}',log)
            w=self.cli('watch','--root',str(self.root),'--agent','claude','--session','claude-win-9','--request',rid,'--max-minutes','1',ok=False)
            self.assertEqual(w.returncode,4); self.assertIn('🔴 配送に失敗',w.stdout); self.assertIn(f'--event-id {rid}',w.stdout)
            k=self.cli('inbox','--root',str(self.root),'--agent','claude','--session','role-eproj-bgworker','--sync','--wait-request',rid,ok=False)
            self.assertEqual(k.returncode,4); self.assertIn('spec を読まない',k.stdout)
        finally:
            board.run(self.root,'remote','set-url','origin',good)
        r=self.cli('retry','--root',str(self.root),'--agent','claude','--session','claude-win-9','--event-id',rid,'--project','eproj','--policy','ordinary')
        self.assertIn(f'posted {rid}',r.stdout); self.assertIn(rid,{e['event_id'] for e in self.remote_events()})
        self.assertEqual(board.delivery_state(self.root,rid),'')                 # a landed retry clears the record
        h=self.cli('retry','--root',str(self.root),'--agent','claude','--session','claude-win-9','--event-id',hid,'--project','eproj','--policy','ordinary')
        self.assertIn(f'posted {hid}',h.stdout); self.assertEqual(board.failed_for_request(self.root,rid),[])

    def test_foreground_post_delivers_the_queue_first(self):
        p,rid,hid=self.queue('2026-01-01-bg-d')
        n=self.cli('note','--root',str(self.root),'--agent','claude','--session','claude-win-9','--source',str(self.base/'eproj'),
                   '--policy','ordinary','--project','eproj','--thread','2026-01-01-bg-other','--summary','別の thread の note')
        nid=self.rid(n.stdout)
        ids=[e['event_id'] for e in self.remote_events()]
        self.assertLess(ids.index(rid),ids.index(hid)); self.assertLess(ids.index(hid),ids.index(nid))
        self.assertEqual(board.queued_events(self.root),[])

    def test_off_switches_and_out_of_scope(self):
        import os
        b=self.post_args()
        f=self.cli('request',*b,'--thread','2026-01-01-bg-e','--to','claude','--to-session','role-eproj-bgworker','--foreground-delivery')
        self.assertIn('delivery=pending',f.stdout); self.assertIn('\nposted ',f.stdout)
        os.environ['AGENT_BOARD_BACKGROUND_DELIVERY']='0'
        g=self.cli('request',*b,'--thread','2026-01-01-bg-f','--to','claude','--to-session','role-eproj-bgworker')
        self.assertIn('\nposted ',g.stdout)
        os.environ.pop('AGENT_BOARD_BACKGROUND_DELIVERY')
        h=self.cli('request',*b,'--thread','2026-01-01-bg-g','--to','claude','--to-session','claude-worker-native')   # not a role: no start_session
        self.assertIn('\nposted ',h.stdout)
        os.environ['AGENT_BOARD_LAUNCH_SURFACE']='background'                    # the CLI line: posted in the foreground as before
        i=self.cli('request',*b,'--thread','2026-01-01-bg-h','--to','claude','--to-session','role-eproj-bgworker','--no-launch')
        self.assertIn('\nposted ',i.stdout)
        os.environ['AGENT_BOARD_LAUNCH_SURFACE']='desktop'
        j=self.cli('request',*b,'--thread','2026-01-01-bg-k','--to','claude','--to-session','role-eproj-bgworker','--no-launch')
        self.assertIn('\nposted ',j.stdout)                                      # --no-launch: this window starts nobody now
        pv=self.cli('request',*b,'--thread','2026-01-01-bg-i','--to','claude','--to-session','role-eproj-bgworker','--preview')
        self.assertNotIn('delivery=queued',pv.stdout)
        self.assertEqual(board.queued_events(self.root),[])

    def test_desk_requests_queue_first_and_one_deliverer_posts_all(self):
        """The request desk's own request (a reviewer's standing request) is queued without a deliverer of its own; the
        outer request is built against it and starts the one deliverer at exit, which posts them in save order."""
        import os, time, textwrap
        flag=self.base/'desk-spawn-env.txt'
        desk=self.root/'desk.py'
        desk.write_text(textwrap.dedent(f"""\
            import json, os, subprocess, sys
            open({str(flag)!r},'w').write(os.environ.get('AGENT_BOARD_DELIVER_SPAWN',''))
            r=subprocess.run([sys.executable,{str(board.ENGINE/'board.py')!r},'request','--root',os.environ['AGENT_BOARD_ROOT'],
                '--agent','claude','--session','claude-win-9','--source',{str(self.base/'eproj')!r},'--policy','ordinary',
                '--project','eproj','--thread','2026-01-01-bg-j-desk','--to','claude','--to-session','role-eproj-reviewer',
                '--summary','検収係','--acceptance','常駐','--expect-model','claude-opus-5-5'],capture_output=True,text=True)
            sys.stderr.write(r.stdout+r.stderr)
            print(json.dumps({{'env':{{'AGENT_BOARD_DEFAULT_REVIEWER':'role-eproj-reviewer'}}}}))
        """))
        self.post_args()
        cfg=json.loads((self.root/'board.json').read_text()); cfg['request_desk']={'command':['desk.py']}
        (self.root/'board.json').write_text(json.dumps(cfg))
        board.run(self.root,'add','board.json','desk.py'); board.run(self.root,'commit','-q','-m','desk'); board.run(self.root,'push','-q','origin','main')
        os.environ.pop('AGENT_BOARD_DELIVER_SPAWN')                               # the real path: the outer request starts the deliverer
        p=self.cli('request',*self.post_args(),'--thread','2026-01-01-bg-j','--to','claude','--to-session','role-eproj-bgworker')
        self.assertEqual(flag.read_text(),'0')                                    # the desk's own requests only queue
        rid=self.rid(p.stdout); self.assertIn('delivery=queued',p.stdout)
        deadline=time.time()+120
        while board.queued_events(self.root) and time.time()<deadline: time.sleep(1)
        log=board.outbox_dir(self.root)/board.DELIVER_LOG
        self.assertEqual(board.queued_events(self.root),[],log.read_text() if log.exists() else '(no deliver.log)')
        evs=self.remote_events(); ids=[e['event_id'] for e in evs]
        desk_req=next(e['event_id'] for e in evs if e['kind']=='request' and e['thread_id']=='2026-01-01-bg-j-desk')
        self.assertLess(ids.index(desk_req),ids.index(rid))                       # the desk's request landed first
        w=board.view.derive(evs,board.view.now_utc())[('eproj','2026-01-01-bg-j')]['workflow']
        self.assertEqual(w['reviewer']['session_id'],'role-eproj-reviewer')
        self.assertFalse(list(board.outbox_dir(self.root).glob('*'+board.FAILED_SUFFIX)))


LOSE_ALL='r'*board.POST_ATTEMPTS   # a pre-receive plan that loses every push of one post

class LostPost(EffortFlag):
    """CONTRACT.md#lost-post-queue: a foreground post whose pushes all lost to other writers is queued for the
    background deliverer, a request with its reviewer handover right after it. Why (measured): a third of the posts of a
    busy hour failed, a `--no-launch` request lost its handover because `retry` posts the request alone, and `retry` of a
    pickup never worked because no copy was saved."""
    test_order = test_three_surfaces = test_preview_writes_nothing_to_the_outbox = test_refusals_and_live_note = None
    KEYS = BackgroundDelivery.KEYS; setUp = BackgroundDelivery.setUp; remote_events = BackgroundDelivery.remote_events

    def lose(self, plan):
        """The remote answers the next pushes from `plan`, one letter each: r = rejected (another writer won), . = taken."""
        (self.base/'plan').write_text(plan)
        hook=self.remote/'hooks'/'pre-receive'
        hook.write_text(f"""#!/bin/sh
p='{self.base/'plan'}'
c=$(head -c1 "$p"); tail -c +2 "$p" > "$p.n"; mv "$p.n" "$p"
[ "$c" != r ]
"""); hook.chmod(0o700)

    def left(self): return (self.base/'plan').read_text()

    def request(self, thread, *extra, ok=True):
        return self.cli('request',*self.post_args(),'--thread',thread,'--to','claude','--to-session','role-eproj-bgworker',*extra,ok=ok)

    def act(self, op, *args, session='role-eproj-bgworker', ok=True):
        return self.cli(op,'--root',str(self.root),'--agent','claude','--session',session,'--source',str(self.base/'eproj'),
                        '--policy','ordinary','--project','eproj',*args,ok=ok)

    def ids(self): return [e['event_id'] for e in self.remote_events()]

    def test_request_and_its_handover_go_to_the_queue(self):
        self.lose(LOSE_ALL); p=self.request('2026-01-01-lost-a','--no-launch'); rid=self.rid(p.stdout)
        self.assertEqual(self.left(),'')
        self.assertIn(f'\ndelivery=queued ({board.POST_ATTEMPTS} 回続けて',p.stdout); self.assertNotIn('\nposted ',p.stdout)
        queued=[l.split()[1] for l in p.stdout.splitlines() if l.startswith('queued ')]
        self.assertEqual(queued[0],rid); self.assertEqual(len(queued),2); hid=queued[1]
        self.assertIn(f'--wait-request {rid}',p.stdout); self.assertNotIn(' launch --root',p.stdout)   # --no-launch: no line to start one
        self.assertEqual([e['event_id'] for e,_ in board.queued_events(self.root)],[rid,hid]); self.assertNotIn(rid,self.ids())
        d=self.cli('deliver','--root',str(self.root))
        self.assertEqual([l for l in d.stdout.splitlines() if l.startswith('posted ')],[f'posted {rid}',f'posted {hid}'])
        w=board.view.derive(self.remote_events(),board.view.now_utc())[('eproj','2026-01-01-lost-a')]['workflow']
        self.assertEqual(w['reviewer']['session_id'],'role-eproj-owner-review')

    def test_handover_alone_lost(self):
        self.lose('.'+LOSE_ALL); p=self.request('2026-01-01-lost-b','--no-launch'); rid=self.rid(p.stdout)
        self.assertEqual(self.left(),''); self.assertIn(f'\nposted {rid}',p.stdout)
        hid=next(l.split()[1] for l in p.stdout.splitlines() if l.startswith('queued '))
        self.assertEqual([e['event_id'] for e,_ in board.queued_events(self.root)],[hid])
        self.assertIn(f'--request {rid}',p.stdout)                                  # the command went on to its watch line
        self.cli('deliver','--root',str(self.root)); self.assertIn(hid,self.ids())

    def test_one_loss_fewer_still_posts_in_the_command(self):
        self.lose(LOSE_ALL[1:]); p=self.request('2026-01-01-lost-c','--no-launch')
        self.assertEqual(self.left(),''); self.assertEqual(p.stdout.count('\nposted '),2); self.assertEqual(board.queued_events(self.root),[])

    def test_claim_waits_for_its_own_landing(self):
        rid=self.rid(self.request('2026-01-01-lost-d','--no-launch').stdout)
        self.lose(LOSE_ALL); c=self.act('claim','--request',rid,'--summary','受け持つ'); cid=self.rid(c.stdout)
        self.assertIn('確かめるまで仕事を始めない',c.stdout); self.assertNotIn('\nposted ',c.stdout)
        # another worker's claim lands first (written by hand, as another machine's would): the queued one is refused
        r=next(e for e in self.remote_events() if e['event_id']==rid); other=dict(json.loads((board.outbox_dir(self.root)/(cid+'.json')).read_text()))
        other['event_id']='20260101T000000Z-claude-0f0f0f'; other['actor']=dict(other['actor'],instance='claude@fixture-other',task='0f0f0f0f (opus)')
        marker=board.outbox_dir(self.root)/(cid+board.QUEUED_SUFFIX); text=marker.read_text(); marker.unlink()
        board.post(self.root,other); marker.write_text(text)
        k=self.cli('deliver','--root',str(self.root),ok=False); self.assertEqual(k.returncode,1)
        w=self.cli('inbox','--root',str(self.root),'--agent','claude','--session','role-eproj-bgworker','--sync','--wait-request',cid,ok=False)
        self.assertEqual(w.returncode,4); self.assertIn(f'配送に失敗: {cid}',w.stdout); self.assertNotIn('spec を読まない',w.stdout)
        self.assertNotIn(cid,self.ids()); self.assertEqual(r['kind'],'request')

    def test_the_command_starts_the_deliverer(self):
        import os, time
        os.environ.pop('AGENT_BOARD_DELIVER_SPAWN')
        rid=self.rid(self.request('2026-01-01-lost-e','--no-launch').stdout)
        self.lose(LOSE_ALL); c=self.act('claim','--request',rid,'--summary','受け持つ'); cid=self.rid(c.stdout)
        deadline=time.time()+90                                                    # looked at before the wait: without a deliverer that waits its full 15 minutes
        while board.queued_events(self.root) and time.time()<deadline: time.sleep(0.2)
        self.assertEqual(board.queued_events(self.root),[])
        self.cli('inbox','--root',str(self.root),'--agent','claude','--session','role-eproj-bgworker','--sync','--wait-request',cid)
        self.assertIn(cid,self.ids())

    def test_pickup_names_itself_not_retry(self):
        rid=self.rid(self.request('2026-01-01-lost-f','--no-launch').stdout)
        self.lose(LOSE_ALL); p=self.act('pickup','--request',rid,'--summary','読む',session='claude-win-9',ok=False)
        self.assertEqual(p.returncode,1); self.assertIn('同じ pickup をもう一度打つ',p.stderr)
        self.assertNotIn('retry --event-id',p.stderr); self.assertIn('Last push error',p.stderr)
        self.assertEqual(board.queued_events(self.root),[])
        q=self.act('pickup','--request',rid,'--summary','読む',session='claude-win-9'); self.assertIn('posted ',q.stdout)

    def test_what_is_not_queued(self):
        import argparse
        from unittest import mock
        own={'audience':'owner'}; ns=lambda **k: argparse.Namespace(**dict(dict(agent='claude',decision_for=None,routine_receipt=None,foreground_delivery=False),**k))
        self.assertTrue(board.lost_post_queues(ns(),own))
        for a,cfg,kw in ((ns(),own,{'edit':True}),(ns(),own,{'touch':True}),(ns(agent='codex'),own,{}),(ns(agent='human'),own,{}),
                         (ns(decision_for=('a','b','c')),own,{}),(ns(routine_receipt='x'),own,{}),(ns(foreground_delivery=True),own,{}),
                         (ns(),{'audience':'collaborators'},{})):
            self.assertFalse(board.lost_post_queues(a,cfg,**kw),(a,cfg,kw))
        with mock.patch.dict('os.environ',{board.BACKGROUND_DELIVERY_ENV:'0'}): self.assertFalse(board.lost_post_queues(ns(),own))
        with mock.patch.object(board.bt,'transport',return_value='clone'): self.assertFalse(board.lost_post_queues(ns(),own))
        # --foreground-delivery: the error and its retry line as before
        self.lose(LOSE_ALL); p=self.request('2026-01-01-lost-g','--no-launch','--foreground-delivery',ok=False)
        self.assertEqual(p.returncode,1); self.assertIn('retry --event-id',p.stderr); self.assertEqual(board.queued_events(self.root),[])

    def test_a_refusal_is_not_a_lost_post(self):
        for m in ('git push failed: denied','thread is closed','three attempts'): self.assertFalse(board.lost_post(ValueError(m)),m)
        self.assertTrue(board.lost_post(board.exhausted_post_error({'event_id':'x'},'! [rejected]')))
        self.assertFalse(board.lost_post(OSError(board.LOST_POST)))


if __name__=='__main__': unittest.main()
