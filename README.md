# Zoho Mail Job Assistant

A single-user, local Python dashboard for sending one saved job email to the recruiter addresses you add. Save the subject, email content and resume once, then enter only the mail IDs that should receive it.

## What is included

- Three tabs: **Subject & mail content**, **Recipients**, and **History**
- One saved subject, email body and PDF resume, reused for every recipient
- Recipient list with a review table of mail ID and sending time
- History of sent mail and invalid mail IDs, with the date and status, kept after refresh
- Explicit **Approve & Start Sending**; emails then go out 2 minutes apart
- Zoho OAuth authorization-code flow, limited scopes and encrypted refresh token
- SQLite history, Zoho send result and provider message ID when returned
- Cautious recovery of interrupted or ambiguous sends

This project does not scrape recruiter contacts, measure opens, check inbox replies, or guarantee delivery. Use only relevant recruiter contacts you are authorized to contact.

## 1. Run locally (Windows PowerShell)

Install Python 3.11 or newer from https://www.python.org/downloads/ and extract this ZIP.

Open a terminal in the extracted folder containing app.py:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.toml config.toml
.\.venv\Scripts\python.exe app.py
```

Using the venv Python executable directly avoids PowerShell activation-policy errors. Open **http://localhost:8765** in your browser. No Zoho credentials are needed to save the email and review recipients.

Linux/macOS:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp config.example.toml config.toml
.venv/bin/python app.py
```

## 2. Create your Zoho OAuth client

1. Determine your Zoho data center using the URL of your signed-in mailbox. India commonly uses mail.zoho.in; some Indian users use the US or other data center.
2. For India visit https://api-console.zoho.in/ (US: https://api-console.zoho.com/); sign in directly on Zoho.
3. Create a **Server-based Applications** client. Enter a descriptive name, use `http://localhost:8765` as the homepage, and register this exact authorized redirect URI:
   `http://localhost:8765/oauth/callback`
4. Copy the Client ID and Client Secret from your Zoho console into your **local** config.toml. Never paste them into ChatGPT or commit them to Git.

Example (placeholders only):

```toml
region = "IN"
client_id = "YOUR_CLIENT_ID"
client_secret = "YOUR_CLIENT_SECRET"
from_address = "your-real-zoho-email@example.com"
redirect_uri = "http://localhost:8765/oauth/callback"
```

Supported region codes: IN, US, EU, AU, JP. Use your actual mailbox's region. Use the primary sender address associated with the authorized account. Some plans or organization policies may restrict API access; contact your administrator if needed.

5. Restart the application, click **Connect Zoho**, and approve the requested permissions on the real Zoho domain.
6. The app verifies the account matches your configured sender. It stores an encrypted refresh token and automatically renews expired access tokens. No mailbox password is required.

Scopes:
- `ZohoMail.accounts.READ`: find the authorized mailbox's account ID.
- `ZohoMail.messages.CREATE`: upload resumes and create/send emails.

The app does not request inbox read permission. If local OAuth redirection is blocked by policy or the data-center console, do not bypass the security check; verify your registered URL and account administrator settings.

## Host on Render

1. Push this project to GitHub. Do not commit `config.toml` or the `data/` folder.
2. Create a Render **Web Service** from the repo. Use Python 3, build command `pip install -r requirements.txt`, and start command `python app.py`.
3. Use a paid instance with a persistent disk mounted at `/var/data`, and set `DATA_DIR=/var/data`. The free plan sleeps and cannot keep the resume, History, or Zoho login.
4. Set these environment variables: `ZOHO_REGION`, `ZOHO_CLIENT_ID`, `ZOHO_CLIENT_SECRET`, `ZOHO_FROM_ADDRESS`, `ZOHO_REDIRECT_URI`, `APP_PASSWORD`, and `DATA_DIR`.
5. After Render shows the site URL, set `ZOHO_REDIRECT_URI` to `https://YOUR-RENDER-URL/oauth/callback` and add that same URI in the Zoho API console. Keep the localhost URI for local use.
6. Open the Render URL, sign in with `APP_PASSWORD`, then click **Connect Zoho**.

## 3. First safe test

Before sending to real recruiters, add a second email inbox that you own. Use a non-sensitive test PDF.

1. Open **Subject & mail content**. Enter the subject and email content, upload the resume, and click **Save email content**.
2. Open **Recipients**. Paste the mail IDs, one per line, and click **Add recipients**.
3. Review the table: each recipient has a sending time, 2 minutes after the previous one.
4. Click **Approve & Start Sending** only when ready. The app uses the saved subject, content and resume.
5. Keep the dashboard running until the scheduled sends finish. You can click **Stop remaining sends** at any time.
6. Open **History** to see sent mail with status **sent**, and invalid mail IDs with status **invalid mail**. Sent recipients leave the Recipients list automatically.
7. Check Zoho's Sent folder and your own test inbox. Verify the correct attachment, subject and body.
8. Only after successful live testing add real recruiter addresses.

No test messages are sent by this project's unit tests.

## 4. Sending schedule

After you approve, the first email is sent immediately and each later recipient is sent 2 minutes after the previous one. The dashboard must stay running for those later sends. If a send result is unclear, that recipient becomes **uncertain** and remaining sends pause. Inspect Zoho's Sent folder and confirm whether it was sent. Never resend merely because a network timeout occurred.

Sent status means Zoho returned success, not guaranteed delivery or that a recipient opened it.

## 5. Storage and security

- The web server binds only to IPv4 loopback; never expose it publicly or proxy it to the internet. No multi-user login is provided.
- OAuth tokens and authorization codes are not printed in request logs. OAuth uses a short-lived one-time state, explicit confirmation, and regional HTTPS endpoints.
- The refresh token is encrypted using Fernet. The key and encrypted token are both stored in the local `data/` folder: OS account permissions are the main protection against local access. Access tokens are held in memory.
- `config.toml` contains your OAuth client secret; protect it with your OS permissions. On Windows, restrict the project directory to your account. The database contains the PDF, recipient addresses and email history in plaintext: keep the entire directory private and secure your backups.
- Forms require a CSRF token; loopback host and origin checks are enforced. Do not share your local session with others.
- Disconnect locally removes the saved refresh token. To revoke access server-side, also remove the app from your Zoho account's connected apps/security settings.
- No tracking pixels, credential logging or third-party AI transmissions are implemented. Nothing is sent until you approve the recipient list.

## 6. Architecture

```
Browser dashboard (127.0.0.1:8765)
        | local forms + CSRF
        v
app.py  ---> core.py ---> SQLite template, recipients, resume BLOB
        |        |
        |        +-- approved send queue, 2 minutes apart
        v
zoho.py ---> Regional Zoho OAuth / Mail REST APIs
```

Files:
- app.py — HTML interface, configuration, local web server, scheduler
- core.py — saved template, recipient queue, approval and scheduled sending
- zoho.py — OAuth, refresh token encryption, account lookup, upload and send
- config.example.toml — safe configuration template
- requirements.txt — dependency list
- tests/test_workflow.py — workflow unit tests and mocked Zoho API contract tests
- .gitignore — excludes secrets and local data

## 7. Tests

Windows:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Linux/macOS:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Tests cover saved template reuse, recipient schedule, approval, stop, duplicate skipping, attachment validation, uncertain send, restart recovery, mocked OAuth token encryption and attachment/send payload. They do not require a Zoho account or issue any actual API calls. Live authorization and send require your Zoho credentials and have not been tested.

## Official API references

- https://www.zoho.com/developer/oauth/web-server-apps/get-authorization-code.html
- https://www.zoho.com/developer/oauth/web-server-apps/refresh-access-token.html
- https://www.zoho.com/mail/help/api/getting-started-with-api.html
- https://www.zoho.com/mail/help/api/get-all-users-accounts.html
- https://www.zoho.com/mail/help/api/post-upload-attachments.html
- https://www.zoho.com/mail/help/api/post-send-email-attachment.html
