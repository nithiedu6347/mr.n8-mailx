"""Saved email template, recipient queue, and approved scheduled sending."""
import hashlib
import re
from datetime import datetime, timedelta, timezone

EMAIL = re.compile(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+\Z")
MAX_PDF = 5 * 1024 * 1024
MAX_RECIPIENTS = 200
INTERVAL_MINUTES = 2
OPEN_STATUSES = ("queued", "scheduled", "sending", "failed", "uncertain")


def now():
    return datetime.now(timezone.utc)


def stamp(dt=None):
    return (dt or now()).isoformat(timespec="seconds")


def parse_stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def local_clock(value):
    if not value:
        return "—"
    return parse_stamp(value).astimezone().strftime("%I:%M %p").lstrip("0")


def local_date(value):
    if not value:
        return "—"
    dt = parse_stamp(value).astimezone()
    return dt.strftime("%d %b %Y, ") + dt.strftime("%I:%M %p").lstrip("0")


def clean(value, limit=200):
    value = (value or "").strip()
    if not value or len(value) > limit:
        raise ValueError(f"Enter a value between 1 and {limit} characters.")
    return value


def connect(path):
    import sqlite3
    db = sqlite3.connect(path, check_same_thread=False, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS template (
      id INTEGER PRIMARY KEY CHECK (id=1),
      subject TEXT NOT NULL DEFAULT '',
      body TEXT NOT NULL DEFAULT '',
      resume_name TEXT,
      resume BLOB,
      resume_sha TEXT,
      updated TEXT
    );
    CREATE TABLE IF NOT EXISTS campaign (
      id INTEGER PRIMARY KEY CHECK (id=1),
      status TEXT NOT NULL DEFAULT 'idle',
      approved TEXT,
      interval_minutes INTEGER NOT NULL DEFAULT 2,
      subject TEXT,
      body TEXT,
      resume_name TEXT,
      resume BLOB,
      resume_sha TEXT
    );
    CREATE TABLE IF NOT EXISTS recipients (
      id INTEGER PRIMARY KEY,
      email TEXT NOT NULL UNIQUE,
      status TEXT NOT NULL DEFAULT 'queued',
      scheduled TEXT,
      sent TEXT,
      provider_id TEXT,
      error TEXT,
      created TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY,
      occurred TEXT NOT NULL,
      description TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS send_history (
      id INTEGER PRIMARY KEY,
      email TEXT NOT NULL,
      sent TEXT NOT NULL,
      subject TEXT,
      provider_id TEXT,
      status TEXT NOT NULL DEFAULT 'sent'
    );
    """)
    cols = {row[1] for row in db.execute("PRAGMA table_info(events)")}
    if "app_id" in cols:
        db.execute("ALTER TABLE events RENAME TO events_legacy")
        db.execute("""CREATE TABLE events (
          id INTEGER PRIMARY KEY,
          occurred TEXT NOT NULL,
          description TEXT NOT NULL
        )""")
    with db:
        db.execute("INSERT OR IGNORE INTO template(id,subject,body) VALUES(1,'','')")
        db.execute("INSERT OR IGNORE INTO campaign(id,status,interval_minutes) VALUES(1,'idle',?)", (INTERVAL_MINUTES,))
        db.execute("UPDATE recipients SET status='uncertain', error='Interrupted send. Check Zoho Sent before taking action.' WHERE status='sending'")
        db.execute("UPDATE campaign SET status='paused' WHERE status='sending' AND EXISTS(SELECT 1 FROM recipients WHERE status='uncertain')")
        hist_cols = {row[1] for row in db.execute("PRAGMA table_info(send_history)")}
        if "status" not in hist_cols:
            db.execute("ALTER TABLE send_history ADD COLUMN status TEXT NOT NULL DEFAULT 'sent'")
        backfill_history(db)
        move_sent_recipients(db)


def event(db, description):
    db.execute("INSERT INTO events(occurred,description) VALUES(?,?)", (stamp(), description))


def history_exists(db, email, sent):
    return db.execute(
        "SELECT 1 FROM send_history WHERE email=? AND sent=?",
        (email, sent),
    ).fetchone() is not None


def record_history(db, email, sent, subject=None, provider_id=None, status="sent"):
    if not email or not sent:
        return
    if status == "sent" and history_exists(db, email, sent):
        return
    db.execute(
        "INSERT INTO send_history(email,sent,subject,provider_id,status) VALUES(?,?,?,?,?)",
        (email, sent, subject, provider_id, status),
    )


def move_sent_recipients(db):
    subject = None
    template = db.execute("SELECT subject FROM template WHERE id=1").fetchone()
    if template:
        subject = template["subject"]
    for row in db.execute("SELECT email, sent, provider_id FROM recipients WHERE status='sent'"):
        record_history(db, row["email"], row["sent"] or stamp(), subject, row["provider_id"], "sent")
    db.execute("DELETE FROM recipients WHERE status='sent'")


def backfill_history(db):
    subject = None
    template = db.execute("SELECT subject FROM template WHERE id=1").fetchone()
    if template:
        subject = template["subject"]
    for row in db.execute("SELECT email, sent, provider_id FROM recipients WHERE status='sent' AND sent IS NOT NULL"):
        record_history(db, row["email"], row["sent"], subject, row["provider_id"])
    for row in db.execute("SELECT occurred, description FROM events ORDER BY id"):
        description = row["description"] or ""
        email = None
        if description.startswith("Sent to "):
            email = description[8:].strip().lower()
        elif description.startswith("User confirmed sent to "):
            email = description[23:].strip().lower()
        if email:
            record_history(db, email, row["occurred"], subject)


def list_history(db):
    return db.execute("SELECT * FROM send_history ORDER BY sent DESC, id DESC").fetchall()


def get_template(db):
    return db.execute("SELECT * FROM template WHERE id=1").fetchone()


def get_campaign(db):
    return db.execute("SELECT * FROM campaign WHERE id=1").fetchone()


def template_ready(row):
    return bool(row and row["subject"] and row["body"] and row["resume"] and row["resume_sha"])


def save_template(db, subject, body, name=None, pdf=None):
    subject = clean(subject, 250)
    body = clean(body, 10000)
    if "\n" in subject or "\r" in subject:
        raise ValueError("Subject must be single-line.")
    current = get_template(db)
    resume_name, resume, resume_sha = current["resume_name"], current["resume"], current["resume_sha"]
    if pdf:
        from pathlib import Path
        name = Path((name or "").replace("\\", "/")).name
        if not name.lower().endswith(".pdf") or not pdf.startswith(b"%PDF-") or len(pdf) > MAX_PDF:
            raise ValueError("Choose a PDF resume, up to 5 MB.")
        resume_name, resume, resume_sha = name, pdf, hashlib.sha256(pdf).hexdigest()
    elif not resume:
        raise ValueError("Upload your resume PDF once.")
    campaign = get_campaign(db)
    if campaign["status"] == "sending":
        raise ValueError("Stop sending before changing the saved email.")
    with db:
        db.execute(
            "UPDATE template SET subject=?, body=?, resume_name=?, resume=?, resume_sha=?, updated=? WHERE id=1",
            (subject, body, resume_name, resume, resume_sha, stamp()),
        )
        event(db, "Saved subject, email content and resume")
    return get_template(db)


def parse_emails(text):
    valid, invalid = split_emails(text)
    if invalid:
        raise ValueError(f"Invalid email: {invalid[0]}")
    return valid


def split_emails(text):
    valid, invalid = [], []
    seen_valid, seen_invalid = set(), set()
    for raw in re.split(r"[\s,;]+", text or ""):
        token = raw.strip()
        if not token:
            continue
        email = token.lower()
        if EMAIL.fullmatch(email):
            if email not in seen_valid:
                seen_valid.add(email)
                valid.append(email)
        elif token not in seen_invalid:
            seen_invalid.add(token)
            invalid.append(token)
    if not valid and not invalid:
        raise ValueError("Enter at least one email address.")
    return valid, invalid


def add_recipients(db, text):
    emails, invalid = split_emails(text)
    existing = {r["email"] for r in db.execute("SELECT email FROM recipients")}
    fresh = [email for email in emails if email not in existing]
    total = db.execute("SELECT COUNT(*) AS n FROM recipients").fetchone()["n"]
    if total + len(fresh) > MAX_RECIPIENTS:
        raise ValueError(f"Keep the recipient list at {MAX_RECIPIENTS} addresses or fewer.")
    added = 0
    recorded = stamp()
    with db:
        for email in fresh:
            db.execute(
                "INSERT INTO recipients(email,status,created) VALUES(?,?,?)",
                (email, "queued", recorded),
            )
            added += 1
        for token in invalid:
            record_history(db, token, recorded, status="invalid")
        if invalid:
            event(db, f"Moved {len(invalid)} invalid mail ID(s) to history")
        if added:
            event(db, f"Added {added} recipient(s)")
            if get_campaign(db)["status"] == "sending":
                append_schedule(db)
            else:
                refresh_preview(db)
    skipped = len(emails) - added
    return added, skipped, len(invalid)


def remove_recipient(db, rid):
    row = db.execute("SELECT * FROM recipients WHERE id=?", (rid,)).fetchone()
    if not row:
        raise ValueError("Recipient not found.")
    if row["status"] in ("sending", "sent"):
        raise ValueError("This recipient cannot be removed.")
    campaign = get_campaign(db)
    with db:
        db.execute("DELETE FROM recipients WHERE id=?", (rid,))
        event(db, f"Removed {row['email']}")
        if campaign["status"] != "sending":
            refresh_preview(db)


def list_recipients(db):
    return db.execute("SELECT * FROM recipients ORDER BY id").fetchall()


def queued_recipients(db):
    return db.execute(
        "SELECT * FROM recipients WHERE status IN ('queued','scheduled','failed') ORDER BY id"
    ).fetchall()


def preview_recipients(db):
    return db.execute(
        "SELECT * FROM recipients WHERE status IN ('queued','scheduled') ORDER BY id"
    ).fetchall()


def refresh_preview(db, start=None):
    campaign = get_campaign(db)
    if campaign["status"] == "sending":
        return
    start = start or now()
    rows = preview_recipients(db)
    interval = timedelta(minutes=campaign["interval_minutes"] or INTERVAL_MINUTES)
    for i, row in enumerate(rows):
        db.execute(
            "UPDATE recipients SET status='queued', scheduled=?, error=NULL WHERE id=?",
            (stamp(start + interval * i), row["id"]),
        )


def append_schedule(db):
    campaign = get_campaign(db)
    interval = timedelta(minutes=campaign["interval_minutes"] or INTERVAL_MINUTES)
    last = db.execute(
        "SELECT MAX(scheduled) AS t FROM recipients WHERE status IN ('scheduled','sending') AND scheduled IS NOT NULL"
    ).fetchone()["t"]
    last_sent = db.execute(
        "SELECT MAX(sent) AS t FROM send_history WHERE status='sent' AND sent IS NOT NULL"
    ).fetchone()["t"]
    if last_sent and (not last or last_sent > last):
        last = last_sent
    start = parse_stamp(last) + interval if last else now()
    if start < now():
        start = now()
    queued = db.execute("SELECT * FROM recipients WHERE status='queued' ORDER BY id").fetchall()
    for i, row in enumerate(queued):
        db.execute(
            "UPDATE recipients SET status='scheduled', scheduled=?, error=NULL WHERE id=?",
            (stamp(start + interval * i), row["id"]),
        )


def approve_and_start(db, connected):
    if not connected:
        raise ValueError("Connect Zoho first.")
    template = get_template(db)
    if not template_ready(template):
        raise ValueError("Save the subject, email content and resume first.")
    if hashlib.sha256(template["resume"]).hexdigest() != template["resume_sha"]:
        raise ValueError("Resume integrity mismatch.")
    pending = queued_recipients(db)
    if not pending:
        raise ValueError("Add at least one recipient email.")
    campaign = get_campaign(db)
    if campaign["status"] == "sending":
        raise ValueError("Sending is already in progress.")
    start = now()
    interval = timedelta(minutes=campaign["interval_minutes"] or INTERVAL_MINUTES)
    with db:
        db.execute(
            """UPDATE campaign SET status='sending', approved=?, subject=?, body=?,
               resume_name=?, resume=?, resume_sha=? WHERE id=1""",
            (stamp(start), template["subject"], template["body"], template["resume_name"], template["resume"], template["resume_sha"]),
        )
        for i, row in enumerate(pending):
            db.execute(
                "UPDATE recipients SET status='scheduled', scheduled=?, error=NULL WHERE id=?",
                (stamp(start + interval * i), row["id"]),
            )
        event(db, f"Approved sending to {len(pending)} recipient(s)")


def stop_sending(db):
    campaign = get_campaign(db)
    if campaign["status"] not in ("sending", "paused"):
        raise ValueError("Sending is not in progress.")
    with db:
        db.execute("UPDATE campaign SET status='idle' WHERE id=1")
        db.execute("UPDATE recipients SET status='queued' WHERE status='scheduled'")
        refresh_preview(db)
        event(db, "Stopped remaining scheduled sends")


def get_recipient(db, rid):
    row = db.execute("SELECT * FROM recipients WHERE id=?", (rid,)).fetchone()
    if not row:
        raise ValueError("Recipient not found.")
    return row


def due_recipient(db, at=None):
    campaign = get_campaign(db)
    if campaign["status"] != "sending":
        return None
    return db.execute(
        "SELECT * FROM recipients WHERE status='scheduled' AND scheduled<=? ORDER BY scheduled, id LIMIT 1",
        (stamp(at),),
    ).fetchone()


def process_due(db, provider, at=None):
    row = due_recipient(db, at)
    if not row:
        remaining = db.execute("SELECT COUNT(*) AS n FROM recipients WHERE status IN ('scheduled','sending')").fetchone()["n"]
        if get_campaign(db)["status"] == "sending" and remaining == 0:
            with db:
                db.execute("UPDATE campaign SET status='idle' WHERE id=1")
                event(db, "Scheduled sending finished")
        return 0
    send_recipient(db, row["id"], provider)
    return 1


def send_recipient(db, rid, provider):
    campaign = get_campaign(db)
    row = get_recipient(db, rid)
    if campaign["status"] != "sending" or row["status"] != "scheduled":
        raise ValueError("This recipient is not ready to send.")
    if hashlib.sha256(campaign["resume"]).hexdigest() != campaign["resume_sha"]:
        raise ValueError("Resume integrity mismatch.")
    message = {
        "kind": "initial",
        "email": row["email"],
        "subject": campaign["subject"],
        "body": campaign["body"],
        "resume_name": campaign["resume_name"],
        "resume": campaign["resume"],
    }
    with db:
        if db.execute("UPDATE recipients SET status='sending' WHERE id=? AND status='scheduled'", (rid,)).rowcount != 1:
            raise ValueError("Message already in progress.")
    try:
        payload = provider.prepare(message)
    except Exception:
        with db:
            db.execute(
                "UPDATE recipients SET status='failed', error='Preparation failed; no final send attempted.' WHERE id=?",
                (rid,),
            )
            db.execute("UPDATE campaign SET status='paused' WHERE id=1")
            event(db, f"Send preparation failed for {row['email']}")
        raise ValueError("Could not prepare send. Check Zoho connection and configuration.")
    try:
        provider_id = provider.deliver(payload)
    except Exception:
        with db:
            db.execute(
                "UPDATE recipients SET status='uncertain', error='Delivery result unconfirmed. Check Zoho Sent; do not resend automatically.' WHERE id=?",
                (rid,),
            )
            db.execute("UPDATE campaign SET status='paused' WHERE id=1")
            event(db, f"Send result unconfirmed for {row['email']}")
        raise ValueError("Send result unconfirmed. Check Zoho Sent before acting.")
    with db:
        sent_at = stamp()
        record_history(db, row["email"], sent_at, campaign["subject"], provider_id, "sent")
        db.execute("DELETE FROM recipients WHERE id=?", (rid,))
        event(db, f"Sent to {row['email']}")
        leftover = db.execute("SELECT COUNT(*) AS n FROM recipients WHERE status IN ('scheduled','sending')").fetchone()["n"]
        if leftover == 0:
            db.execute("UPDATE campaign SET status='idle' WHERE id=1")
            event(db, "Scheduled sending finished")


def retry_failed(db):
    campaign = get_campaign(db)
    failed = db.execute("SELECT COUNT(*) AS n FROM recipients WHERE status='failed'").fetchone()["n"]
    if not failed:
        raise ValueError("No failed sends to retry.")
    if campaign["status"] == "sending":
        raise ValueError("Wait until sending is paused or stopped.")
    with db:
        db.execute("UPDATE recipients SET status='queued', error=NULL WHERE status='failed'")
        refresh_preview(db)
        event(db, "Queued failed recipients for another approved send")


def reconcile(db, rid, was_sent):
    row = get_recipient(db, rid)
    if row["status"] != "uncertain":
        raise ValueError("Only uncertain sends can be reconciled.")
    with db:
        if was_sent:
            sent_at = stamp()
            record_history(db, row["email"], sent_at, get_campaign(db)["subject"], row["provider_id"], "sent")
            db.execute("DELETE FROM recipients WHERE id=?", (rid,))
            event(db, f"User confirmed sent to {row['email']}")
        else:
            db.execute(
                "UPDATE recipients SET status='queued', scheduled=NULL, error=NULL WHERE id=?",
                (rid,),
            )
            event(db, f"User confirmed not sent to {row['email']}; approval required again")
        if get_campaign(db)["status"] == "paused":
            uncertain = db.execute("SELECT COUNT(*) AS n FROM recipients WHERE status='uncertain'").fetchone()["n"]
            if uncertain == 0:
                db.execute("UPDATE campaign SET status='idle' WHERE id=1")
                refresh_preview(db)


def clear_sent(db):
    campaign = get_campaign(db)
    if campaign["status"] == "sending":
        raise ValueError("Stop sending before clearing sent recipients.")
    with db:
        deleted = db.execute("DELETE FROM recipients WHERE status='sent'").rowcount
        if deleted:
            event(db, f"Cleared {deleted} sent recipient(s)")
            refresh_preview(db)
    return deleted


def counts(db):
    rows = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) n FROM recipients GROUP BY status")}
    return {
        "recipients": db.execute("SELECT COUNT(*) AS n FROM recipients").fetchone()["n"],
        "queued": rows.get("queued", 0) + rows.get("scheduled", 0),
        "sent": db.execute("SELECT COUNT(*) AS n FROM send_history WHERE status='sent' OR status IS NULL").fetchone()["n"],
        "attention": rows.get("failed", 0) + rows.get("uncertain", 0),
    }
