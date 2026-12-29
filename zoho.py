"""Zoho Mail REST client; regional OAuth and encrypted local refresh token."""
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler
from cryptography.fernet import Fernet

SCOPES="ZohoMail.accounts.READ,ZohoMail.messages.CREATE"
REGIONS={"IN":("accounts.zoho.in","mail.zoho.in"),"US":("accounts.zoho.com","mail.zoho.com"),"EU":("accounts.zoho.eu","mail.zoho.eu"),"AU":("accounts.zoho.com.au","mail.zoho.com.au"),"JP":("accounts.zoho.jp","mail.zoho.jp")}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def private_write(path,data):
    tmp=path.with_suffix('.tmp')
    fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with os.fdopen(fd,'wb') as f: f.write(data)
    os.replace(tmp,path)

class Zoho:
    def __init__(self, config, data):
        self.config=config
        self.data=Path(data)
        accounts,mail=REGIONS[config['region'].upper()]
        self.accounts='https://'+accounts
        self.mail='https://'+mail
        self.redirect=config['redirect_uri']
        self.token_path=self.data/'oauth.enc'
        self.key_path=self.data/'oauth.key'
        self._access=None
        self._expires=0
    def ready(self):
        return bool(self.config.get('client_id') and self.config.get('client_secret') and self.config.get('from_address'))
    def connected(self):
        return self.ready() and self.token_path.exists() and self.key_path.exists()
    def authorization_url(self,state):
        if not self.ready(): raise ValueError("Complete config.toml first.")
        return self.accounts+'/oauth/v2/auth?'+urlencode(dict(scope=SCOPES,client_id=self.config['client_id'],response_type='code',access_type='offline',prompt='consent',redirect_uri=self.redirect,state=state))
    def request(self,url,method='GET',headers=None,data=None):
        response=build_opener(NoRedirect()).open(Request(url,data=data,headers=headers or {},method=method),timeout=20)
        with response:
            result=json.loads(response.read())
        if result.get('error') or result.get('status',{}).get('code',200) not in (200,201,202):
            raise RuntimeError('Zoho returned an error')
        return result
    def token(self,**fields):
        fields.update(client_id=self.config['client_id'],client_secret=self.config['client_secret'])
        return self.request(self.accounts+'/oauth/v2/token','POST',{'Content-Type':'application/x-www-form-urlencoded'},urlencode(fields).encode())
    def exchange(self,code):
        r=self.token(grant_type='authorization_code',code=code,redirect_uri=self.redirect)
        if not r.get('refresh_token'): raise RuntimeError("No refresh token returned.")
        if not self.key_path.exists(): private_write(self.key_path,Fernet.generate_key())
        private_write(self.token_path,Fernet(self.key_path.read_bytes()).encrypt(r['refresh_token'].encode()))
        self._access=r['access_token']; self._expires=time.monotonic()+int(r.get('expires_in',3600))-60
    def access(self):
        if not self.connected(): raise RuntimeError("Not connected.")
        if not self._access or time.monotonic()>=self._expires:
            refresh=Fernet(self.key_path.read_bytes()).decrypt(self.token_path.read_bytes()).decode()
            r=self.token(grant_type='refresh_token',refresh_token=refresh)
            self._access=r['access_token']; self._expires=time.monotonic()+int(r.get('expires_in',3600))-60
        return self._access
    def disconnect(self):
        self.token_path.unlink(missing_ok=True)
        self._access=None; self._expires=0
    def api(self,path,method='GET',payload=None,raw=None):
        headers={'Authorization':'Zoho-oauthtoken '+self.access(),'Accept':'application/json'}
        data=None
        if payload is not None:
            headers['Content-Type']='application/json'; data=json.dumps(payload).encode()
        if raw is not None:
            # Zoho rejects raw attachment bytes unless Content-Type is octet-stream.
            headers['Content-Type']='application/octet-stream'; data=raw
        result=self.request(self.mail+'/api'+path,method,headers,data)
        if result.get('status',{}).get('code') not in (200,201,202):
            raise RuntimeError('Missing Zoho success status')
        return result
    def account_id(self):
        sender=self.config['from_address'].lower()
        for a in self.api('/accounts')['data']:
            addresses=[a.get('primaryEmailAddress','')]
            for entry in a.get('emailAddress',[]):
                if isinstance(entry,dict): addresses.append(entry.get('mailId',''))
                elif isinstance(entry,str): addresses.append(entry)
            if sender in [str(x).lower() for x in addresses]:
                aid=str(a['accountId'])
                if aid.isdigit(): return aid
        raise RuntimeError("Configured sender not found amongst authorized accounts.")
    def prepare(self,m):
        aid=self.account_id()
        p=dict(fromAddress=self.config['from_address'],toAddress=m['email'],subject=m['subject'],content=m['body'],mailFormat='plaintext',encoding='UTF-8')
        if m['kind']=='initial':
            q=urlencode({'fileName':m['resume_name'],'isInline':'false'})
            r=self.api(f'/accounts/{aid}/messages/attachments?'+q,'POST',raw=m['resume'])['data']
            if isinstance(r,dict): r=[r]
            p['attachments']=[{k:item[k] for k in ('storeName','attachmentName','attachmentPath')} for item in r]
            if not p['attachments']: raise RuntimeError('Attachment missing.')
        return aid,p
    def deliver(self,prepared):
        aid,p=prepared
        r=self.api(f'/accounts/{aid}/messages','POST',payload=p)
        data=r.get('data') or {}
        return str(data['messageId']) if isinstance(data,dict) and data.get('messageId') else None
