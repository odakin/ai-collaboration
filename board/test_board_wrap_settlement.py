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
            self.assertEqual(before,git('ls-remote','origin','refs/heads/main'))
            self.assertEqual('',git('status','--porcelain'))

if __name__=='__main__':unittest.main()
