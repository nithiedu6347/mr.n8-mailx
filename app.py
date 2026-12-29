"""Single-user dashboard. Run: python app.py."""
import argparse
import hashlib
import hmac
import html
import os
import secrets
import sqlite3
import threading
import time
import tomllib
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import core
from zoho import Zoho, REGIONS

ROOT=Path(__file__).resolve().parent
PORT=int(os.environ.get('PORT','8765'))
CSRF=secrets.token_urlsafe(32)
OAUTH={}
OAUTH_URL=None
DB=None
ZOHO=None
LOCK=threading.Lock()
APP_PASSWORD=os.environ.get('APP_PASSWORD','').strip()
PUBLIC_HOST=''
PUBLIC_ORIGIN=''

def load_csrf(data):
    path=data/'csrf.token'
    if path.exists():
        token=path.read_text(encoding='utf-8').strip()
        if token: return token
    token=secrets.token_urlsafe(32)
    path.write_text(token,encoding='utf-8')
    return token

def load_config():
    if (ROOT/'config.toml').exists():
        config=tomllib.loads((ROOT/'config.toml').read_text(encoding='utf-8'))
    else:
        config=tomllib.loads((ROOT/'config.example.toml').read_text(encoding='utf-8'))
    mapping={
        'ZOHO_REGION':'region',
        'ZOHO_CLIENT_ID':'client_id',
        'ZOHO_CLIENT_SECRET':'client_secret',
        'ZOHO_FROM_ADDRESS':'from_address',
        'ZOHO_REDIRECT_URI':'redirect_uri',
    }
    for env_key,cfg_key in mapping.items():
        value=os.environ.get(env_key,'').strip()
        if value: config[cfg_key]=value
    return config

def configure_public_url(config):
    global PUBLIC_HOST, PUBLIC_ORIGIN
    redirect=urlsplit(config.get('redirect_uri',''))
    host=os.environ.get('RENDER_EXTERNAL_HOSTNAME','').strip() or (redirect.hostname or '')
    if redirect.scheme=='https' and host and host not in ('localhost','127.0.0.1'):
        PUBLIC_HOST=host
        PUBLIC_ORIGIN='https://'+host

def session_token():
    secret=(APP_PASSWORD or CSRF).encode()
    return hmac.new(secret, b'mr-n8-mailx-session', hashlib.sha256).hexdigest()

def e(v): return html.escape(str(v if v is not None else ""),quote=True)
def form(action,inner,extra=""):
    return f'<form action="{action}" method="post" {extra}><input type="hidden" name="csrf" value="{CSRF}">{inner}</form>'
def button(action,label,rid=None,style=""):
    inner=(f'<input type="hidden" name="rid" value="{rid}">' if rid is not None else '')
    return form(action,inner+f'<button class="{style}">{e(label)}</button>')
def field(name,label,value="",typ="text",extra=""):
    return f'<label>{e(label)}<input name="{name}" type="{typ}" value="{e(value)}" {extra}></label>'
def area(name,label,value="",extra=""):
    return f'<label>{e(label)}<textarea name="{name}" {extra}>{e(value)}</textarea></label>'
CSS="""
*{box-sizing:border-box} body{margin:0;background:#f3f6f5;color:#152a26;font:15px/1.5 system-ui,sans-serif} header{background:#123e35;color:white;padding:18px 5vw;display:flex;justify-content:space-between;align-items:center} header strong{font-size:21px;letter-spacing:-.6px} header a{color:#dcefe8} main{max-width:980px;margin:auto;padding:32px 24px 60px} h1{font-size:32px;letter-spacing:-1px;margin:0 0 6px} h2{font-size:20px;margin:0 0 18px} h3{margin:0 0 10px} p{margin:0 0 12px}.muted,small{color:#61756e}.panel{background:white;border:1px solid #dbe5df;border-radius:14px;padding:22px;margin:18px 0;box-shadow:0 5px 18px #193c2c09}.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:24px 0}.stat{background:white;border:1px solid #dbe5df;border-radius:12px;padding:16px}.stat b{display:block;font-size:30px;color:#176650} label{display:block;font-size:13px;font-weight:650;margin:0 0 12px} input,textarea{display:block;width:100%;margin-top:5px;border:1px solid #c9d8d0;border-radius:8px;background:#fbfdfc;color:#172c26;padding:10px;font:inherit} textarea{min-height:180px;resize:vertical} textarea.emails{min-height:120px} input:focus,textarea:focus{outline:2px solid #52aa91;outline-offset:2px} button{background:#156b52;color:white;border:1px solid #156b52;border-radius:8px;padding:10px 14px;font:inherit;font-weight:650;cursor:pointer} button.secondary{background:white;color:#156b52;border-color:#b4cfc3} button.danger{background:#fff;color:#a13d30;border-color:#e2c2b9} button:disabled{opacity:.5;cursor:not-allowed} a{color:#156b52;font-weight:650;text-decoration:none} a:hover{text-decoration:underline}.actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.badge{display:inline-block;font-size:12px;background:#e8f0ed;color:#285b4b;padding:4px 9px;border-radius:20px;font-weight:650}.badge.sent,.badge.approved,.badge.sending{background:#d5f2e2;color:#085734}.badge.uncertain,.badge.failed,.badge.paused,.badge.invalid{background:#ffe3cc;color:#853b13}.banner{border-left:4px solid #1a805c;background:#e7f4ec;padding:13px 16px;border-radius:8px;margin:12px 0}.error{border-color:#b44838;background:#fff0eb}.line{display:flex;justify-content:space-between;gap:12px;align-items:start}.meta{font-size:13px;color:#61756e;overflow-wrap:anywhere}.tabs{display:flex;gap:8px;margin:22px 0 0}.tab{padding:10px 16px;border-radius:12px 12px 0 0;background:#e4eee9;color:#285b4b;border:1px solid transparent}.tab.active{background:white;border-color:#dbe5df;border-bottom-color:white;color:#123e35}.tabs+.panel{margin-top:0;border-top-left-radius:0} .panel{overflow-wrap:anywhere} table{width:100%;border-collapse:collapse} th,td{text-align:left;padding:10px 8px;border-bottom:1px solid #e7eee9;vertical-align:middle} th{font-size:13px;color:#61756e} .preview{white-space:pre-wrap;overflow-wrap:anywhere;padding:16px;background:#f5f8f6;border-radius:8px} footer{margin-top:18px;color:#61756e;font-size:12px} @media(max-width:850px){.stats{grid-template-columns:1fr 1fr}main{padding:20px 14px}}
"""
def page(title,content,notice=""):
    connected=ZOHO.connected()
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} · Mr.N8 MailX</title><style>{CSS}</style></head><body><header><strong><a href="/" style="color:white">Mr.N8 MailX</a></strong><span>{'Zoho connected locally' if connected else 'Zoho not connected'}</span></header><main>{notice}{content}<footer>Local workspace · Save the email once, add recipient IDs, then approve before any message is sent.</footer></main></body></html>'''
def connection_panel():
    if ZOHO.connected():
        return f'<div class="line"><div><b>Zoho Mail</b><div class="meta">{e(ZOHO.config["from_address"])} · {e(ZOHO.config["region"])}</div></div>{button("/disconnect","Disconnect locally",style="secondary")}</div>'
    if ZOHO.ready():
        return f'<div class="line"><div><b>Connect your Zoho mailbox</b><div class="meta">Sign in securely on Zoho; no password is stored.</div></div>{button("/connect","Connect Zoho")}</div>'
    return '<b>Connect your Zoho mailbox</b><p class="muted">Add the Zoho settings, then restart or redeploy.</p>'
def tabs(active):
    items=[('content','Subject & mail content'),('send','Recipients'),('history','History')]
    return '<nav class="tabs">'+''.join(f'<a class="tab{" active" if key==active else ""}" href="/?tab={key}">{label}</a>' for key,label in items)+'</nav>'
def history_table():
    rows=core.list_history(DB)
    if not rows:
        return '<p class="muted">No history yet. Sent mail and invalid mail IDs appear here with the date and status.</p>'
    body=''
    for r in rows:
        status=(r['status'] or 'sent')
        label='invalid mail' if status=='invalid' else status
        body+=f'<tr><td>{e(r["email"])}</td><td>{e(core.local_date(r["sent"]))}</td><td><span class="badge {e(status)}">{e(label)}</span></td></tr>'
    return '<table><thead><tr><th>Recipient</th><th>Date</th><th>Status</th></tr></thead><tbody>'+body+'</tbody></table>'
def history_tab():
    return '<section class="panel"><h2>History</h2><p class="muted">Sent mail and invalid mail IDs, with the date and status.</p>'+history_table()+'</section>'
def dashboard(tab):
    tab=tab if tab in ('send','history') else 'content'
    template=core.get_template(DB)
    campaign=core.get_campaign(DB)
    stats_data=core.counts(DB)
    stats='<div class="stats">'+''.join(f'<div class="stat"><small>{label}</small><b>{val}</b></div>' for label,val in [('Recipients',stats_data['recipients']),('Waiting',stats_data['queued']),('Sent',stats_data['sent']),('Needs attention',stats_data['attention'])])+'</div>'
    body='<h1>Mr.N8 MailX</h1><p class="muted">Save the subject, email content and resume once. Then add only the mail IDs that should receive it.</p>'+stats+'<section class="panel">'+connection_panel()+'</section>'+tabs(tab)
    if tab=='content':
        return body+content_tab(template,campaign)
    if tab=='history':
        return body+history_tab()
    return body+send_tab(template,campaign)
def resume_box(template):
    if template['resume'] and template['resume_name']:
        size_kb=max(1, (len(template['resume'])+1023)//1024)
        return f'<div class="banner"><b>Saved attachment</b><div class="meta">{e(template["resume_name"])} · {size_kb} KB · this PDF is sent with every email</div><p style="margin:10px 0 0"><a href="/resume">Download {e(template["resume_name"])}</a></p></div>'
    return '<div class="banner error">No resume attached yet. Upload a PDF before sending.</div>'
def content_tab(template,campaign):
    resume=resume_box(template)
    locked=campaign['status']=='sending'
    file_label='Replace resume (optional, PDF, up to 5 MB)' if template['resume'] else 'Resume (PDF, up to 5 MB)'
    fields=field('subject','Subject',template['subject'] or '',extra='required maxlength="250"')+area('body','Email content',template['body'] or '',extra='required maxlength="10000" placeholder="Write the email once. Every recipient gets this same message."')+resume+'<label>'+file_label+'<input type="file" name="resume" accept=".pdf,application/pdf"'+( '' if template['resume'] else ' required')+'></label>'
    if locked:
        form_html='<div class="banner">Stop sending before you change the saved email.</div><h3>'+e(template['subject'])+'</h3><div class="preview">'+e(template['body'])+'</div>'+resume
    else:
        form_html=form('/save-template',fields+'<button>Save email content</button>','enctype="multipart/form-data"')
    return '<section class="panel"><h2>Subject & mail content</h2><p class="muted">Enter the subject, email content and upload your resume once. The saved PDF stays attached after refresh.</p>'+form_html+'</section>'
def send_tab(template,campaign):
    ready=core.template_ready(template)
    rows=core.list_recipients(DB)
    table=''
    if rows:
        body=''
        for r in rows:
            action=''
            if r['status'] not in ('sending','sent'):
                action=button('/remove-recipient','Remove',rid=r['id'],style='secondary')
            if r['status']=='uncertain':
                action='<div class="actions">'+button('/confirm-sent','I verified it was sent',rid=r['id'],style='secondary')+button('/confirm-not-sent','I verified it was not sent',rid=r['id'],style='danger')+'</div>'
            when=core.local_date(r['sent']) if r['status']=='sent' else core.local_clock(r['scheduled'])
            err=f'<div class="meta">{e(r["error"])}</div>' if r['error'] else ''
            body+=f'<tr><td>{e(r["email"])}{err}</td><td>{e(when)}</td><td><span class="badge {e(r["status"])}">{e(r["status"])}</span></td><td>{action}</td></tr>'
        table='<table><thead><tr><th>Recipient</th><th>Date</th><th>Status</th><th></th></tr></thead><tbody>'+body+'</tbody></table>'
    else:
        table='<p class="muted">No recipients yet. Add the mail IDs that need to receive this email.</p>'
    add=form('/add-recipients',area('emails','Mail IDs','',extra='required class="emails" placeholder="One email per line, for example:&#10;hr@example.com&#10;careers@example.org"')+'<button class="secondary">Add recipients</button>')
    preview='<p class="muted">Enter the subject, email content and upload your resume once. Then review the recipients and click Approve &amp; Start Sending.</p>'
    if not ready:
        preview+='<div class="banner error">Save the subject, email content and resume on the first tab before sending.</div>'
    elif campaign['status']=='sending':
        preview+=f'<div class="banner">Sending is in progress. Emails go out {e(campaign["interval_minutes"])} minutes apart.</div><div class="actions">'+button('/stop','Stop remaining sends',style='danger')+'</div>'
    elif campaign['status']=='paused':
        preview+='<div class="banner error">Sending paused. Check the recipient status and Zoho Sent folder before continuing.</div><div class="actions">'+button('/stop','Stop remaining sends',style='danger')+'</div>'
    else:
        pending=sum(1 for r in rows if r['status'] in ('queued','scheduled','failed'))
        if pending and ZOHO.connected():
            preview+='<div class="actions">'+button('/approve-send','Approve & Start Sending')+'</div>'
        elif pending:
            preview+='<button disabled>Connect Zoho to send</button>'
        if any(r['status']=='failed' for r in rows):
            preview+='<div class="actions" style="margin-top:10px">'+button('/retry-failed','Retry failed sends',style='secondary')+'</div>'
    summary=''
    if ready:
        summary=resume_box(template)+f'<p class="meta">Saved subject: <b>{e(template["subject"])}</b></p>'
    return '<section class="panel"><h2>Recipients</h2>'+preview+summary+add+'<h3 style="margin-top:22px">Review recipients</h3>'+table+'</section>'
class Handler(BaseHTTPRequestHandler):
    timeout=30
    def log_message(self,*args): pass # never log tokens, codes or recruiter data
    def valid_host(self):
        host=self.headers.get('Host','')
        allowed={f'localhost:{PORT}',f'127.0.0.1:{PORT}','localhost','127.0.0.1'}
        if PUBLIC_HOST:
            allowed.update({PUBLIC_HOST, PUBLIC_HOST+':443'})
        return host in allowed
    def valid_origin(self):
        origin=self.headers.get('Origin')
        # Chrome sends Origin: null when Referrer-Policy is no-referrer.
        if not origin or origin=='null': return True
        allowed={f'http://localhost:{PORT}',f'http://127.0.0.1:{PORT}'}
        if PUBLIC_ORIGIN: allowed.add(PUBLIC_ORIGIN)
        return origin in allowed
    def cookie_value(self,name):
        raw=self.headers.get('Cookie','')
        for part in raw.split(';'):
            key,sep,value=part.strip().partition('=')
            if sep and key==name: return value
        return ''
    def logged_in(self):
        if not APP_PASSWORD: return True
        return secrets.compare_digest(self.cookie_value('mailx_session'), session_token())
    def require_login(self):
        if self.logged_in(): return False
        self.redirect('/login')
        return True
    def reply(self,content,status=200,typ='text/html; charset=utf-8',headers=None):
        content=content.encode() if isinstance(content,str) else content
        self.send_response(status)
        self.send_header('Content-Type',typ)
        self.send_header('Content-Length',str(len(content)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','same-origin')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self' https://accounts.zoho.in https://accounts.zoho.com https://accounts.zoho.eu https://accounts.zoho.com.au https://accounts.zoho.jp; frame-ancestors 'none'; base-uri 'none'")
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers()
        try: self.wfile.write(content)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError): pass
    def redirect(self,path):
        self.send_response(303); self.send_header('Location',path); self.send_header('Content-Length','0'); self.send_header('Cache-Control','no-store'); self.send_header('Referrer-Policy','same-origin'); self.end_headers()
    def show(self,content,notice='',status=200):
        self.reply(page('Dashboard',content,notice),status)
    def fail(self,msg,status=400):
        self.show('<a href="/">← Back to dashboard</a>',f'<div class="banner error">{e(msg)}</div>',status)
    def do_GET(self):
        if not self.valid_host(): return self.reply('Invalid host',403,'text/plain')
        u=urlsplit(self.path); q=parse_qs(u.query)
        try:
            if u.path=='/health':
                return self.reply('ok',typ='text/plain')
            if u.path=='/login':
                if self.logged_in(): return self.redirect('/')
                return self.show('<section class="panel"><h2>Sign in</h2>'+form('/login',field('password','Password',typ='password',extra='required')+'<button>Open Mr.N8 MailX</button>')+'</section>')
            if self.require_login(): return
            with LOCK:
                if u.path=='/':
                    with DB:
                        if core.get_campaign(DB)['status']!='sending':
                            core.refresh_preview(DB)
                    self.show(dashboard(q.get('tab',['content'])[0]))
                elif u.path=='/resume':
                    row=core.get_template(DB)
                    if not row or not row['resume']: raise ValueError('Resume not found.')
                    name=''.join(ch if ch.isalnum() or ch in '._-' else '_' for ch in (row['resume_name'] or 'resume.pdf'))
                    self.reply(row['resume'],typ='application/pdf',headers={'Content-Disposition':f'attachment; filename="{name}"'})
                elif u.path=='/oauth/start':
                    global OAUTH_URL
                    url=OAUTH_URL
                    OAUTH_URL=None
                    if not url: raise ValueError('Connect Zoho again.')
                    self.redirect(url)
                elif u.path=='/oauth/callback':
                    state=q.get('state',[''])[0]
                    expires=OAUTH.pop(state,0)
                    if not expires or time.monotonic()>expires: raise ValueError('OAuth state expired or invalid. Connect again.')
                    if 'error' in q or 'code' not in q: raise ValueError('Zoho authorization was not completed.')
                    try: ZOHO.exchange(q['code'][0]); ZOHO.account_id()
                    except Exception:
                        ZOHO.disconnect()
                        raise ValueError('Zoho connection failed. Check region, sender and credentials.')
                    self.redirect('/')
                else: self.fail('Page not found.',404)
        except (ValueError, KeyError, IndexError) as ex: self.fail(str(ex))
    def parse_form(self):
        n=int(self.headers.get('Content-Length','0'))
        if n<1 or n>6*1024*1024: raise ValueError('Invalid or oversized form.')
        ctype=self.headers.get('Content-Type','')
        raw=self.rfile.read(n)
        fields={}; upload=None
        if ctype.startswith('multipart/form-data'):
            msg=BytesParser(policy=policy.default).parsebytes(('Content-Type: '+ctype+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+raw)
            for p in msg.iter_parts():
                key=p.get_param('name',header='content-disposition')
                if key=='resume':
                    data=p.get_payload(decode=True)
                    if data: upload=(p.get_filename() or '',data)
                elif key: fields[key]=p.get_payload(decode=True).decode('utf-8')
        elif ctype.startswith('application/x-www-form-urlencoded'):
            fields={k:v[0] for k,v in parse_qs(raw.decode(),keep_blank_values=True).items()}
        else: raise ValueError('Unsupported form type.')
        if not secrets.compare_digest(fields.get('csrf',''),CSRF): raise ValueError('Invalid form token. Reload dashboard.')
        return fields,upload
    def do_POST(self):
        if not self.valid_host(): return self.reply('Invalid host',403,'text/plain')
        if not self.valid_origin(): return self.reply('Invalid origin',403,'text/plain')
        path=urlsplit(self.path).path
        try:
            f,upload=self.parse_form()
            tab='content'
            with LOCK:
                if path=='/login':
                    if not APP_PASSWORD or not secrets.compare_digest(f.get('password',''), APP_PASSWORD):
                        raise ValueError('Wrong password.')
                    cookie=f'mailx_session={session_token()}; Path=/; HttpOnly; SameSite=Lax'
                    if PUBLIC_ORIGIN: cookie+='; Secure'
                    self.send_response(303); self.send_header('Location','/'); self.send_header('Set-Cookie',cookie); self.send_header('Content-Length','0'); self.send_header('Cache-Control','no-store'); self.end_headers()
                    return
                if self.require_login(): return
                if path=='/connect':
                    global OAUTH_URL
                    state=secrets.token_urlsafe(32); OAUTH.clear(); OAUTH[state]=time.monotonic()+600
                    OAUTH_URL=ZOHO.authorization_url(state)
                    return self.redirect('/oauth/start')
                if path=='/disconnect':
                    OAUTH.clear(); ZOHO.disconnect(); return self.redirect('/')
                if path=='/save-template':
                    name,pdf=upload if upload else (None,None)
                    core.save_template(DB,f.get('subject',''),f.get('body',''),name,pdf)
                    tab='send'
                elif path=='/add-recipients':
                    added,skipped,invalid=core.add_recipients(DB,f.get('emails',''))
                    tab='history' if invalid and not added else 'send'
                elif path=='/remove-recipient':
                    core.remove_recipient(DB,int(f['rid'])); tab='send'
                elif path=='/approve-send':
                    core.approve_and_start(DB,ZOHO.connected()); tab='send'
                elif path=='/stop':
                    core.stop_sending(DB); tab='send'
                elif path=='/retry-failed':
                    core.retry_failed(DB); tab='send'
                elif path=='/clear-sent':
                    core.clear_sent(DB); tab='history'
                elif path=='/confirm-sent':
                    core.reconcile(DB,int(f['rid']),True); tab='send'
                elif path=='/confirm-not-sent':
                    core.reconcile(DB,int(f['rid']),False); tab='send'
                else: raise ValueError('Unknown action.')
                self.redirect(f'/?tab={tab}')
        except sqlite3.IntegrityError: self.fail('That recipient is already on the list.')
        except (KeyError, ValueError, UnicodeError) as ex: self.fail(str(ex))
        except Exception: self.fail('Action failed. Review your local dashboard and Zoho configuration.',500)
def main():
    global DB,ZOHO,CSRF
    parser=argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    data=Path(os.environ.get('DATA_DIR', ROOT/'data')); data.mkdir(mode=0o700,exist_ok=True)
    CSRF=load_csrf(data)
    config=load_config()
    redirect=config.get('redirect_uri','')
    local_redirect=f'http://localhost:{PORT}/oauth/callback'
    hosted_redirect=redirect.startswith('https://') and redirect.endswith('/oauth/callback')
    if config.get('region','').upper() not in REGIONS or (redirect!=local_redirect and not hosted_redirect):
        raise SystemExit('Check region and exact redirect_uri.')
    configure_public_url(config)
    if PUBLIC_HOST and not APP_PASSWORD:
        raise SystemExit('Set APP_PASSWORD before hosting.')
    if os.name != 'nt': os.umask(0o077)
    bind='0.0.0.0' if os.environ.get('PORT') or PUBLIC_HOST else '127.0.0.1'
    # Bind first to prevent concurrent dashboard instances resetting active sends.
    with ThreadingHTTPServer((bind,PORT),Handler) as server:
        DB=core.connect(data/'jobs.sqlite3')
        core.initialize(DB)
        ZOHO=Zoho(config,data)
        print(f'Open {"https://"+PUBLIC_HOST if PUBLIC_HOST else f"http://localhost:{PORT}"} — Ctrl+C to stop.')
        server.timeout=2
        last=0
        try:
            while True:
                if time.monotonic()-last>5:
                    if ZOHO.connected():
                        with LOCK:
                            try: core.process_due(DB,ZOHO)
                            except ValueError: pass
                    last=time.monotonic()
                server.handle_request()
        except KeyboardInterrupt: pass
        finally: DB.close()
if __name__=='__main__': main()
