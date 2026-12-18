"""Exercise the public wrap readiness entry with two distinct, independently accepted handoffs."""
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board
import board_wrap_settlement as settlement
from test_board import event as template

OLD, NEW, PARENT, DESK = [f'0000000{i}-1111-4222-8333-00000000000{i}' for i in range(1,5)]
ROLE = 'role-example-old-worker'
NOW = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=2)

def addr(person):
    return dict(agent='codex', session_id=person)

class Cases(unittest.TestCase):
    def setUp(self):
        self.history = {}
        self.counter = 1
        self.work = self.request('probe', OLD, ROLE)
        c = self.claim(self.work, ROLE, OLD)
        self.offer = self.add('submit', self.work, ROLE, reply_to=c['event_id'], deliverables=['out'])
        self.transfer = self.request('transfer', PARENT, NEW, [self.work['event_id']])
        h = self.add('handover', self.work, OLD, handover_role='reviewer',
                     target=addr(NEW), reply_to=self.work['event_id'], references=[self.transfer['event_id']])
        tc = self.claim(self.transfer, NEW, NEW)
        ts = self.add('submit', self.transfer, NEW, reply_to=tc['event_id'], deliverables=['report'],references=[h['event_id']])
        self.ta = self.add('accept', self.transfer, PARENT, reply_to=ts['event_id'],references=[h['event_id']])
        self.original = self.request('residual', PARENT, OLD,[h['event_id']])
        self.add('handover',self.original,PARENT,reply_to=self.original['event_id'],handover_role='reviewer',target=addr(NEW))
        fc=self.claim(self.original,OLD,OLD)
        fs=self.add('submit',self.original,OLD,reply_to=fc['event_id'],deliverables=['out'])
        self.receipt=self.add('accept',self.original,NEW,reply_to=fs['event_id'],references=[self.ta['event_id']])
        self.delegated=self.request('other-original',DESK,ROLE)
        wc=self.claim(self.delegated,ROLE,OLD)
        ws=self.add('submit',self.delegated,ROLE,reply_to=wc['event_id'],deliverables=['example/SESSION.md'])
        self.add('revise',self.delegated,DESK,reply_to=ws['event_id'],references=['findings'])
        self.first_offer = ws
        ws = self.add('submit', self.delegated, ROLE, reply_to=wc['event_id'], deliverables=['example/SESSION.md'])
        self.add('revise', self.delegated, DESK, reply_to=ws['event_id'], references=['second review'])
        wh=self.add('handover',self.delegated,DESK,handover_role='assignee',target=addr(PARENT),reply_to=self.delegated['event_id'])
        audit=self.request('audit',PARENT,NEW,[self.delegated['event_id']])
        ac=self.claim(audit,NEW,NEW)
        report=self.add('submit',audit,NEW,reply_to=ac['event_id'],deliverables=['audit'],references=[ws['event_id'],wh['event_id']])
        self.audit=self.add('accept',audit,PARENT,reply_to=report['event_id'],references=[wh['event_id']])
        self.audit_offer = report
        self.last_offer = ws

    def make(self, kind, topic, sid, **fields):
        e=template(kind,self.counter,agent='codex',thread=topic)
        self.counter+=1
        e['actor'].update(addr(sid), task=fields.pop('label', sid),instance='codex@fixture')
        e.update(fields)
        self.history.setdefault((e['project']['key'],topic),{'events':[]})['events'].append(e)
        return e

    def request(self,topic,sender,to,refs=()):
        e=self.make('request',topic,sender,assignee=addr(to),references=list(refs),acceptance='Check the assigned scope')
        e['request_id']=e['event_id']
        return e

    def add(self,kind,req,sid,**fields):
        return self.make(kind,req['thread_id'],sid,request_id=req['event_id'],**fields)

    def claim(self,req,sid,native):
        return self.add('claim',req,sid,label=native+' (fixture)',lease_until=board.view.iso_z(NOW+dt.timedelta(hours=4)))

    def check(self,req,role,native=OLD,damaged=False,audience='owner'):
        states=[board.reduce_workflow(v['events'],NOW) for v in self.history.values()]
        self.assertTrue(all(not w['errors'] for w in states),[w['errors'] for w in states])
        selected=next(w for w in states if w['request']['event_id']==req['event_id'])
        released=settlement.verified_handoffs(self.history,NOW,native,audience=audience,damaged=damaged)
        return board.wrap_ready_error(selected,[s for s in states if s is not selected],addr(role),native,
                                      lambda _:None,released=released)

    def test_original_and_transferred_assignment_use_individual_receipts(self):
        self.assertIsNone(self.check(self.original,OLD))
        self.assertIsNone(self.check(self.delegated,ROLE))
        self.assertIsNotNone(self.check(self.delegated,'role-other'))
        self.assertIsNotNone(self.check(self.delegated,ROLE,DESK))
        for mode in ({'damaged':True},{'audience':'collaborators'}):
            self.assertIsNotNone(self.check(self.original,OLD,**mode))
        self.ta['references']=['another-handoff']
        self.assertIsNotNone(self.check(self.original,OLD))

    def standing_retirement(self, review_pickup=None):
        self.history={}
        role='role-example-desk'
        # A separate case records the incoming tracker and the independent receipt of that handoff.
        tracking=self.request('handoff',PARENT,NEW)
        tc=self.claim(tracking,NEW,NEW)
        pickup=self.add('note',tracking,DESK)
        ts=self.add('submit',tracking,NEW,reply_to=tc['event_id'],deliverables=['tracking table'],
                    references=[pickup['event_id']])
        ta=self.add('accept',tracking,PARENT,reply_to=ts['event_id'],references=[pickup['event_id']])
        ticket=self.request('reviewer-standing-fixture',PARENT,role)
        claim=self.claim(ticket,role,OLD)
        sub=self.add('submit',ticket,role,label=OLD,reply_to=claim['event_id'],deliverables=['review record'],
                     references=[pickup['event_id'],ta['event_id']])
        done=self.add('accept',ticket,PARENT,reply_to=sub['event_id'],references=[pickup['event_id']])
        job=self.request('pending-other-work',PARENT,NEW)
        transition=self.add('handover',job,PARENT,handover_role='reviewer',target=addr(role),reply_to=job['event_id'])
        if review_pickup:
            assigned=self.claim(job,NEW,NEW)
            transition=self.add('submit',job,NEW,reply_to=assigned['event_id'],deliverables=['output'])
            self.add('note',job,OLD,summary='引き受けた: review')
            if review_pickup=='reviewed':
                transition=self.add('revise',job,role,label=OLD,reply_to=transition['event_id'])
        refs=['standing-role-retirement/v1',OLD,claim['event_id'],sub['event_id'],done['event_id'],
              pickup['event_id'],ta['event_id'],'example/'+job['event_id']+'/'+transition['event_id']]
        marker=self.add('note',ticket,DESK,reply_to=done['event_id'],references=refs)
        return ticket,job,role,marker

    def test_retired_role_tracks_only_the_acknowledged_assignment_generation(self):
        standing,job,role,marker=self.standing_retirement()
        self.assertIsNone(self.check(standing,role))
        self.assertIsNotNone(self.check(standing,role,audience='collaborators'))
        self.assertIsNotNone(self.check(standing,role,damaged=True))
        self.claim(job,NEW,NEW)
        self.assertIsNotNone(self.check(standing,role))

    def test_retired_role_keeps_unverified_handoffs_and_native_duties(self):
        for defect in ('missing successor','other host','incorrect scope','wrong receipt','wrong standing claim',
                       'new native duty','other role task','new standing claim','retraction'):
            with self.subTest(defect=defect):
                standing,job,role,marker=self.standing_retirement()
                if defect=='missing successor':self.history['example',standing['thread_id']]['events'].remove(marker)
                elif defect=='other host':marker['actor']['instance']='codex@elsewhere'
                elif defect=='incorrect scope':marker['references'][-1]=marker['references'][-1].replace('example/','elsewhere/')
                elif defect=='wrong receipt':marker['references'][6]=marker['event_id']
                elif defect=='wrong standing claim':marker['references'][2]='wrong-claim'
                elif defect=='new native duty':self.request('new-native',DESK,OLD)
                elif defect=='other role task':self.request('unlisted-role',PARENT,role)
                elif defect=='new standing claim':
                    new=self.request('next-reviewer-standing-fixture',PARENT,role)
                    self.claim(new,role,OLD)
                else:self.add('note',standing,DESK,reply_to=marker['event_id'])
                self.assertIsNotNone(self.check(standing,role))

    def test_retirement_scope_does_not_release_native_assignee_or_issue_originator(self):
        for side in ('assignee','requester'):
            with self.subTest(side=side):
                standing,job,role,_=self.standing_retirement()
                if side=='assignee':
                    job['assignee']=addr(OLD)
                else:
                    job['actor'].update(addr(OLD),task=OLD)
                    self.history['example',job['thread_id']]['events'][1]['actor'].update(addr(OLD),task=OLD)
                self.assertIsNotNone(self.check(standing,role))

    def test_only_a_finished_review_pickup_can_be_retired(self):
        import runpy
        standing,job,role,_=self.standing_retirement(review_pickup='pending')
        self.assertIsNotNone(self.check(standing,role))
        standing,job,role,_=self.standing_retirement(review_pickup='reviewed')
        self.assertIsNone(self.check(standing,role))
        public=Path(__file__).resolve().parents[2]
        checker=runpy.run_path(str(public/'claude-config/scripts/codex-thread-close.py'))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'board.json').write_text('{"audience":"owner"}')
            entries=[dict(root=root,dir=root/'events'/project/topic,events=value['events'])
                     for (project,topic),value in self.history.items()]
            row=next(r for r in checker['board_links'](OLD,entries,True)['requests'] if r['request']==job['event_id'])
            self.assertEqual(row['status'],'revision')
            self.assertEqual(row['retired_standing_role']['tracker'],DESK)

    def disposition_fixture(self):
        self.counter = 1
        anchor, _, role, marker = self.standing_retirement()
        for e in self.history['example',anchor['thread_id']]['events']:
            if e['kind'] in ('request', 'accept'):
                e['actor'].update(addr(NEW), task=NEW)
        operations = self.history['example','handoff']['events']
        accepted = operations[-1]
        foreign = '10000000-2222-4333-8444-000000000001'
        def claude(e, sid):
            e['actor'].update(agent='claude', session_id=sid, task=sid, instance='claude@fixture')
            return e
        desk = claude(self.request('other-reviewer-standing-fixture', foreign, role), foreign)
        desk['assignee']['agent']='claude'
        claim = claude(self.claim(desk, role, role), role)
        work = self.request('design-in-progress', PARENT, NEW)
        move = self.add('handover', work, PARENT, handover_role='reviewer',
                        target={'agent':'claude','session_id':role}, reply_to=work['event_id'])
        assigned = self.claim(work, NEW, NEW)
        old_ticket = self.request('unclaimed-delivery', PARENT, DESK)
        future = self.add('handover', old_ticket, PARENT, handover_role='reviewer', target=addr(role),
                          reply_to=old_ticket['event_id'])
        previous = claude(self.add('note', old_ticket, foreign, summary='引き受けた: 次の宛先を追跡'), foreign)
        tracked = claude(self.add('note', old_ticket, foreign), foreign)
        question=self.add('note', desk, NEW, reply_to=claim['event_id'])
        observed=claude(self.add('note',desk,role, reply_to=question['event_id'],references=[move['event_id']]),role)
        def entry(req, generation, mode, source):
            return '/'.join(('example',req['event_id'],generation['event_id'],mode,source['event_id']))
        record = self.add('note', operations[0], NEW, reply_to=accepted['event_id'], references=[
            'standing-role-retirement/v1/dispositions',OLD,marker['event_id'],
            entry(desk,claim,'other-standing-claim',observed),
            entry(work,assigned,'other-review-desk',observed),
            entry(old_ticket,future,'tracked-question',tracked)])
        return anchor, role, dict(record=record, claim=claim, previous=previous, observed=observed,
                                  desk=desk, move=move, work=work, old_ticket=old_ticket, tracked=tracked)

    def test_existing_foreign_duties_and_tracked_question_remain_open(self):
        anchor, role, rows = self.disposition_fixture()
        before=json.dumps(list(self.history.values()),sort_keys=True)
        self.assertIsNone(self.check(anchor,role))
        self.assertEqual(before,json.dumps(list(self.history.values()),sort_keys=True))
        self.assertIsNotNone(self.check(anchor,role,damaged=True))
        self.assertIsNotNone(self.check(anchor,role,audience='collaborators'))

    def test_disposition_reads_other_topics_and_earlier_objections_before_retiring(self):
        anchor,role,rows=self.disposition_fixture()
        op=self.history['example','handoff']['events'][0]
        record=rows['record']
        report=self.add('note',op,NEW,reply_to=record['event_id'])
        third=self.add('note',op,DESK,reply_to=report['event_id'])
        self.add('note',op,NEW,reply_to=report['event_id'],references=[
            'standing-role-retirement/v1/readback',OLD,record['event_id'],report['event_id']])
        self.assertIsNotNone(self.check(anchor,role))
        self.history['example','handoff']['events'].remove(third)
        self.assertIsNone(self.check(anchor,role))
        # A note-only topic has no reduced workflow, but it can carry a signed withdrawal on this board.
        self.make('note','standalone-note',NEW,references=[
            'standing-role-retirement/v1/withdraw',OLD,record['event_id']])
        self.assertIsNotNone(self.check(anchor,role))

    def test_case_dispositions_keep_uncertain_or_reassigned_work(self):
        for failure in ('different coordinator','unverified generation','unrelated witness','wrong host',
                        'no previous custody','expired lease','different reviewer','new work','new note',
                        'withdrawal','duplicate disposition','new reviewer reservation'):
            with self.subTest(failure=failure):
                anchor, role, r = self.disposition_fixture()
                if failure=='different coordinator':
                    r['record']['actor'].update(addr(PARENT),task=PARENT)
                elif failure=='unverified generation':
                    r['record']['references'][3]=r['record']['references'][3].replace(r['claim']['event_id'],'absent')
                elif failure=='unrelated witness':
                    r['record']['references'][4]=r['record']['references'][4].replace(r['observed']['event_id'],r['tracked']['event_id'])
                elif failure=='wrong host':
                    r['old_ticket']['actor']['instance']='codex@other'
                elif failure=='no previous custody':
                    r['previous']['summary']='mentioned in a status report'
                elif failure=='expired lease':
                    r['claim']['lease_until']=board.view.iso_z(NOW-dt.timedelta(seconds=1))
                elif failure=='different reviewer':
                    r['observed']['references']=[]
                elif failure=='new work':
                    self.request('new-native-work',DESK,OLD)
                elif failure=='new note':
                    self.add('note',r['old_ticket'],DESK,reply_to=r['tracked']['event_id'])
                elif failure=='withdrawal':
                    self.add('note',self.history['example','handoff']['events'][0],NEW,reply_to=r['record']['event_id'])
                elif failure=='duplicate disposition':
                    self.add('note',self.history['example','handoff']['events'][0],NEW,
                             reply_to=r['record']['reply_to'],references=r['record']['references'])
                else:
                    self.add('note',r['work'],OLD,summary='引き受けた: pending review')
                self.assertIsNotNone(self.check(anchor,role))

    def corrected_pair(self):
        self.history={}
        anchor=self.request('received',PARENT,OLD)
        c=self.claim(anchor,OLD,OLD)
        s=self.add('submit',anchor,OLD,reply_to=c['event_id'],deliverables=['finished'])
        self.add('accept',anchor,PARENT,reply_to=s['event_id'])
        old=self.request('wrong',PARENT,OLD)
        self.add('handover',old,PARENT,handover_role='reviewer',target=addr('codex:'+DESK),reply_to=old['event_id'])
        new=self.request('corrected',PARENT,OLD,[old['event_id']])
        self.add('handover',new,PARENT,handover_role='reviewer',target=addr(DESK),reply_to=new['event_id'])
        self.add('note',old,PARENT,references=[new['event_id']])
        c=self.claim(new,OLD,OLD)
        s=self.add('submit',new,OLD,reply_to=c['event_id'],deliverables=['result'])
        result=self.add('accept',new,DESK,reply_to=s['event_id'])
        note=self.add('note',old,PARENT,reply_to=old['event_id'],
                      references=['review-address-correction/v1',new['event_id'],result['event_id']])
        return anchor,old,new,note,result

    def test_corrected_unclaimed_ticket_keeps_history_and_actual_review_rights(self):
        anchor,old,new,_,_=self.corrected_pair()
        self.assertIsNone(self.check(anchor,OLD))
        self.assertIsNotNone(self.check(old,OLD))  # an unclaimed duplicate is never a worker's original accepted assignment
        self.assertIsNotNone(self.check(anchor,OLD,damaged=True))
        self.assertIsNotNone(self.check(anchor,OLD,audience='collaborators'))
        self.request('unrelated-duty',PARENT,OLD)
        self.assertIsNotNone(self.check(anchor,OLD))

    def test_corrected_ticket_needs_same_scope_reciprocal_links_and_verified_receipt(self):
        for fault in ('claimed','extra legacy note','different work','other product','missing request link',
                      'missing correction link','other machine','wrong label','no acceptance','extra assignment',
                      'reference only','wrong receipt','unconfirmed scope','unbound issuer confirmation'):
            with self.subTest(fault=fault):
                anchor,old,new,note,receipt=self.corrected_pair()
                if fault=='claimed':
                    self.claim(old,OLD,OLD)
                elif fault=='extra legacy note':
                    self.add('note',old,PARENT,summary='reconsidered')
                elif fault=='different work':
                    new['acceptance']='additional work'
                elif fault=='other product':
                    self.history['example','wrong']['events'][1]['target']=addr('claude:'+DESK)
                elif fault=='missing request link':
                    new['references']=[]
                elif fault=='missing correction link':
                    note['references']=[]
                elif fault=='other machine':
                    receipt['actor']['instance']='codex@elsewhere'
                elif fault=='wrong label':
                    receipt['actor']['task']=OLD
                elif fault=='no acceptance':
                    self.history['example','corrected']['events'].remove(receipt)
                elif fault=='reference only':
                    self.history['example','wrong']['events'].remove(note)
                    self.history['example','wrong']['events'][-1]['summary']='Keep both runs as independent repetitions.'
                elif fault=='wrong receipt':
                    note['references'][-1]='some-other-receipt'
                elif fault=='unconfirmed scope':
                    new['touches']=['extra/file']
                elif fault=='unbound issuer confirmation':
                    note.pop('reply_to')
                else:
                    self.request('additional',PARENT,OLD)
                self.assertIsNotNone(self.check(anchor,OLD))

    def test_reject_product_prefix_on_new_addresses_without_loosening_identity(self):
        for product in ('codex','claude','CoDeX','CLAUDE'):
            with self.assertRaisesRegex(ValueError,'bare full native'):
                board.validate_native_address(product+':'+DESK)
        board.validate_native_address(DESK)
        board.validate_native_address('role-example-reviewer')
        self.assertFalse(board.same_session(addr('codex:'+DESK),addr(DESK)))

    def replacement_history(self, *, open_question=False):
        self.history = {}
        old = self.request('old-implementation', PARENT, ROLE)
        self.add('handover',old,PARENT,handover_role='reviewer',target=addr(DESK),reply_to=old['event_id'])
        claimant = self.claim(old,ROLE,OLD)
        draft = self.add('submit',old,ROLE,reply_to=claimant['event_id'],deliverables=['draft'])
        self.add('revise',old,DESK,reply_to=draft['event_id'])
        new = self.request('replacement',PARENT,NEW,[old['event_id']])
        self.add('handover',new,PARENT,handover_role='reviewer',target=addr(DESK),reply_to=new['event_id'])
        pickup = self.claim(new,NEW,NEW)
        if open_question:
            self.add('blocker',old,ROLE,reply_to=claimant['event_id'])
        release = self.add('release',old,ROLE,reply_to=claimant['event_id'],references=[new['event_id']])
        offer = self.add('submit',new,NEW,reply_to=pickup['event_id'],deliverables=['delivered'])
        receipt = self.add('accept',new,DESK,reply_to=offer['event_id'])
        end = self.add('abandoned',old,DESK,references=[new['event_id'],receipt['event_id']])
        return old, new, release, receipt, end

    def test_released_worker_can_wrap_after_named_replacement_is_accepted(self):
        old,new,release,receipt,end = self.replacement_history()
        self.assertIsNone(self.check(old,ROLE))
        # Older terminals cite full IDs in their summary. All formal links must still match.
        end['summary'] = 'Replacement ('+new['event_id']+'), accepted ('+receipt['event_id']+').'
        end['references'] = []
        self.assertIsNone(self.check(old,ROLE))
        self.assertIsNotNone(self.check(old,ROLE,NEW))
        self.assertIsNotNone(self.check(old,'role-example-unrelated'))
        self.assertIsNotNone(self.check(old,ROLE,audience='collaborators'))
        self.assertIsNotNone(self.check(old,ROLE,damaged=True))
        self.request('another-real-job',PARENT,OLD)
        self.assertIsNotNone(self.check(old,ROLE))

    def test_replacement_requires_reciprocal_release_and_latest_independent_receipt(self):
        for missing in ('back-reference','release reference','ambiguous release','receipt ID','old receipt',
                        'unaccepted','wrong host','short identity','other reviewer','damaged source'):
            with self.subTest(missing=missing):
                old,new,release,receipt,end = self.replacement_history()
                successor = self.history['example',new['thread_id']]['events']
                if missing == 'back-reference':
                    new['references'] = []
                elif missing == 'release reference':
                    release['references'] = []
                elif missing == 'ambiguous release':
                    release['references'].append('other')
                elif missing == 'receipt ID':
                    end['references'] = [new['event_id']]
                elif missing == 'old receipt':
                    end['references'] = [new['event_id'], 'earlier-receipt']
                elif missing == 'unaccepted':
                    successor.remove(receipt)
                elif missing == 'wrong host':
                    for e in successor:
                        if e['kind'] in ('claim','submit'):
                            e['actor']['instance']='codex@elsewhere'
                elif missing == 'short identity':
                    old_claim = next(e for e in self.history['example',old['thread_id']]['events'] if e['kind']=='claim')
                    old_claim['actor']['task']=OLD[:8]
                elif missing == 'other reviewer':
                    handoff=next(e for e in successor if e['kind']=='handover')
                    handoff['target']=addr(PARENT)
                    receipt['actor'].update(addr(PARENT))
                else:
                    release['request_id']='wrong'
                    proof=settlement.verified_handoffs(self.history,NOW,OLD,audience='owner',damaged=False,
                                                       invalid_keys={('example',old['thread_id'])})
                    self.assertFalse(proof)
                    continue
                self.assertIsNotNone(self.check(old,ROLE))

    def test_withdrawal_cannot_silently_clear_open_question_at_release(self):
        old, *_ = self.replacement_history(open_question=True)
        self.assertIsNotNone(self.check(old,ROLE))

    def test_explicit_conflicting_native_does_not_inherit_a_roles_claim(self):
        for kind, label in [('release', NEW), ('release', NEW[:8]), ('release', 'worker '+NEW),
                            ('claim', OLD+' '+NEW), ('submit', NEW)]:
            with self.subTest(kind=kind, label=label):
                old, *_ = self.replacement_history()
                records = self.history['example',old['thread_id']]['events']
                next(e for e in records if e['kind']==kind)['actor']['task']=label
                self.assertIsNotNone(self.check(old,ROLE))
        old, new, *_ = self.replacement_history()
        successor = self.history['example',new['thread_id']]['events']
        next(e for e in successor if e['kind']=='submit')['actor']['task']=OLD
        self.assertIsNotNone(self.check(old,ROLE))

    def test_missing_or_renewed_obligations_still_block(self):
        with patch.object(settlement,'companion',side_effect=ImportError):
            self.assertIsNotNone(self.check(self.delegated,ROLE))
        self.audit['references']=[]
        self.assertIsNotNone(self.check(self.delegated,ROLE))

    def test_new_active_assignment_is_not_discharged(self):
        self.request('new-assignment',PARENT,OLD)
        self.assertIsNotNone(self.check(self.original,OLD))
        self.assertIsNotNone(self.check(self.delegated,ROLE))

    def test_return_for_revision_reopens_former_workers_duty(self):
        self.add('revise',self.work,NEW,reply_to=self.offer['event_id'],references=['new review'])
        self.assertIsNotNone(self.check(self.original,OLD))

    def test_successor_can_start_and_finish_without_reopening_the_old_assignment(self):
        claim=self.claim(self.delegated,PARENT,PARENT)
        self.assertIsNone(self.check(self.delegated,ROLE))
        sub=self.add('submit',self.delegated,PARENT,reply_to=claim['event_id'],deliverables=['followup'])
        self.assertIsNone(self.check(self.delegated,ROLE))
        self.add('accept',self.delegated,DESK,reply_to=sub['event_id'],references=['result'])
        self.assertIsNone(self.check(self.delegated,ROLE))

    def test_stale_revision_does_not_settle_latest_claim_submission(self):
        refs = self.audit_offer['references']
        refs.remove(self.last_offer['event_id'])
        refs.append(self.first_offer['event_id'])
        self.assertIsNotNone(self.check(self.delegated, ROLE))
        refs.append(self.last_offer['event_id'])
        self.assertIsNone(self.check(self.delegated, ROLE))
        with patch.object(settlement, 'companion', return_value=object()):
            self.assertIsNotNone(self.check(self.delegated, ROLE))

    def test_synced_cli_does_not_write_and_never_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'board'; remote=Path(tmp)/'origin.git';root.mkdir()
            env=dict(os.environ,GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',GIT_ALLOW_PROTOCOL='file',
                     GIT_AUTHOR_NAME='Fixture',GIT_AUTHOR_EMAIL='fixture@example.invalid',
                     GIT_COMMITTER_NAME='Fixture',GIT_COMMITTER_EMAIL='fixture@example.invalid',
                     AGENT_BOARD_CACHE_DIR=str(Path(tmp)/'cache'),CODEX_THREAD_ID=OLD)
            def git(*args):
                return subprocess.check_output(['git','-C',str(root),*args],env=env,stderr=subprocess.STDOUT,text=True).strip()
            git('init','-q','-b','main');git('init','-q','--bare','-b','main',str(remote))
            (root/'board.json').write_text(json.dumps({'board_format':1,'name':'fixture','audience':'owner','encryption':'none'}))
            for (proj,topic),item in self.history.items():
                dest=root/'events'/proj/topic;dest.mkdir(parents=True)
                for e in item['events']:
                    d=e['event_id'].split('-')[0]
                    (dest/(d+'--'+e['event_id']+'.json')).write_text(json.dumps(e))
            git('add','board.json','events');git('commit','-qm','fixture');git('remote','add','origin',str(remote))
            git('push','-qu','origin','main');before=git('ls-remote','origin','refs/heads/main')
            for req,role in [(self.original,OLD),(self.delegated,ROLE)]:
                result=subprocess.run([sys.executable,'-B',str(board.ENGINE/'board.py'),'show','--root',str(root),
                        '--agent','codex','--session',role,'--request',req['event_id'],'--sync','--wrap-ready'],
                        env=env,text=True,capture_output=True)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn('✅',result.stdout)
            # Save an actual, not-yet-published request for this native window on the posting host.
            unpublished = self.request('local-only-work', PARENT, OLD)
            outbox = board.outbox_dir(root)
            outbox.mkdir(parents=True,exist_ok=True)
            local = outbox / (unpublished['event_id']+'.json')
            local.write_text(json.dumps(unpublished))
            blocked=subprocess.run([sys.executable,'-B',str(board.ENGINE/'board.py'),'show','--root',str(root),
                    '--agent','codex','--session',OLD,'--request',self.original['event_id'],'--sync','--wrap-ready'],
                    env=env,text=True,capture_output=True)
            self.assertEqual(blocked.returncode,3,blocked.stdout+blocked.stderr)   # read: the wrap goes on, the closing waits
            self.assertIn(unpublished['event_id'],blocked.stdout)
            self.assertIn('この窓を閉じるのはまだです',blocked.stdout)
            self.assertTrue(local.is_file())
            self.assertEqual(before,git('ls-remote','origin','refs/heads/main'))
            self.assertEqual('',git('status','--porcelain'))

    def test_outbox_distinguishes_actors_and_published_content(self):
        from board_local_outbox import pending_for_window
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);outbox=root/'.local/outbox';outbox.mkdir(parents=True)
            history=[e for item in self.history.values() for e in item['events']]
            source=self.offer.copy()
            path=outbox/(source['event_id']+'.json')
            path.write_text(json.dumps(source))
            self.assertEqual(pending_for_window(root,history,OLD),[])
            source=dict(source, summary='different content under a published ID')
            path.write_text(json.dumps(source))
            self.assertEqual(pending_for_window(root,history,OLD),[source['event_id']])
            source['actor']=dict(source['actor'],agent='claude')
            path.write_text(json.dumps(source))
            self.assertEqual(pending_for_window(root,history,OLD),[])
            next_job=self.request('role-reassigned',PARENT,ROLE)
            other_claim=self.claim(next_job,ROLE,NEW)
            other_offer=self.add('submit',next_job,ROLE,label='workflow',reply_to=other_claim['event_id'],deliverables=['out'])
            (outbox/(other_offer['event_id']+'.json')).write_text(json.dumps(other_offer))
            self.assertEqual(pending_for_window(root,[*history,next_job,other_claim],OLD),[])
            self.assertEqual(pending_for_window(root,[*history,next_job,other_claim],NEW),[other_offer['event_id']])
            path.write_text('{')
            with self.assertRaises(ValueError):pending_for_window(root,history,OLD)

    def test_outbox_replacement_needs_exact_failed_bytes_author_and_accepted_chain(self):
        from board_local_outbox import confirmed_replacement, REPLACED
        import hashlib
        target=self.request('superseded',PARENT,ROLE)
        c=self.claim(target,ROLE,OLD)
        old=self.add('submit',target,ROLE,label=OLD,reply_to=c['event_id'],deliverables=['report'])
        history=self.history['example','superseded']['events']
        history.remove(old)
        deliver=self.add('submit',target,ROLE,label=OLD,reply_to=c['event_id'],deliverables=['report'])
        self.add('revise',target,PARENT,reply_to=deliver['event_id'])
        final=self.add('submit',target,ROLE,label=OLD,reply_to=c['event_id'],deliverables=['report','appendix'])
        receipt=self.add('accept',target,PARENT,reply_to=final['event_id'])
        raw=json.dumps(old).encode()
        refs=[REPLACED,old['event_id'],hashlib.sha256(raw).hexdigest(),deliver['event_id'],
              final['event_id'],receipt['event_id']]
        note=self.add('note',target,OLD,reply_to=receipt['event_id'],references=refs)
        self.assertTrue(confirmed_replacement(old,raw,history,OLD,board.reduce_workflow))
        self.assertFalse(confirmed_replacement(old,raw+b' ',history,OLD,board.reduce_workflow))
        self.assertFalse(confirmed_replacement(old,raw,history[:-1],OLD,board.reduce_workflow))
        note['actor'].update(addr(PARENT))
        self.assertFalse(confirmed_replacement(old,raw,history,OLD,board.reduce_workflow))

if __name__=='__main__':unittest.main()
