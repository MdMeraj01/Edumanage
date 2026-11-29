"""Messages to a group: a batch, all students (or one class), students with overdue fees, or all teachers.

Every message goes to the people's bell (those who have a login) and is stored with each person's own text. Email is
optional (when the server has MAIL_SERVER set). For everyone else there is a WhatsApp link per person with the text already
filled in, because most parents are reached on WhatsApp and no SMS / WhatsApp gateway is connected.

Placeholders in the text: {student}, {class}, {amount_due}, {institute}.
"""
import re
from decimal import Decimal
from urllib.parse import quote
from flask import current_app
from extensions import db
from app.models import (Message, MessageRecipient, Student, Teacher, Batch, FeeDue, Institute, MESSAGE_AUDIENCES)
from app.services import email_service, homework_service, notification_service
from app.services.audit_service import log_action
from app.services.parent_service import phone_key
from app.utils.date_utils import local_now

KINDS = dict(MESSAGE_AUDIENCES)
MAX_RECIPIENTS = 15000
INSERT_CHUNK = 1000
PLACEHOLDERS = {"student": "student's name", "class": "student's class", "amount_due": "overdue fee amount",
                "institute": "institute name"}
DUES_TEMPLATE = ("Dear parent, a fee of ₹{amount_due} for {student} ({class}) is overdue at {institute}. "
                 "Please pay at the earliest. Thank you.")


def personalise(template, values):
    """Replace only the known placeholders; anything else in braces stays as typed."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), template)


def money(amount):
    amount = Decimal(amount)
    return f"{amount:,.0f}" if amount == amount.to_integral() else f"{amount:,.2f}"


def wa_link(phone, text):
    key = phone_key(phone)
    if len(key) < 10:
        return None
    return f"https://wa.me/{current_app.config.get('DEFAULT_COUNTRY_CODE', '91')}{key}?text={quote(text or '')}"


# ---------------------------------------------------------------- who gets it
def _student_side(students, institute, extra=None):
    """One recipient per student: contact = guardian, bell = the student's and parents' logins."""
    from app.services.notification_service import student_side_recipients
    logins = {}
    for uid, sid, _ in student_side_recipients([s.id for s in students]):
        logins.setdefault(sid, set()).add(uid)
    out = []
    for s in sorted(students, key=lambda x: (x.full_name or "").lower()):
        values = {"student": s.full_name, "class": s.class_name or "", "institute": institute,
                  "amount_due": (extra or {}).get(s.id, "")}
        out.append({"student_id": s.id, "name": s.full_name, "phone": s.guardian_phone or s.phone,
                    "email": s.guardian_email or s.email, "values": values, "user_ids": logins.get(s.id, set())})
    return out


def resolve_audience(kind, branch, batch_id=None, class_name=None):
    """(label, [recipient dicts]) for the chosen audience in one branch."""
    if kind not in KINDS:
        raise ValueError("Choose who to send to.")
    inst = Institute.query.first()
    institute = inst.name if inst else "the institute"
    if kind == "batch":
        batch = db.session.get(Batch, batch_id) if batch_id else None
        if batch is None or batch.branch_id != branch.id:
            raise ValueError("Choose a batch of this branch.")
        return f"Batch {batch.name}", _student_side(homework_service.batch_students(batch), institute)
    if kind == "students":
        q = Student.query.filter(Student.branch_id == branch.id, Student.status == "active")
        label = "All students"
        if class_name:
            q = q.filter(Student.class_name == class_name)
            label = f"Class {class_name}"
        return label, _student_side(q.all(), institute)
    if kind == "dues":
        dues = (FeeDue.query.filter(FeeDue.branch_id == branch.id, FeeDue.status.in_(("pending", "partial")),
                                    FeeDue.due_date < local_now().date()).all())
        owed = {}
        for d in dues:
            if d.balance > 0:
                owed[d.student_id] = owed.get(d.student_id, Decimal("0")) + d.balance
        students = Student.query.filter(Student.id.in_(list(owed) or [0]), Student.status == "active").all()
        return "Students with overdue fees", _student_side(students, institute, {i: money(v) for i, v in owed.items()})
    teachers = Teacher.query.filter(Teacher.branch_id == branch.id, Teacher.status == "active").order_by(Teacher.full_name).all()
    return "All teachers", [{"student_id": None, "name": t.full_name, "phone": t.phone, "email": t.email,
                             "values": {"student": t.full_name, "class": "", "institute": institute, "amount_due": ""},
                             "user_ids": {t.user_id} if t.user_id else set()} for t in teachers]


# ---------------------------------------------------------------- sending
def send_message(user, branch, kind, subject, body, send_email=False, batch_id=None, class_name=None):
    subject = (subject or "").strip()
    body = (body or "").strip()
    if not subject:
        raise ValueError("Give the message a short subject.")
    if len(subject) > 150:
        raise ValueError("The subject is too long (maximum 150 characters).")
    if not body:
        raise ValueError("Write the message.")
    if len(body) > 1000:
        raise ValueError("The message is too long (maximum 1000 characters).")
    if send_email and not email_service.configured():
        raise ValueError("Email is not set up on this server. Untick “Also send by email”, or set MAIL_SERVER in .env.")
    label, people = resolve_audience(kind, branch, batch_id, class_name)
    if not people:
        raise ValueError("No one matches this audience right now.")
    if len(people) > MAX_RECIPIENTS:
        raise ValueError(f"That is {len(people)} people. Send to a smaller group (maximum {MAX_RECIPIENTS}).")

    msg = Message(branch_id=branch.id, subject=subject, body=body, audience_kind=kind, audience_label=label[:150],
                  send_email=bool(send_email), recipient_count=len(people), created_by=user.id)
    db.session.add(msg)
    db.session.flush()
    mails, mail_idx, rec_rows, notif_rows, in_app = [], [], [], [], 0
    for p in people:
        text = personalise(body, p["values"])
        row = {"message_id": msg.id, "student_id": p["student_id"], "name": p["name"], "phone": p["phone"],
               "email": p["email"], "body": text, "in_app": False, "email_status": None}
        if p["user_ids"]:
            targets = [uid for uid in set(p["user_ids"]) if uid != user.id]
            if targets:
                for uid in targets:
                    notif_rows.append((uid, "message", subject, text, None))
                row["in_app"] = True
                in_app += 1
        if send_email and p["email"]:
            mails.append((p["email"], subject, text))
            mail_idx.append(len(rec_rows))
        rec_rows.append(row)

    if notif_rows:
        notification_service.queue_many(notif_rows)

    sync_email = bool(mails) and (len(mails) <= 25 or current_app.config.get("TESTING"))
    if mails and sync_email:
        for idx, ok in zip(mail_idx, email_service.send_many(mails)):
            rec_rows[idx]["email_status"] = "sent" if ok else "failed"
    for i in range(0, len(rec_rows), INSERT_CHUNK):
        db.session.bulk_insert_mappings(MessageRecipient, rec_rows[i:i + INSERT_CHUNK])

    msg.in_app_count = in_app
    msg.email_sent = sum(1 for r in rec_rows if r["email_status"] == "sent")
    msg.email_failed = sum(1 for r in rec_rows if r["email_status"] == "failed")
    log_action("message_send", "messages", msg.id, f"{subject} -> {label} ({len(people)})", user=user)
    notification_service.commit_and_push()

    if mails and not sync_email:
        import threading
        app = current_app._get_current_object()
        msg_id = msg.id
        def _send_emails_bg():
            with app.app_context():
                try:
                    outcomes = email_service.send_many(mails)
                    m_obj = db.session.get(Message, msg_id)
                    if m_obj:
                        m_obj.email_sent = sum(1 for ok in outcomes if ok)
                        m_obj.email_failed = sum(1 for ok in outcomes if not ok)
                        db.session.commit()
                except Exception:
                    db.session.rollback()
                    app.logger.exception("Background bulk email send failed")
                finally:
                    db.session.remove()
        threading.Thread(target=_send_emails_bg, daemon=True, name="mail-bulk").start()

    return msg
