import tempfile
import unittest
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
import core
from zoho import Zoho

PDF = b'%PDF-1.7\nFake PDF for test'

class Fake:
    def __init__(self,fail=None): self.fail=fail; self.delivered=0; self.last=None
    def prepare(self,m):
        if self.fail=='prepare': raise RuntimeError()
        self.last=m
        return dict(m)
    def deliver(self,p):
        self.delivered+=1
        if self.fail=='send': raise RuntimeError()
        return '123'

class Workflow(unittest.TestCase):
    def setUp(self):
        self.db=core.connect(':memory:'); core.initialize(self.db)
        core.save_template(self.db,'Application | Nithiesh G','Hello, please find my resume attached.','Resume.pdf',PDF)
        core.add_recipients(self.db,'hr@example.com\ncareers@example.org\nrecruiter@example.net')
    def tearDown(self): self.db.close()
    def recipients(self): return core.list_recipients(self.db)
    def test_template_saved_once(self):
        row=core.get_template(self.db)
        self.assertEqual(row['subject'],'Application | Nithiesh G')
        self.assertTrue(core.template_ready(row))
        core.save_template(self.db,'Updated subject','Updated body')
        self.assertEqual(core.get_template(self.db)['resume_name'],'Resume.pdf')
    def test_preview_schedule_two_minutes(self):
        rows=self.recipients()
        self.assertEqual([r['email'] for r in rows],['hr@example.com','careers@example.org','recruiter@example.net'])
        first=core.parse_stamp(rows[0]['scheduled'])
        second=core.parse_stamp(rows[1]['scheduled'])
        third=core.parse_stamp(rows[2]['scheduled'])
        self.assertEqual(second-first,timedelta(minutes=2))
        self.assertEqual(third-second,timedelta(minutes=2))
    def test_approval_required(self):
        provider=Fake()
        with self.assertRaises(ValueError): core.send_recipient(self.db,self.recipients()[0]['id'],provider)
        self.assertEqual(provider.delivered,0)
        with self.assertRaises(ValueError): core.approve_and_start(self.db,False)
    def test_scheduled_send(self):
        provider=Fake()
        core.approve_and_start(self.db,True)
        first=self.recipients()[0]
        self.assertEqual(core.process_due(self.db,provider,core.parse_stamp(first['scheduled'])),1)
        self.assertFalse(any(r['email']=='hr@example.com' for r in self.recipients()))
        self.assertEqual(provider.last['subject'],'Application | Nithiesh G')
        self.assertEqual(provider.last['email'],'hr@example.com')
        history=core.list_history(self.db)
        self.assertEqual(history[0]['email'],'hr@example.com')
        self.assertEqual(history[0]['status'],'sent')
        self.assertTrue(history[0]['sent'])
        self.assertEqual(core.process_due(self.db,provider,core.parse_stamp(first['scheduled'])),0)
        second=self.recipients()[0]
        self.assertEqual(second['email'],'careers@example.org')
        self.assertEqual(core.process_due(self.db,provider,core.parse_stamp(second['scheduled'])),1)
        self.assertEqual(provider.delivered,2)
    def test_stop_remaining(self):
        core.approve_and_start(self.db,True)
        core.stop_sending(self.db)
        self.assertEqual(core.get_campaign(self.db)['status'],'idle')
        self.assertTrue(all(r['status']=='queued' for r in self.recipients()))
    def test_uncertain_requires_reconciliation(self):
        provider=Fake('send'); core.approve_and_start(self.db,True)
        first=self.recipients()[0]
        with self.assertRaises(ValueError): core.process_due(self.db,provider,core.parse_stamp(first['scheduled']))
        self.assertEqual(self.recipients()[0]['status'],'uncertain')
        self.assertEqual(core.get_campaign(self.db)['status'],'paused')
        core.reconcile(self.db,first['id'],False)
        self.assertEqual(self.recipients()[0]['status'],'queued')
    def test_prepare_failure_safe(self):
        provider=Fake('prepare'); core.approve_and_start(self.db,True)
        first=self.recipients()[0]
        with self.assertRaises(ValueError): core.process_due(self.db,provider,core.parse_stamp(first['scheduled']))
        self.assertEqual(self.recipients()[0]['status'],'failed')
        self.assertEqual(provider.delivered,0)
    def test_duplicate_skipped(self):
        added,skipped,invalid=core.add_recipients(self.db,'hr@example.com')
        self.assertEqual((added,skipped,invalid),(0,1,0))
    def test_invalid_mail_moves_to_history(self):
        added,skipped,invalid=core.add_recipients(self.db,'not-an-email\nnewhr@example.com')
        self.assertEqual((added,skipped,invalid),(1,0,1))
        self.assertTrue(any(r['email']=='newhr@example.com' for r in self.recipients()))
        history=core.list_history(self.db)
        self.assertEqual(history[0]['email'],'not-an-email')
        self.assertEqual(history[0]['status'],'invalid')
    def test_invalid_resume(self):
        with self.assertRaises(ValueError):
            core.save_template(self.db,'Subject','Body','Resume.pdf',b'not pdf')
    def test_restart_recovery(self):
        core.approve_and_start(self.db,True)
        self.db.execute("UPDATE recipients SET status='sending'"); self.db.commit()
        core.initialize(self.db)
        self.assertEqual(self.recipients()[0]['status'],'uncertain')
    def test_history_survives_clear_and_refresh(self):
        provider=Fake()
        core.approve_and_start(self.db,True)
        first=self.recipients()[0]
        core.process_due(self.db,provider,core.parse_stamp(first['scheduled']))
        core.stop_sending(self.db)
        core.refresh_preview(self.db)
        history=core.list_history(self.db)
        self.assertEqual([row['email'] for row in history],['hr@example.com'])
        self.assertEqual(history[0]['status'],'sent')
        self.assertEqual(core.counts(self.db)['sent'],1)
        self.assertFalse(any(r['email']=='hr@example.com' for r in self.recipients()))

class ZohoContract(unittest.TestCase):
    def test_api_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            z=Zoho(dict(region='IN',client_id='id',client_secret='secret',from_address='me@example.com',redirect_uri='http://localhost:8765/oauth/callback'),Path(tmp))
            def api(path,method='GET',payload=None,raw=None):
                if path=='/accounts': return {'data':[{'primaryEmailAddress':'me@example.com','accountId':'123'}]}
                if 'attachments?' in path:
                    self.assertEqual(raw,b'%PDF-1.7')
                    return {'data':{'storeName':'store','attachmentName':'Resume.pdf','attachmentPath':'/Mail/resume'}}
                self.assertEqual(method,'POST'); self.assertEqual(payload['attachments'][0]['storeName'],'store')
                self.assertEqual(payload['toAddress'],'hr@example.com')
                return {'data':{'messageId':'999'}}
            with patch.object(z,'api',side_effect=api):
                prepared=z.prepare(dict(kind='initial',email='hr@example.com',subject='Hello',body='Body',resume_name='Resume.pdf',resume=b'%PDF-1.7'))
                self.assertEqual(z.deliver(prepared),'999')
            self.assertIn('state=abc',z.authorization_url('abc'))
            self.assertIn('access_type=offline',z.authorization_url('abc'))
            with patch.object(z,'token',return_value={'refresh_token':'private-refresh','access_token':'a','expires_in':3600}):
                z.exchange('mock')
                self.assertNotIn(b'private-refresh',z.token_path.read_bytes())
                self.assertTrue(z.connected())
                z.disconnect(); self.assertFalse(z.connected())
if __name__=='__main__': unittest.main()
