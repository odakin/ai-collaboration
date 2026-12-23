"""Turning off new referrals must leave previously published work drainable."""
import copy
import json
import unittest
from unittest.mock import patch

import board
import test_decision_requests as decisions
import test_routine_receipts as routine


class DecisionDrain(unittest.TestCase):
    transport = 'fetch'

    def setUp(self):
        self.r = routine.RoutineReceipts()
        self.addCleanup(self.r.doCleanups)
        with patch.object(decisions.DecisionRequests, 'transport', self.transport):
            self.r.setUp()
        self.fx = self.r.fx
        self.rid, _, self.sub = self.r.submit_routine()
        self.disabled = copy.deepcopy(self.r.cfg)
        self.disabled['decision_requests'] = False

    def disable(self):
        self.fx.publish_config(self.fx.root, self.disabled)

    def different_request_args(self):
        return ['--to',self.r.judge['agent'],'--to-session',self.r.judge['session_id'],
                '--decision-for',self.rid,self.sub,'different-question','--summary','Another question',
                '--acceptance','Return a decision','--no-launch','--stage-reason','5: fixture']

    def decision(self):
        return self.fx.receipt(self.r.ask(self.rid,self.sub,self.r.judge))

    def assert_no_publication(self, text, call):
        before = self.fx.remote_events()
        result = call()
        self.assertIn(text,result.stderr)
        self.assertEqual(before,self.fx.remote_events())

    def test_existing_child_and_parent_finish_after_disable(self):
        child = self.decision()
        self.disable()
        claim = self.fx.receipt(self.r.move('claim',self.r.judge,child))
        answer = self.fx.receipt(self.r.move('submit',self.r.judge,child,'--reply-to',claim,'--deliverable','answer'))
        self.assert_no_publication('waiting for decision',lambda:self.r.move(
            'accept',self.r.ops,self.rid,'--reply-to',self.sub,'--reference','answer',success=False))
        self.r.move('accept',self.r.ops,child,'--reply-to',answer,'--reference','answer')
        self.r.move('accept',self.r.ops,self.rid,'--reply-to',self.sub,'--reference',answer)
        events = self.fx.remote_events()
        for rid in (self.rid,child):
            self.assertEqual(1,sum(e['request_id']==rid and e['kind']=='accept' for e in events))

    def test_no_new_or_queued_request_but_replay_joins_without_notification(self):
        child = self.decision()
        args = self.different_request_args()
        preview = self.r.invoke('request',self.r.ops,[*args,'--preview']).stdout
        disconnected = json.JSONDecoder().raw_decode(preview[preview.index('{'):])[0]
        self.disable()
        before = self.fx.remote_events()
        self.assertIn('not enabled', self.r.invoke('request',self.r.ops,args,success=False).stderr)
        with self.assertRaisesRegex(ValueError,'not enabled'):
            board.post(self.fx.peer,disconnected)
        self.assertIn('not enabled',self.r.new('different-routine',success=False).stderr)
        joined = self.r.ask(self.rid,self.sub,self.r.judge)
        self.assertEqual(child,self.fx.receipt(joined,'joined'))
        self.assertFalse(any(line.startswith(('posted ','→ ')) for line in joined.stdout.splitlines()))
        self.assertEqual(before,self.fx.remote_events())

    def test_handover_and_independence_survive_disable(self):
        child = self.decision()
        new_judge = routine.address('other',31)
        new_ops = routine.address('other',32)
        profile = self.disabled['receipt_profiles']['example']['normal']
        self.disable()
        transfer = ['--reply-to',child,'--role','assignee','--to',new_judge['agent'],
                    '--to-session',new_judge['session_id']]
        self.assert_no_publication('wrong registered judgment',lambda:self.r.move(
            'handover',self.r.ops,child,*transfer,success=False))
        profile['judgment'] = new_judge
        self.fx.publish_config(self.fx.root,self.disabled)
        self.r.move('handover',self.r.ops,child,*transfer)
        self.assert_no_publication('only addressed session',lambda:self.r.move(
            'claim',self.r.judge,child,success=False))
        claim = self.fx.receipt(self.r.move('claim',new_judge,child))
        answer = self.fx.receipt(self.r.move('submit',new_judge,child,'--reply-to',claim,'--deliverable','answer'))
        profile['operations'] = new_ops
        self.fx.publish_config(self.fx.root,self.disabled)
        for task in (self.rid,child):
            self.r.move('handover',self.r.ops,task,'--reply-to',task,'--role','reviewer',
                        '--to',new_ops['agent'],'--to-session',new_ops['session_id'])
        self.assert_no_publication('only designated reviewer',lambda:self.r.move(
            'accept',self.r.ops,child,'--reply-to',answer,'--reference','answer',success=False))
        self.r.move('accept',new_ops,child,'--reply-to',answer,'--reference','answer')
        self.r.move('accept',new_ops,self.rid,'--reply-to',self.sub,'--reference',answer)

    def test_source_revision_blocks_an_existing_claim_and_late_answer(self):
        child = self.decision()
        self.disable()
        claim = self.fx.receipt(self.r.move('claim',self.r.judge,child))
        self.r.move('revise',self.r.ops,self.rid,'--reply-to',self.sub,'--reference','updated version')
        self.assert_no_publication('superseded',lambda:self.r.move(
            'submit',self.r.judge,child,'--reply-to',claim,'--deliverable','late',success=False))

    def test_superseded_version_cannot_receive_a_previously_submitted_child(self):
        child = self.decision()
        claim = self.fx.receipt(self.r.move('claim',self.r.judge,child))
        answer = self.fx.receipt(self.r.move('submit',self.r.judge,child,'--reply-to',claim,'--deliverable','answer'))
        self.disable()
        self.r.move('revise',self.r.ops,self.rid,'--reply-to',self.sub,'--reference','updated version')
        self.assert_no_publication('superseded',lambda:self.r.move(
            'accept',self.r.ops,child,'--reply-to',answer,'--reference','answer',success=False))

    def owner_decision(self):
        assignment = self.fx.receipt(self.r.new('applying-window',self.r.applicator))
        self.r.move('claim',self.r.applicator,assignment)
        direction = {'parent':self.rid,'submission':self.sub,'question':'interpretation',
                     'purpose':'owner','target':self.r.applicator,'assignment':assignment,'scope_digest':'a'*64}
        self.r.profile['directions'] = [direction]
        self.r.publish()
        child = self.fx.receipt(self.r.ask(self.rid,self.sub,self.r.applicator,'owner'))
        self.disabled['receipt_profiles']['example']['normal']['directions'] = [direction]
        self.disable()
        return child

    def test_owner_referral_drains_with_its_original_scope(self):
        child = self.owner_decision()
        claim = self.fx.receipt(self.r.move('claim',self.r.applicator,child))
        answer = self.fx.receipt(self.r.move('submit',self.r.applicator,child,'--reply-to',claim,'--deliverable','report'))
        self.r.move('accept',self.r.ops,child,'--reply-to',answer,'--reference','report')
        self.r.move('accept',self.r.ops,self.rid,'--reply-to',self.sub,'--reference',answer)
        self.assertFalse(any(e.get('details','').startswith('edit-approval:') for e in self.fx.remote_events()))

    def test_retained_direction_is_required_even_after_claim(self):
        child = self.owner_decision()
        claim = self.fx.receipt(self.r.move('claim',self.r.applicator,child))
        del self.disabled['receipt_profiles']['example']['normal']['directions']
        self.fx.publish_config(self.fx.root,self.disabled)
        self.assert_no_publication('no matching case',lambda:self.r.move(
            'submit',self.r.applicator,child,'--reply-to',claim,'--deliverable','outcome',success=False))
        self.assertFalse(any(e['request_id']==child and e['kind']=='accept' for e in self.fx.remote_events()))


class DecisionDrainClone(DecisionDrain):
    transport = 'clone'


if __name__ == '__main__':
    unittest.main()
