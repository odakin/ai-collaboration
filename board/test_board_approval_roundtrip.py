#!/usr/bin/env python3
"""The reviewer's approval made once and received once (CONTRACT.md#edit-approval, #approve-apply-then-accept): what the
rule guard would refuse at apply is said before the approval is written, `retry` does not deliver an approval, an accept
waits for the approved text to land, and a review window is marked for the hook that reads its commands."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import board
import test_board as tb

NATIVE='bbbbbbbb-1111-2222-3333-444444444444'; ROLE='role-example-chore-reviewer'
GIT_ENV=dict(GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1',GIT_AUTHOR_NAME='f',GIT_AUTHOR_EMAIL='f@example.invalid',
             GIT_COMMITTER_NAME='f',GIT_COMMITTER_EMAIL='f@example.invalid',PATH='/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin')


def answering(out, rc=0):
    """A JSON argv for board.APPROVAL_PRECHECK_ENV that keeps its stdin next to the answer it prints."""
    return lambda keep: json.dumps([sys.executable,'-c',
        'import sys; open(sys.argv[1],"w").write(sys.stdin.read()); print(sys.argv[2]); sys.exit(int(sys.argv[3]))',
        str(keep),out if isinstance(out,str) else json.dumps(out),str(rc)])


class Precheck(tb.EditApprovalUnit):
    """approve-edit asks the guard's own functions before it writes."""
    def ask(self, out, rc=0, **kw):
        keep=Path(self.td.name)/'stdin.json'; err=io.StringIO()
        with mock.patch.dict(os.environ,{board.APPROVAL_PRECHECK_ENV:answering(out,rc)(keep)}):
            with mock.patch.object(sys,'stderr',err):
                try: got=self.run_form(**kw)
                except ValueError as ex: got=ex
        return got,json.loads(keep.read_text())

    def test_a_refusal_at_apply_is_said_before_writing(self):
        got,sent=self.ask({'problems':['この窓が候補を書いたと数えられる','領域が違う'],'skipped':''})
        self.assertIsInstance(got,ValueError)
        for w in ('書かずに直す','この窓が候補を書いたと数えられる','領域が違う'): self.assertIn(w,str(got))
        self.assertEqual((sent['file'],sent['native'],sent['request'],sent['regions'],sent['mode']),
                         ('rules.md',NATIVE,self.events[0]['event_id'],['authority:file'],'100644'))
        self.assertEqual(Path(sent['repo']).name,'work'); self.assertEqual(sent['candidate'],str(self.cand))
        self.assertEqual([e['event_id'] for e in sent['events']],[e['event_id'] for e in self.events])
        self.assertEqual(sent['submission']['event_id'],self.events[3]['event_id'])

    def test_no_problem_writes(self):
        got,_=self.ask({'problems':[],'skipped':''})
        self.assertTrue(str(got).startswith(board.EDIT_APPROVAL_HEAD))

    def test_a_checker_that_cannot_answer_does_not_stop_the_approval(self):
        for out,rc in (('not json',0),({'problems':[]},3),({'problems':'x'},0),({'problems':[],'skipped':'委任なし'},0)):
            got,_=self.ask(out,rc)
            self.assertTrue(str(got).startswith(board.EDIT_APPROVAL_HEAD),(out,rc,got))
        with mock.patch.dict(os.environ,{board.APPROVAL_PRECHECK_ENV:json.dumps(['/nonexistent/x'])}):
            self.assertTrue(self.run_form().startswith(board.EDIT_APPROVAL_HEAD))

    def test_the_real_checker_reads_a_contaminated_window(self):
        # the sibling script itself, on a window whose transcript passes the candidate to an interpreter
        script=board.ENGINE.parent.parent/'claude-config'/'scripts'/'reviewer-approval-precheck.py'
        if not script.is_file(): self.skipTest('claude-config is not next to this engine')
        out=subprocess.run([sys.executable,str(script),'--selftest'],capture_output=True,text=True)
        self.assertEqual(out.returncode,0,out.stdout+out.stderr)


class Landed(unittest.TestCase):
    """An accept waits for the approved text of each file, whichever road applied it."""
    RID='20260101T000000Z-claude-aaaaaa'

    def setUp(self):
        self.td=tempfile.TemporaryDirectory(); self.ws=Path(self.td.name).resolve(); self.work=self.ws/'work'
        remote=self.ws/'remote.git'; self.other=self.ws/'other'
        subprocess.run(['git','init','-q','--bare','-b','main',str(remote)],check=True,env=GIT_ENV)
        subprocess.run(['git','clone','-q',str(remote),str(self.work)],check=True,env=GIT_ENV,capture_output=True)
        self.g('checkout','-q','-b','main'); self.put('base\n','x'); self.g('push','-q','-u','origin','main')

    def tearDown(self): self.td.cleanup()
    def g(self, *a, cwd=None): return subprocess.run(['git',*a],cwd=cwd or self.work,check=True,env=GIT_ENV,capture_output=True,text=True).stdout
    def put(self, text, msg, cwd=None):
        (Path(cwd or self.work)/'rules.md').write_text(text); self.g('add','-A',cwd=cwd); self.g('commit','-qm',msg,cwd=cwd)

    def approval(self, text, i, file='rules.md', repo='work'):
        sha=hashlib.sha256(text.encode()).hexdigest()
        return {'event_id':f'20260101T00000{i}Z-claude-app00{i}','kind':'note','request_id':self.RID,'created_at':f'2026-01-01T00:00:0{i}Z',
                'actor':{'agent':'claude','session_id':ROLE},
                'details':f'{board.EDIT_APPROVAL_HEAD}\nrequest: {self.RID}\nrepo: {repo}\nfile: {file}\ncandidate-sha256: {sha}\ncheck: x'}

    def accept(self, events, unused=()):
        import argparse
        err=io.StringIO()
        with contextlib.redirect_stderr(err):
            try: got=board.accept_approval_lines(argparse.Namespace(request=self.RID,approval_unused=list(unused)),events,self.ws)
            except ValueError as ex: got=ex
        return got,err.getvalue()

    def test_an_approval_not_applied_yet_holds_the_accept(self):
        got,_=self.accept([self.approval('new\n',1)])
        self.assertIsInstance(got,ValueError); self.assertIn('work/rules.md',str(got)); self.assertIn('当てて push した後',str(got))
        self.put('new\n','apply'); got,_=self.accept([self.approval('new\n',1)])
        self.assertIsInstance(got,ValueError)                                      # committed here, not published yet
        self.g('push','-q'); self.assertEqual(self.accept([self.approval('new\n',1)])[0],[])

    def test_published_from_another_clone(self):
        self.g('clone','-q',str(self.ws/'remote.git'),str(self.other),cwd=self.ws)
        self.put('new\n','apply',cwd=self.other); self.g('push','-q',cwd=self.other)
        self.assertEqual(self.accept([self.approval('new\n',1)])[0],[])            # fetched before it says no

    def test_the_file_decides_not_the_approval(self):
        # measured: an approval written with a wrong region and replaced, and one refused at apply whose text then went in
        # on the owner's words
        self.put('new\n','applied on the owner\'s words'); self.g('push','-q')
        wrong=self.approval('mistaken\n',1); again=self.approval('new\n',2)
        self.assertEqual(self.accept([wrong,again])[0],[]); self.assertEqual(self.accept([again])[0],[])
        got,_=self.accept([again,self.approval('third\n',3)])                      # the last approval is the one that counts
        self.assertIsInstance(got,ValueError)

    def test_changed_again_after_it_landed(self):
        self.put('new\n','apply'); self.put('newer\n','someone else'); self.g('push','-q')
        self.assertEqual(self.accept([self.approval('new\n',1)])[0],[])

    def test_a_file_that_will_not_be_applied(self):
        ev=[self.approval('new\n',1)]
        self.assertEqual(self.accept(ev,['work/rules.md: 方針が変わって当てない'])[0],['approval-unused: work/rules.md: 方針が変わって当てない'])
        for bad in ('work/rules.md','work/rules.md: ','work/other.md: x'):
            got,_=self.accept(ev,[bad]); self.assertIsInstance(got,ValueError); self.assertIn('--approval-unused',str(got))
        self.assertIsInstance(self.accept([self.approval('new\n',1),self.approval('n\n',2,file='b.md')],['work/rules.md: x'])[0],ValueError)

    def test_another_request_and_a_repository_not_here(self):
        other=self.approval('new\n',1); other['details']=other['details'].replace(self.RID,'20260101T000000Z-claude-bbbbbb')
        self.assertEqual(self.accept([other])[0],[]); self.assertEqual(self.accept([])[0],[])
        got,err=self.accept([self.approval('new\n',1,repo='gone')])
        self.assertEqual(got,[]); self.assertIn('確かめられない',err)


class Posting(tb.PickupReleaseCLI):
    """Through the CLI on a pushed owner board."""
    def desk_env(self): return {'CLAUDE_CODE_SESSION_ID':self.LIVE,board.REVIEW_DESK_STATE_ENV:str(self.base/'desk')}
    def marks(self):
        f=self.base/'desk'/f'{self.LIVE}.json'
        return json.loads(f.read_text())['roots'] if f.exists() else {}
    def handover(self):
        h=tb.event('handover',4,agent='claude'); h.update(reply_to=self.rid,handover_role='reviewer',target={'agent':'claude','session_id':ROLE})
        board.post(self.root,h)

    def test_retry_does_not_deliver_an_approval(self):
        n=tb.event('note',5,agent='claude'); n['actor'].update(session_id=ROLE,task='x')
        n['details']=f'{board.EDIT_APPROVAL_HEAD}\nrequest: {self.rid}'
        box=board.outbox_dir(self.root); box.mkdir(parents=True,exist_ok=True)
        (box/(n['event_id']+'.json')).write_text(json.dumps(n))
        p=self.cli('retry','--agent','claude','--session',ROLE,'--policy','ordinary','--project','example','--source',str(self.root),'--event-id',n['event_id'])
        self.assertNotEqual(p.returncode,0); self.assertIn('approve-edit をもう 1 度打つ',p.stderr)
        with board.snapshot(self.root,fresh=True) as snap: self.assertNotIn(n['event_id'],[e['event_id'] for e in board.read(snap)])

    def test_a_reviewing_window_is_marked(self):
        self.handover()
        p=self.cli('pickup','--agent','claude','--session',self.LIVE,'--request',self.rid,env=self.desk_env())
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(self.marks(),{str(self.root.resolve()):[ROLE]})
        before=(self.base/'desk'/f'{self.LIVE}.json').stat().st_mtime_ns
        p=self.cli('revise','--agent','claude','--session',ROLE,'--session-name',self.LIVE[:8]+' (opus)','--policy','ordinary','--project','example',
                   '--source',str(self.root),'--request',self.rid,'--reply-to',tb.event('submit',2)['event_id'],'--summary','直す',env=self.desk_env())
        self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual((self.base/'desk'/f'{self.LIVE}.json').stat().st_mtime_ns,before)   # known already: not rewritten

    def test_other_windows_are_not_marked(self):
        p=self.cli('pickup','--agent','claude','--session',self.LIVE,'--request',self.rid,env=self.desk_env())
        self.assertEqual(p.returncode,0,p.stdout+p.stderr); self.assertEqual(self.marks(),{})   # the reviewer is a native window, not a role
        import argparse
        r,c,sub=tb.chain(); r['actor'].update(task=self.LIVE[:8]+' (opus)')
        h=tb.event('handover',3,agent='claude',reply=r); h.update(target={'agent':'claude','session_id':ROLE},handover_role='reviewer')
        with mock.patch.dict(os.environ,{'CLAUDE_CODE_SESSION_ID':self.LIVE}):
            for cmd in ('pickup','accept'):
                self.assertEqual(board.review_desk_role(argparse.Namespace(command=cmd,request=r['event_id'],session='x'),[r,h,c,sub]),'')  # the requesting window

    def test_the_standing_claim_marks_the_role_and_its_instance(self):
        import argparse
        r=tb.event('request',0); r['details']=board.STANDING_LINE; inst=ROLE+'-0123abcd'
        a=argparse.Namespace(command='claim',request=r['event_id'],session=inst,agent='claude')
        self.assertEqual(board.review_desk_role(a,[r]),inst)
        self.assertEqual(board.review_desk_role(a,[dict(r,details='')]),'')
        with mock.patch.dict(os.environ,self.desk_env()): board.mark_review_desk(a,self.root,inst)
        self.assertEqual(self.marks(),{str(self.root.resolve()):sorted([ROLE,inst])})
        with mock.patch.dict(os.environ,dict(self.desk_env(),CLAUDE_CODE_SESSION_ID='')): board.mark_review_desk(a,self.root,'role-x-y')
        self.assertEqual(self.marks(),{str(self.root.resolve()):sorted([ROLE,inst])})         # no native id: no mark


class Handoff(unittest.TestCase):
    """What a worker is told so that one answer is enough (CONTRACT.md#worker-handoff-text)."""
    def text(self, stage, **kw):
        return board.handoff_text(Path('/fixture/board'),'role-fixture-worker','20260101T000000Z-claude-aaaaaa',None,'opus','xhigh',surface='desktop',stage=stage,**kw)
    def test_the_dry_run_and_the_waiting_words(self):
        for stage in ('implement-ref','other'):
            t=self.text(stage)
            for w in ('--dry-run','one line per file in the submit','「当てるのは答えの後です」','reads that as declining the request'): self.assertIn(w,t,(stage,w))
        self.assertNotIn('--dry-run',self.text('policy'))                          # it changes no protected file
    def test_no_name_in_a_commit_message(self):
        for stage in ('implement-ref','policy','other'): self.assertIn("no person's name in a commit message",self.text(stage))
        self.assertIn("no person's name in a commit message",self.text('other',worktree=True))


# The inherited cases of the two fixture classes run in test_board.py.
for _c,_base in ((Precheck,tb.EditApprovalUnit),(Posting,tb.PickupReleaseCLI)):
    for _n in [n for n in dir(_base) if n.startswith('test_')]:
        if _n not in _c.__dict__: setattr(_c,_n,None)
del _c,_base,_n

if __name__=='__main__': unittest.main()
