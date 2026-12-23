"""Receipt routing tests on an isolated local board, using the standard CLI."""
import json
import unittest
from unittest.mock import patch

import board
import test_decision_requests as fixture


def address(agent, number):
    return {'agent':agent, 'session_id':f'00000000-0000-4000-8000-{number:012x}'}


class RoutineReceipts(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.DecisionRequests()
        self.addCleanup(self.fx.doCleanups)
        self.fx.with_profile = False
        self.fx.setUp()
        self.ops = address('codex', 1)
        self.judge = address('codex', 2)
        self.worker = address('claude', 3)
        self.applicator = address('other', 4)
        self.profile = {'operations':self.ops, 'judgment':self.judge}
        self.publish()

    def publish(self):
        self.cfg = dict(self.fx.config, receipt_profiles={'example':{'normal':self.profile}})
        self.fx.publish_config(self.fx.root, self.cfg)

    def invoke(self, kind, actor, options, *, success=True):
        return self.fx.cli([kind,'--root',str(self.fx.root),'--source',str(self.fx.project),
                            '--project','example','--policy','ordinary','--agent',actor['agent'],
                            '--session',actor['session_id'],*options], success=success)

    def new(self, topic, target=None, extra=(), *, success=True):
        target = target or self.worker
        return self.invoke('request',self.judge,[
            '--thread',topic,'--to',target['agent'],'--to-session',target['session_id'],
            '--summary','Run the routine checks','--acceptance','Record the count',
            '--routine-receipt','normal','--no-launch','--stage-reason','5: fixture',*extra],success=success)

    def move(self, kind, actor, rid, *args, success=True):
        return self.invoke(kind,actor,['--request',rid,'--summary','Checked the fixture',*args],success=success)

    def submit_routine(self):
        req = self.fx.receipt(self.new('routine-work'))
        claim = self.fx.receipt(self.move('claim',self.worker,req))
        sub = self.fx.receipt(self.move('submit',self.worker,req,'--reply-to',claim,'--deliverable','result'))
        return req, claim, sub

    def ask(self, rid, version, target, purpose='judgment', *, digest='a'*64, success=True):
        return self.invoke('request',self.ops,[
            '--to',target['agent'],'--to-session',target['session_id'],
            '--decision-for',rid,version,'interpretation','--decision-purpose',purpose,
            *(['--direction-digest',digest] if purpose != 'judgment' else []),
            '--summary','Which interpretation applies?','--acceptance','One reasoned answer',
            '--stage-reason','5: fixture','--no-launch'],success=success)

    def test_every_prefix_and_terminal_notifications(self):
        rid, claim, sub = self.submit_routine()
        self.move('accept',self.ops,rid,'--reply-to',sub,'--reference','result')
        with board.snapshot(self.fx.root,fresh=True) as root:
            records = [e for e in board.read(root) if e['request_id']==rid]
        self.assertEqual(['request','claim','submit','accept'], [e['kind'] for e in records])
        turns, notified, active_readers = [], [], []
        def queue(session, *args, **kwargs):
            notified.append(session)
            return 'fixture notification'
        def reach(agent, session, events):
            notified.append(session)
            return 'fixture address'
        with patch.object(board,'codex_queue_note',side_effect=queue), patch.object(board,'live_address',side_effect=reach):
            for index, item in enumerate(records):
                prefix = records[:index+1]
                state = board.reduce_workflow(prefix,board.view.now_utc())
                self.assertFalse(state['errors'])
                self.assertEqual(self.ops, state['reviewer'])
                threads = {('example','routine-work'):{'workflow':state,'events':prefix}}
                turns.extend(board.session_turns(threads,self.judge,self.cfg))
                count = len(notified)
                who = (item['actor']['agent'], item['actor']['session_id'])
                hint = board.counterpart_note(who,item,records[:index],root=self.fx.root)
                if hint:
                    self.assertEqual(count + 1, len(notified))
                    address = {a['session_id']:a for a in (self.ops,self.worker,self.judge)}[notified[-1]]
                    # A disposable reader process stands in for the product, not a real model turn.
                    self.invoke('inbox', address, ['--sync','--json'])
                    active_readers.append(address['session_id'])
        self.assertEqual([], turns)
        self.assertEqual(notified, active_readers)
        self.assertNotIn(self.judge['session_id'], active_readers)
        self.assertNotIn(self.judge['session_id'], notified)
        self.assertIn(self.ops['session_id'], notified)
        self.assertIn(self.worker['session_id'], notified)

    def test_no_self_review_or_silent_rerouting(self):
        for name, target, extra, message in [
            ('same-windows',self.ops,(),'cannot be the reviewer'),
            ('technical-work',self.judge,(),'cannot be the reviewer'),
            ('unknown-role',{'agent':'other','session_id':'role-unbound'},(),'no verified native'),
            ('wrong-reviewer',self.worker,('--reviewer',self.judge['session_id']),'explicit reviewer'),
        ]:
            with self.subTest(name=name):
                result = self.new(name,target,extra,success=False)
                self.assertTrue(message in result.stderr or 'sessions must differ' in result.stderr,result.stderr)
        raw = self.invoke('request',self.judge,['--thread','unclassified','--to','claude',
            '--to-session',self.worker['session_id'],'--summary','Unclassified',
            '--acceptance','one receipt','--no-launch'],success=False)
        self.assertIn('select a routine receipt',raw.stderr)
        self.assertEqual(3,len(self.fx.remote_events()))

    def test_decision_is_separate_and_parent_waits_for_answer(self):
        rid, claim, sub = self.submit_routine()
        self.assertIn('wrong registered judgment', self.ask(rid,sub,self.worker,success=False).stderr)
        job = self.fx.receipt(self.ask(rid,sub,self.judge))
        self.assertEqual(job,self.fx.receipt(self.ask(rid,sub,self.judge),'joined'))
        hold = self.move('accept',self.ops,rid,'--reply-to',sub,'--reference','result',success=False)
        self.assertIn('waiting for decision '+job,hold.stderr)
        task = self.fx.receipt(self.move('claim',self.judge,job))
        answer = self.fx.receipt(self.move('submit',self.judge,job,'--reply-to',task,'--deliverable','verdict'))
        self.move('accept',self.ops,job,'--reply-to',answer,'--reference','verdict')
        self.move('accept',self.ops,rid,'--reply-to',sub,'--reference',answer)
        records = self.fx.remote_events()
        self.assertEqual(1,sum(e['kind']=='accept' and e['request_id']==rid for e in records))
        self.assertEqual(1,sum(e['kind']=='accept' and e['request_id']==job for e in records))

    def check_direction(self, purpose):
        assignment = self.fx.receipt(self.new('application-assignment',self.applicator))
        rid, _, sub = self.submit_routine()
        self.assertIn('no matching case',self.ask(rid,sub,self.applicator,purpose,success=False).stderr)
        self.profile['directions']=[{'parent':rid,'submission':sub,'question':'interpretation',
            'purpose':purpose,'target':self.applicator,'assignment':assignment,'scope_digest':'a'*64}]
        self.publish()
        self.assertIn('active assignment',self.ask(rid,sub,self.applicator,purpose,success=False).stderr)
        self.move('claim',self.applicator,assignment)
        self.assertIn('no matching case',self.ask(rid,sub,self.worker,purpose,success=False).stderr)
        self.assertIn('no matching case',self.ask(rid,sub,self.applicator,purpose,digest='b'*64,success=False).stderr)
        job = self.fx.receipt(self.ask(rid,sub,self.applicator,purpose))
        self.assertEqual(job,self.fx.receipt(self.ask(rid,sub,self.applicator,purpose),'joined'))
        self.assertNotIn('accept',[e['kind'] for e in self.fx.remote_events() if e['request_id']==job])
        self.assertEqual([self.applicator],[e['assignee'] for e in self.fx.remote_events() if e['event_id']==job])
        bad_transfer = self.move('handover',self.ops,job,'--reply-to',job,'--role','assignee',
                                 '--to',self.worker['agent'],'--to-session',self.worker['session_id'],success=False)
        self.assertIn('no matching case', bad_transfer.stderr)
        self.move('abandoned',self.ops,assignment)
        refused = self.move('claim',self.applicator,job,success=False)
        self.assertIn('active assignment',refused.stderr)

    def test_owner_question_only_reaches_the_bound_applicator(self):
        self.check_direction('owner')

    def test_explicit_direction_scoped_to_one_case(self):
        self.check_direction('explicit')

    def test_handover_preserves_the_submitted_version(self):
        rid, claim, sub = self.submit_routine()
        new_ops = address('other',5)
        args = ['--reply-to',rid,'--role','reviewer','--to','other','--to-session',new_ops['session_id']]
        self.assertIn('registered operations',self.move('handover',self.ops,rid,*args,success=False).stderr)
        self.profile['operations'] = new_ops
        self.publish()
        self.move('handover',self.ops,rid,*args)
        result = self.invoke('show',new_ops,['--request',rid,'--sync','--json'])
        row = json.loads(result.stdout)
        self.assertEqual('submitted',row['status'])
        self.assertEqual(sub,row['submission']['event_id'])
        self.assertEqual(new_ops,row['reviewer'])
        self.move('accept',new_ops,rid,'--reply-to',sub,'--reference','result')

    def test_third_product_uses_the_same_route(self):
        self.profile['judgment'] = address('other',9)
        self.publish()
        rid, _, sub = self.submit_routine()
        job = self.fx.receipt(self.ask(rid,sub,self.profile['judgment']))
        self.assertEqual(job,self.fx.receipt(self.ask(rid,sub,self.profile['judgment']),'joined'))
        self.assertEqual(self.profile['judgment'],next(x for x in self.fx.remote_events() if x['event_id']==job)['assignee'])

    def test_legacy_pending_request_keeps_its_reviewer_after_enable(self):
        r = self.fx.parent
        before = self.invoke('show',self.ops,['--request',r['event_id'],'--sync','--json'])
        row = json.loads(before.stdout)
        self.assertEqual('submitted',row['status'])
        self.assertEqual(r['actor']['session_id'],row['reviewer']['session_id'])
        self.assertEqual(self.fx.submission['event_id'],row['submission']['event_id'])

    def test_existing_submission_migrates_once_with_its_original_claim(self):
        self.fx.publish_config(self.fx.root,self.fx.config)
        req = self.fx.receipt(self.invoke('request',self.judge,['--thread','old-submission',
            '--to',self.worker['agent'],'--to-session',self.worker['session_id'],'--summary','Old job',
            '--acceptance','Return one result','--no-launch']))
        claim = self.fx.receipt(self.move('claim',self.worker,req))
        sub = self.fx.receipt(self.move('submit',self.worker,req,'--reply-to',claim,'--deliverable','result'))
        self.publish()
        transfer = self.fx.receipt(self.move('handover',self.judge,req,'--role','reviewer',
            '--to',self.ops['agent'],'--to-session',self.ops['session_id'],'--routine-receipt','normal'))
        with board.snapshot(self.fx.root,fresh=True) as root:
            history = [e for e in board.read(root) if e.get('request_id')==req]
        result = board.reduce_workflow(history,board.view.now_utc())
        self.assertEqual('normal',result['receipt_profile'])
        self.assertEqual(self.ops,result['waiting_on'])
        self.assertEqual((claim,sub,transfer),(result['claim']['event_id'],result['submission']['event_id'],history[-1]['event_id']))
        self.move('accept',self.ops,req,'--reply-to',sub,'--reference','result')
        final = next(e for e in self.fx.remote_events() if e['kind']=='accept' and e['request_id']==req)
        with patch.object(board,'codex_queue_note') as queue:
            self.assertIsNone(board.counterpart_note((self.ops['agent'],self.ops['session_id']),final,history,root=self.fx.root))
            queue.assert_not_called()

    def test_parent_accept_losing_a_push_race_preserves_the_open_decision(self):
        rid, _, sub = self.submit_routine()
        preview = self.move('accept',self.ops,rid,'--reply-to',sub,'--reference','result','--preview')
        draft, _ = json.JSONDecoder().raw_decode(preview.stdout[preview.stdout.index('{'):])
        winners = []
        def decision_first(attempt):
            if not winners:
                winners.append(self.fx.receipt(self.ask(rid,sub,self.judge)))
        with self.assertRaisesRegex(ValueError, 'waiting for decision'):
            board.post(self.fx.root,draft,before_push=decision_first)
        self.assertEqual(1,len(winners))
        self.assertFalse(any(e['kind']=='accept' and e['request_id']==rid for e in self.fx.remote_events()))

    def test_stale_question_never_starts_work_on_new_version(self):
        rid, _, sub = self.submit_routine()
        child = self.fx.receipt(self.ask(rid,sub,self.judge))
        self.move('revise',self.ops,rid,'--reply-to',sub,'--reference','correction')
        refused = self.move('claim',self.judge,child,success=False)
        self.assertIn('superseded parent submission', refused.stderr)


if __name__ == '__main__':
    unittest.main()
