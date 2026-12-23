"""New work must not go to a retired window just because two products share a desk name."""
import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

import board
import board_review_routes as routes
import test_board as fixtures
from test_board import event


ROLE='role-example-reviewer'
OLD,ORIGIN,DESK,WORKER,RECEIVER = [f'{n:08x}-1111-4222-8333-00000000000{n}' for n in range(1,6)]
NOW=dt.datetime.now(dt.timezone.utc)
OWNER={'audience':'owner'}


def seat(product, origin, holder, *, finished):
    topic='2026-01-01-reviewer-standing-'+product
    base=0 if finished else 10
    def make(kind, n, sid, **fields):
        e=event(kind,base+n,agent=product,thread=topic)
        e['actor'].update(session_id=sid,task=holder if sid==ROLE else sid,instance=product+'@fixture')
        e['created_at']=board.view.iso_z(NOW-dt.timedelta(minutes=5)+dt.timedelta(seconds=base+n))
        e.update(fields)
        return e
    r=make('request',1,origin,assignee={'agent':product,'session_id':ROLE})
    r['request_id']=r['event_id']
    c=make('claim',2,ROLE,request_id=r['event_id'],lease_until=board.view.iso_z(NOW+dt.timedelta(hours=1)))
    if not finished:
        c['actor']['task']=holder[:8]+' (fixture)'
        offer=make('note',3,origin,request_id=r['event_id'],reply_to=c['event_id'],
                   references=[routes.BIND_OFFER,holder])
        receipt=make('note',4,holder,request_id=r['event_id'],reply_to=c['event_id'],
                     references=[routes.BIND_RECEIPT,holder,offer['event_id']])
        return [r,c,offer,receipt]
    s=make('submit',3,ROLE,request_id=r['event_id'],reply_to=c['event_id'])
    a=make('accept',4,origin,request_id=r['event_id'],reply_to=s['event_id'])
    return [r,c,s,a]


class Retirement(unittest.TestCase):
    def setUp(self):
        self.history=seat('codex',RECEIVER,OLD,finished=True)+seat('claude',ORIGIN,DESK,finished=False)
        self.req=event('request',25,agent='claude')
        self.req.update(request_id=self.req['event_id'],assignee={'agent':'claude','session_id':WORKER},
                        details='review-separate: yes',created_at=board.view.iso_z(NOW))
        self.req['actor'].update(session_id=ORIGIN,task=ORIGIN,instance='claude@fixture')
        self.target={'agent':'claude','session_id':ROLE}

    def resolve(self):
        return routes.new_review_receiver(OWNER,self.history,self.req,self.target,NOW,explicit=False)

    def test_unique_current_desk_becomes_product_and_native_on_this_ticket_only(self):
        receiver,binding=self.resolve()
        self.assertEqual(receiver,{'agent':'claude','session_id':DESK})
        self.assertEqual(binding,[routes.STANDING_RECEIVER,ROLE,self.history[-3]['event_id'],self.history[-1]['event_id']])
        h=dict(self.req,kind='handover',handover_role='reviewer',target=receiver,references=binding)
        routes.validate_receiver_handover(OWNER,self.history,[self.req],h,NOW)
        with patch.dict(self.history[-3],event_id='different-claim-generation'):
            with self.assertRaises(ValueError):
                routes.validate_receiver_handover(OWNER,self.history,[self.req],h,NOW)
        self.history[-3]['lease_until']=board.view.iso_z(NOW-dt.timedelta(seconds=1))
        with self.assertRaises(ValueError):routes.validate_receiver_handover(OWNER,self.history,[self.req],h,NOW)

    def test_unknown_or_same_actual_reviewer_requires_distinct_native(self):
        self.req['assignee']['session_id']=DESK
        with self.assertRaisesRegex(ValueError,'distinct authorized'):self.resolve()
        self.req['assignee']['session_id']=WORKER
        self.history[-3]['actor']['task']='workflow'
        with self.assertRaisesRegex(ValueError,'distinct authorized'):self.resolve()

    def test_only_new_same_project_host_and_separate_review_are_affected(self):
        for field,change in [('project',{'key':'another'}),('created_at','2020-01-01T00:00:00Z'),
                             ('details',''),('actor',dict(self.req['actor'],instance='claude@elsewhere'))]:
            with self.subTest(field=field),patch.dict(self.req,{field:change}):
                self.assertEqual(self.resolve(),(self.target,[]))
        direct={'agent':'codex','session_id':OLD}
        self.assertEqual(routes.new_review_receiver(OWNER,self.history,self.req,direct,NOW,explicit=True),(direct,[]))
        with self.assertRaises(ValueError):
            routes.validate_receiver_handover(OWNER,self.history,[self.req],
                dict(self.req,kind='handover',handover_role='reviewer',target=self.target),NOW)

    def test_publication_and_preview_use_the_same_receiver_and_do_not_launch(self):
        fixture=fixtures.Transport();fixture.setUp();self.addCleanup(fixture.tearDown)
        source=fixture.base/'example'
        subprocess.run(['git','init','-q',str(source)],check=True)
        for e in self.history:
            folder=fixture.root/'events'/'example'/e['thread_id']
            folder.mkdir(parents=True,exist_ok=True)
            (folder/(e['event_id'].split('-')[0]+'--'+e['event_id']+'.json')).write_text(json.dumps(e))
        board.run(fixture.root,'add','events');board.run(fixture.root,'commit','-qm','Historical desks')
        board.run(fixture.root,'push','-q','origin','main')
        env=dict(os.environ,AGENT_BOARD_DEFAULT_REVIEWER=ROLE,AGENT_BOARD_REVIEWER_SEPARATE='1',
                 AGENT_BOARD_REQUEST_DESK='0',GIT_ALLOW_PROTOCOL='file',PYTHONDONTWRITEBYTECODE='1')
        command=[sys.executable,'-B',str(board.ENGINE/'board.py'),'request','--root',str(fixture.root),
                 '--agent','claude','--instance','claude@fixture','--session',ORIGIN,'--policy','ordinary',
                 '--project','example','--source',str(source),'--thread','2026-01-01-next-review','--to','claude','--to-session',DESK,
                 '--no-launch','--summary','Check the revised work','--acceptance','Report the independent result']
        def cli(*extra):
            return subprocess.run([*command,*extra],env=env,capture_output=True,text=True)
        def tip():
            return board.run(fixture.root,'ls-remote','origin','refs/heads/main').stdout
        before=tip()
        outbox=board.outbox_dir(fixture.root)
        initial_files=set(outbox.glob('*'))
        for args in [(),('--preview',),('--reviewer',DESK,'--reviewer-agent','claude')]:
            refused=cli(*args)
            self.assertNotEqual(refused.returncode,0)
            self.assertIn('distinct',refused.stderr)
            self.assertEqual(tip(),before)
            self.assertEqual(set(outbox.glob('*')),initial_files)
        explicit=('--reviewer',RECEIVER,'--reviewer-agent','codex')
        preview=cli(*explicit,'--preview')
        self.assertEqual(preview.returncode,0,preview.stderr)
        self.assertIn('codex/'+RECEIVER,preview.stderr)
        posted=cli(*explicit)
        self.assertEqual(posted.returncode,0,posted.stderr)
        with board.snapshot(fixture.root,fresh=True) as snapshot:
            events=[e for e in board.read(snapshot) if e['thread_id']=='2026-01-01-next-review']
        self.assertEqual([e['kind'] for e in events],['request','handover'])
        self.assertEqual(events[-1]['target'],{'agent':'codex','session_id':RECEIVER})
        self.assertEqual(events[0]['assignee'],{'agent':'claude','session_id':DESK})
        command[command.index('--thread')+1]='2026-01-02-next-review'
        command[command.index('--to-session')+1]=WORKER
        automatic=cli()
        self.assertEqual(automatic.returncode,0,automatic.stderr)
        with board.snapshot(fixture.root,fresh=True) as snapshot:
            events=[e for e in board.read(snapshot) if e['thread_id']=='2026-01-02-next-review']
        self.assertEqual([e['kind'] for e in events],['request','handover'])
        self.assertEqual(events[-1]['target'],{'agent':'claude','session_id':DESK})
        self.assertEqual(events[-1]['references'],[routes.STANDING_RECEIVER,ROLE,self.history[-3]['event_id'],
                                                  self.history[-1]['event_id']])
        command[command.index('--thread')+1]='2026-01-03-interrupted-review'
        hook=fixture.remote/'hooks'/'pre-receive'
        previous=tip().decode().split()[0]
        hook.write_text("#!/bin/sh\nread prior next ref\ntest \"$prior\" = '"+previous+"'\n")
        hook.chmod(0o700)
        interrupted=cli(*explicit)
        self.assertNotEqual(interrupted.returncode,0)
        self.assertIn('is unconfirmed',interrupted.stderr)
        with board.snapshot(fixture.root,fresh=True) as snapshot:
            partial=[e for e in board.read(snapshot) if e['thread_id']=='2026-01-03-interrupted-review']
        self.assertEqual([e['kind'] for e in partial],['request'])
        job=partial[0]['event_id']
        self.assertIn(job,interrupted.stderr)
        hook.unlink()
        recovery=subprocess.run([sys.executable,'-B',str(board.ENGINE/'board.py'),'handover','--root',str(fixture.root),
                     '--agent','claude','--instance','claude@fixture','--session',ORIGIN,'--policy','ordinary',
                     '--source',str(source),'--project','example','--role','reviewer','--request',job,'--reply-to',job,
                     '--to','codex','--to-session',RECEIVER,'--summary','Complete the confirmed reviewer handover'],
                     env=env,capture_output=True,text=True)
        self.assertEqual(recovery.returncode,0,recovery.stderr)
        with board.snapshot(fixture.root,fresh=True) as snapshot:
            recovered=[e for e in board.read(snapshot) if e['thread_id']=='2026-01-03-interrupted-review']
        self.assertEqual([e['kind'] for e in recovered],['request','handover'])
        self.assertEqual(recovered[-1]['target'],{'agent':'codex','session_id':RECEIVER})

    # ---- the four boundaries found by the independent review of the first candidate

    def closed_old(self, answer):
        return lambda product, window: answer if (product, window) == ('codex', OLD) else None

    def test_closed_retired_window_returns_its_role_to_ordinary_use(self):
        """A retired window that its machine reads as closed (archived) has no closure left that a new duty could hold up."""
        handover=dict(self.req,kind='handover',handover_role='reviewer',target=self.target)
        closed=self.closed_old(True)
        self.assertFalse(routes.retired_alias(self.history,self.req,self.target,NOW,closed=closed))
        self.assertEqual(routes.new_review_receiver(OWNER,self.history,self.req,self.target,NOW,explicit=False,closed=closed),
                         (self.target,[]))
        self.assertEqual(routes.new_review_receiver(OWNER,self.history,self.req,self.target,NOW,explicit=True,closed=closed),
                         (self.target,[]))
        routes.validate_receiver_handover(OWNER,self.history,[self.req],handover,NOW,closed=closed)
        for answer in (False,None):   # still open, or unreadable: the role stays retired
            with self.subTest(answer=answer):
                closed=self.closed_old(answer)
                self.assertTrue(routes.retired_alias(self.history,self.req,self.target,NOW,closed=closed))
                with self.assertRaisesRegex(ValueError,'retired shared reviewer'):
                    routes.validate_receiver_handover(OWNER,self.history,[self.req],handover,NOW,closed=closed)
        other=lambda product, window: True if window != OLD else None   # closing some other window changes nothing
        self.assertTrue(routes.retired_alias(self.history,self.req,self.target,NOW,closed=other))

    def test_event_order_does_not_change_the_answer(self):
        """The seats are read in time order whatever order the caller passes the events in."""
        expected=self.resolve()
        import random
        shuffled=list(self.history); random.Random(7).shuffle(shuffled)
        for name,order in (('reversed',list(reversed(self.history))),('shuffled',shuffled)):
            with self.subTest(order=name):
                self.assertTrue(routes.retired_alias(order,self.req,self.target,NOW))
                self.assertEqual(routes.new_review_receiver(OWNER,order,self.req,self.target,NOW,explicit=False),expected)
                h=dict(self.req,kind='handover',handover_role='reviewer',target=self.target)
                with self.assertRaisesRegex(ValueError,'retired shared reviewer'):
                    routes.validate_receiver_handover(OWNER,order,[self.req],h,NOW)

    def cli_board(self, history, extra_env=None):
        fixture=fixtures.Transport();fixture.setUp();self.addCleanup(fixture.tearDown)
        source=fixture.base/'example'
        subprocess.run(['git','init','-q',str(source)],check=True)
        for e in history:
            folder=fixture.root/'events'/'example'/e['thread_id']
            folder.mkdir(parents=True,exist_ok=True)
            (folder/(e['event_id'].split('-')[0]+'--'+e['event_id']+'.json')).write_text(json.dumps(e))
        if history:
            board.run(fixture.root,'add','events');board.run(fixture.root,'commit','-qm','Historical desks')
            board.run(fixture.root,'push','-q','origin','main')
        env={k:v for k,v in os.environ.items() if not k.startswith('AGENT_BOARD_') or k=='AGENT_BOARD_CACHE_DIR'}   # never the user's ~/.cache
        env.update(AGENT_BOARD_REVIEWER_SEPARATE='1',AGENT_BOARD_REQUEST_DESK='0',GIT_ALLOW_PROTOCOL='file',
                   PYTHONDONTWRITEBYTECODE='1',**(extra_env or {}))
        command=[sys.executable,'-B',str(board.ENGINE/'board.py'),'request','--root',str(fixture.root),
                 '--agent','claude','--instance','claude@fixture','--policy','ordinary',
                 '--project','example','--source',str(source),'--to','claude','--to-session',WORKER,
                 '--no-launch','--summary','Check the revised work','--acceptance','Report the independent result']
        def cli(*extra, session=ORIGIN):
            return subprocess.run([*command,'--session',session,*extra],env=env,capture_output=True,text=True)
        def count():
            return (board.run(fixture.root,'ls-remote','origin','refs/heads/main').stdout,
                    sorted(p.name for p in board.outbox_dir(fixture.root).glob('*')))
        def posted(thread):
            with board.snapshot(fixture.root,fresh=True) as snapshot:
                return [e for e in board.read(snapshot) if e['thread_id']==thread]
        return cli,count,posted

    def test_separate_review_never_lands_with_its_own_requester(self):
        """A request marked review-separate is refused before anything is posted when its submission would come back to
        the requesting window: --reviewer with the requester's own ID (alone), no reviewer at all, or the requester's full
        native ID while it posts under a role id. Another window is accepted as the reviewer."""
        cli,count,posted=self.cli_board([])
        before=count()
        cases=[('own id by --reviewer alone',('--thread','2026-01-04-a','--reviewer',ORIGIN),ORIGIN),
               ('own id by --reviewer, preview',('--thread','2026-01-04-b','--reviewer',ORIGIN,'--preview'),ORIGIN),
               ('no reviewer at all',('--thread','2026-01-04-c'),ORIGIN),
               ('own native under a role id',('--thread','2026-01-04-d','--reviewer',ORIGIN,
                                              '--session-name',ORIGIN[:8]+' (fixture)'),'role-example-conductor')]
        for name,args,session in cases:
            with self.subTest(case=name):
                refused=cli(*args,session=session)
                self.assertNotEqual(refused.returncode,0,refused.stdout)
                self.assertIn('a separate reviewer is required',refused.stderr)
                self.assertEqual(count(),before)
        ok=cli('--thread','2026-01-04-e','--reviewer',RECEIVER)
        self.assertEqual(ok.returncode,0,ok.stderr)
        events=posted('2026-01-04-e')
        self.assertEqual([e['kind'] for e in events],['request','handover'])
        self.assertEqual(events[-1]['target'],{'agent':'claude','session_id':RECEIVER})
        self.assertIn('review-separate: yes',events[0]['details'].splitlines())

    @unittest.skipUnless(board._codex_threads_ok(),'needs claude-config scripts/lib/codex_threads.py beside this engine')
    def test_archived_retired_window_lets_the_default_role_through_from_the_cli(self):
        """The CLI reads the retired window's closed state from this machine's Codex state database (CODEX_HOME):
        archived = the shared role receives as before; still open = the verified current desk, and with no binding
        record refused with nothing posted."""
        import sqlite3, tempfile
        home=tempfile.TemporaryDirectory(); self.addCleanup(home.cleanup)
        database=os.path.join(home.name,'state_5.sqlite')
        with sqlite3.connect(database) as con:
            con.execute('CREATE TABLE threads (id TEXT, cwd TEXT, source TEXT, updated_at INTEGER, archived INTEGER)')
            con.execute('INSERT INTO threads VALUES (?,?,?,?,?)',(OLD,'/tmp','appServer',0,0))
        cli,count,posted=self.cli_board(self.history,{'CODEX_HOME':home.name,'CODEX_SQLITE_HOME':home.name,
                                                      'AGENT_BOARD_DEFAULT_REVIEWER':ROLE})
        pinned=cli('--thread','2026-01-05-open')
        self.assertEqual(pinned.returncode,0,pinned.stderr)
        self.assertEqual(posted('2026-01-05-open')[-1]['target'],{'agent':'claude','session_id':DESK})
        unbound=[e for e in self.history if (e.get('references') or [''])[0]!=routes.BIND_RECEIPT]
        cli2,count2,posted2=self.cli_board(unbound,{'CODEX_HOME':home.name,'CODEX_SQLITE_HOME':home.name,
                                              'AGENT_BOARD_DEFAULT_REVIEWER':ROLE})
        before=count2()
        refused=cli2('--thread','2026-01-05-unbound')
        self.assertNotEqual(refused.returncode,0)
        self.assertIn('retired shared reviewer',refused.stderr)
        self.assertEqual(count2(),before)
        with sqlite3.connect(database) as con:
            con.execute('UPDATE threads SET archived=1 WHERE id=?',(OLD,))
        for run,seen,label in ((cli2,posted2,'unbound'),(cli,posted,'bound')):   # unbound = the board as it is today
            with self.subTest(board=label):
                through=run('--thread','2026-01-05-closed')
                self.assertEqual(through.returncode,0,through.stderr)
                events=seen('2026-01-05-closed')
                self.assertEqual([e['kind'] for e in events],['request','handover'])
                self.assertEqual(events[-1]['target'],{'agent':'claude','session_id':ROLE})
                self.assertEqual(events[-1].get('references') or [],[])


class ClosedWindowReader(unittest.TestCase):
    """board.retired_window_closed reads only this machine's own Codex record and says None when it cannot tell."""
    def test_reader_answers(self):
        rows={'archived':[{'id':OLD,'archived':1}],'open':[{'id':OLD,'archived':0}],'missing':[],
              'other':[{'id':RECEIVER,'archived':1}],'no column':[{'id':OLD}]}
        for name,result in (('archived',True),('open',False),('missing',None),('other',None),('no column',None)):
            with self.subTest(case=name):
                fake=type('T',(),{'thread_rows':staticmethod(lambda ids,r=rows[name]:r)})
                with patch.object(board,'_codex_threads',return_value=fake):
                    self.assertIs(board.retired_window_closed('codex',OLD),result)
        with patch.object(board,'_codex_threads',side_effect=OSError('absent')):
            self.assertIsNone(board.retired_window_closed('codex',OLD))
        self.assertIsNone(board.retired_window_closed('claude',DESK))
        self.assertIsNone(board.retired_window_closed('codex','role-example-reviewer'))

if __name__=='__main__':
    unittest.main()
