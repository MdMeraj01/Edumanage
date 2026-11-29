"""Enquiries (leads) before an admission application exists.

Flow: New -> Contacted -> Visit / demo planned -> Admitted (an admission application is created from the enquiry),
or Lost (with a reason). Every contact attempt is a note in the enquiry's history, and every open enquiry always has a
next follow-up date so no lead is forgotten. The same phone number cannot be entered twice while its enquiry is open.
"""
import re
from datetime import date, datetime, timedelta
from sqlalchemy import func, case, and_
from extensions import db
from app.models import Enquiry, EnquiryNote, ENQUIRY_SOURCES, CONTACT_MODES, OPEN_ENQUIRY
from app.services import notification_service as notes_svc
from app.services.audit_service import log_action
from app.services.parent_service import phone_key
from app.utils.branch_access import scope_to_branch
from app.utils.date_utils import local_now

SOURCES = dict(ENQUIRY_SOURCES)
MODES = dict(CONTACT_MODES)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def today():
    return local_now().date()


def _text(value, limit, label, required=False):
    v = (value or "").strip()
    if required and not v:
        raise ValueError(f"{label} is required.")
    if len(v) > limit:
        raise ValueError(f"{label} is too long (maximum {limit} characters).")
    return v or None


def _clean(data, public=False):
    out = {
        "student_name": _text(data.get("student_name"), 120, "Student name", required=True),
        "guardian_name": _text(data.get("guardian_name"), 120, "Parent / guardian name"),
        "phone": _text(data.get("phone"), 20, "Phone number", required=True),
        "email": _text(data.get("email"), 120, "Email"),
        "class_interest": _text(data.get("class_interest"), 80, "Class or course"),
        "notes": _text(data.get("notes"), 2000, "Notes"),
    }
    if len(phone_key(out["phone"])) < 10:
        raise ValueError("Enter a phone number with at least 10 digits.")
    if out["email"] and not EMAIL_RE.match(out["email"]):
        raise ValueError("This email address does not look right.")
    source = (data.get("source") or "").strip() or ("website" if public else "walk_in")
    if source not in SOURCES:
        raise ValueError("Choose where the enquiry came from.")
    out["source"] = source
    return out


def find_open_duplicate(branch_id, phone, exclude_id=None):
    q = Enquiry.query.filter(Enquiry.branch_id == branch_id, Enquiry.phone_key == phone_key(phone),
                             Enquiry.status.in_(OPEN_ENQUIRY))
    if exclude_id:
        q = q.filter(Enquiry.id != exclude_id)
    return q.first()


def _follow_up(value, default_days=1):
    """A blank follow-up date becomes tomorrow, so a new lead is never left without one."""
    if value is None:
        return today() + timedelta(days=default_days)
    if value < today():
        raise ValueError("The follow-up date cannot be in the past.")
    return value


def create_enquiry(user, branch_id, data, next_follow_up=None, allow_duplicate=False):
    clean = _clean(data)
    dup = find_open_duplicate(branch_id, clean["phone"])
    if dup and not allow_duplicate:
        raise ValueError(f"This phone number already has an open enquiry ({dup.reference}, {dup.student_name}). "
                         f"Open that one and add a note, or tick “Save anyway”.")
    enq = Enquiry(branch_id=branch_id, phone_key=phone_key(clean["phone"]), next_follow_up=_follow_up(next_follow_up),
                  created_by=user.id if user else None, **clean)
    db.session.add(enq)
    db.session.flush()
    log_action("enquiry_create", "enquiries", enq.id, f"{enq.reference} {enq.student_name}", user=user)
    db.session.commit()
    notes_svc.safely(_announce_new, enq)
    return enq


def _announce_new(enq):
    notes_svc.notify(notes_svc.branch_admin_user_ids(enq.branch_id), "enquiry", f"New enquiry: {enq.student_name}",
                     f"{enq.class_interest or 'Class not given'} · {enq.phone} · {enq.source_label}",
                     f"/enquiries/{enq.id}", exclude=[enq.created_by])


def submit_public(branch, data):
    """The website form. A repeat enquiry from the same phone adds a note instead of a second lead. Returns the enquiry."""
    clean = _clean(data, public=True)
    clean["source"] = "website"
    dup = find_open_duplicate(branch.id, clean["phone"])
    if dup:
        db.session.add(EnquiryNote(enquiry_id=dup.id, mode="other", note="Enquired again through the website form."))
        dup.next_follow_up = today()
        db.session.commit()
        return dup
    enq = Enquiry(branch_id=branch.id, phone_key=phone_key(clean["phone"]), next_follow_up=today() + timedelta(days=1),
                  created_by=None, **clean)
    db.session.add(enq)
    db.session.flush()
    log_action("enquiry_create", "enquiries", enq.id, f"{enq.reference} (website)", user=None)
    db.session.commit()
    notes_svc.safely(_announce_new, enq)
    return enq


def update_enquiry(enq, user, data, next_follow_up=None, allow_duplicate=False):
    if enq.status in ("converted",):
        raise ValueError("This enquiry is already admitted. It cannot be edited.")
    clean = _clean(data)
    dup = find_open_duplicate(enq.branch_id, clean["phone"], exclude_id=enq.id)
    if dup and enq.is_open and not allow_duplicate:
        raise ValueError(f"Another open enquiry uses this phone number ({dup.reference}, {dup.student_name}).")
    for k, v in clean.items():
        setattr(enq, k, v)
    enq.phone_key = phone_key(enq.phone)
    if enq.is_open:
        enq.next_follow_up = _follow_up(next_follow_up) if next_follow_up else enq.next_follow_up
    log_action("enquiry_edit", "enquiries", enq.id, enq.reference, user=user)
    db.session.commit()
    return enq


def add_note(enq, user, mode, note, next_follow_up=None, status_after=None):
    if enq.status == "converted":
        raise ValueError("This enquiry is already admitted.")
    if enq.status == "lost":
        raise ValueError("This enquiry is marked lost. Reopen it first.")
    if mode not in MODES:
        raise ValueError("Choose how you contacted them.")
    note = _text(note, 1000, "Note", required=True)
    if len(note) < 2:
        raise ValueError("Write what happened.")
    if status_after not in (None, "", "contacted", "visit"):
        raise ValueError("Choose Contacted or Visit / demo planned.")
    follow = None
    if next_follow_up is not None:
        if next_follow_up < today():
            raise ValueError("The follow-up date cannot be in the past.")
        follow = next_follow_up
    db.session.add(EnquiryNote(enquiry_id=enq.id, mode=mode, note=note, created_by=user.id))
    enq.status = status_after or ("contacted" if enq.status == "new" else enq.status)
    enq.next_follow_up = follow
    log_action("enquiry_note", "enquiries", enq.id, f"{enq.reference}: {mode}", user=user)
    db.session.commit()


def mark_lost(enq, user, reason):
    if not enq.is_open:
        raise ValueError("Only open enquiries can be marked lost.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise ValueError("Write why the enquiry was lost.")
    enq.status, enq.lost_reason, enq.closed_at, enq.next_follow_up = "lost", reason[:200], datetime.utcnow(), None
    log_action("enquiry_lost", "enquiries", enq.id, f"{enq.reference}: {reason[:80]}", user=user)
    db.session.commit()


def reopen(enq, user):
    if enq.status != "lost":
        raise ValueError("Only lost enquiries can be reopened.")
    if find_open_duplicate(enq.branch_id, enq.phone, exclude_id=enq.id):
        raise ValueError("Another open enquiry already uses this phone number.")
    enq.status = "contacted" if enq.followups else "new"
    enq.lost_reason, enq.closed_at, enq.next_follow_up = None, None, today() + timedelta(days=1)
    log_action("enquiry_reopen", "enquiries", enq.id, enq.reference, user=user)
    db.session.commit()


def link_admission(enquiry_id, admission, user):
    """Called when an admission application was made from an enquiry. Quietly ignores a bad or foreign id."""
    enq = db.session.get(Enquiry, enquiry_id) if enquiry_id else None
    if enq is None or enq.branch_id != admission.branch_id or enq.status == "converted":
        return None
    enq.status, enq.admission_id, enq.closed_at, enq.next_follow_up = "converted", admission.id, datetime.utcnow(), None
    enq.lost_reason = None
    db.session.add(EnquiryNote(enquiry_id=enq.id, mode="other", created_by=user.id,
                               note=f"Admission application {admission.reference} created."))
    log_action("enquiry_converted", "enquiries", enq.id, f"{enq.reference} -> {admission.reference}", user=user)
    db.session.commit()
    return enq


def delete_enquiry(enq, user):
    if enq.status == "converted":
        raise ValueError("An admitted enquiry is part of the admission record and cannot be deleted.")
    log_action("enquiry_delete", "enquiries", enq.id, f"{enq.reference} {enq.student_name}", user=user)
    db.session.delete(enq)
    db.session.commit()


# ---------------------------------------------------------------- lists and numbers
def list_query(user, status="open", source="", q="", due="", branch_id=None):
    query = scope_to_branch(Enquiry.query, Enquiry)
    if branch_id and user.is_owner:
        query = query.filter(Enquiry.branch_id == branch_id)
    if status == "open":
        query = query.filter(Enquiry.status.in_(OPEN_ENQUIRY))
    elif status in ("new", "contacted", "visit", "converted", "lost"):
        query = query.filter(Enquiry.status == status)
    if source in SOURCES:
        query = query.filter(Enquiry.source == source)
    if due == "today":
        query = query.filter(Enquiry.status.in_(OPEN_ENQUIRY), Enquiry.next_follow_up == today())
    elif due == "overdue":
        query = query.filter(Enquiry.status.in_(OPEN_ENQUIRY), Enquiry.next_follow_up < today())
    elif due == "none":
        query = query.filter(Enquiry.status.in_(OPEN_ENQUIRY), Enquiry.next_follow_up.is_(None))
    if q:
        like = f"%{q}%"
        query = query.filter(db.or_(Enquiry.student_name.ilike(like), Enquiry.guardian_name.ilike(like),
                                    Enquiry.phone.ilike(like)))
    return query


def stats(user, branch_id=None):
    base = scope_to_branch(Enquiry.query, Enquiry)
    if branch_id and user.is_owner:
        base = base.filter(Enquiry.branch_id == branch_id)
    now_utc = datetime.utcnow()
    week_ago = now_utc - timedelta(days=7)
    month_ago = now_utc - timedelta(days=30)
    day_now = today()
    is_open = Enquiry.status.in_(OPEN_ENQUIRY)
    open_n, due_n, over_n, new_n, won_n, lost_n = base.with_entities(
        func.coalesce(func.sum(case((is_open, 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(is_open, Enquiry.next_follow_up == day_now), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(is_open, Enquiry.next_follow_up < day_now), 1), else_=0)), 0),
        func.coalesce(func.sum(case((Enquiry.created_at >= week_ago, 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(Enquiry.status == "converted", Enquiry.closed_at >= month_ago), 1), else_=0)), 0),
        func.coalesce(func.sum(case((and_(Enquiry.status == "lost", Enquiry.closed_at >= month_ago), 1), else_=0)), 0),
    ).one()
    won, lost = int(won_n), int(lost_n)
    return {"open": int(open_n), "due_today": int(due_n), "overdue": int(over_n),
            "new_week": int(new_n), "won_month": won, "lost_month": lost,
            "win_rate": round(won * 100 / (won + lost)) if (won + lost) else None}


def due_counts_for_branch(branch_id):
    """Small numbers for a dashboard card."""
    open_q = Enquiry.query.filter(Enquiry.branch_id == branch_id, Enquiry.status.in_(OPEN_ENQUIRY))
    return {"due_today": open_q.filter(Enquiry.next_follow_up == today()).count(),
            "overdue": open_q.filter(Enquiry.next_follow_up < today()).count(),
            "open": open_q.count()}


def export_rows(enquiries):
    headers = ["Reference", "Date", "Student", "Parent / guardian", "Phone", "Email", "Class / course", "Source", "Status",
               "Next follow-up", "Branch", "Lost reason"]
    rows = [[e.reference, e.created_at.strftime("%Y-%m-%d"), e.student_name, e.guardian_name or "", e.phone,
             e.email or "", e.class_interest or "", e.source_label, e.status_label,
             e.next_follow_up.strftime("%Y-%m-%d") if e.next_follow_up else "", e.branch.name, e.lost_reason or ""]
            for e in enquiries]
    return headers, rows
