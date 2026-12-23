"""In-app notifications (the bell).

`notify*` only add rows (the caller commits). `safely(...)` is for hooks in other modules: it runs the notify code and
commits on its own, and a failure there can never undo or break the real action that was already saved.
"""
from datetime import datetime
import time
from flask import current_app
from extensions import db
from app.models import Notification, User, Role, Student, Parent, StudentParent


_UNREAD_CACHE = {}
_UNREAD_TTL = 15.0


def invalidate_unread(user_id=None):
    if user_id is None:
        _UNREAD_CACHE.clear()
    else:
        _UNREAD_CACHE.pop(user_id, None)


BULK_THRESHOLD = 200
INSERT_CHUNK = 1000


def _clip(text, n):
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def queue_many(rows):
    """rows = [(user_id, kind, title, body, link)]. Uses fast chunked bulk inserts above 200 rows."""
    if not rows:
        return 0
    if len(rows) <= BULK_THRESHOLD:
        made = []
        for uid, kind, title, body, link in rows:
            n = Notification(user_id=uid, kind=kind, title=_clip(title, 150), body=_clip(body, 300) or None, link=link or None)
            db.session.add(n)
            made.append(n)
        db.session.flush()                                   # ids are needed for the push (tap -> mark read -> open)
        pending = db.session.info.setdefault("pending_push", [])
        pending.extend({"id": n.id, "user_id": n.user_id, "kind": n.kind, "title": n.title, "body": n.body, "link": n.link}
                       for n in made)
        for uid, _, _, _, _ in rows:
            invalidate_unread(uid)
        return len(made)

    now = datetime.utcnow()
    mappings = []
    grouped = {}
    for uid, kind, title, body, link in rows:
        t = _clip(title, 150)
        b = _clip(body, 300) or None
        lnk = link or None
        mappings.append({"user_id": uid, "kind": kind, "title": t, "body": b, "link": lnk, "is_read": False, "created_at": now})
        grouped.setdefault((kind, t, b, lnk), []).append(uid)

    for i in range(0, len(mappings), INSERT_CHUNK):
        db.session.bulk_insert_mappings(Notification, mappings[i:i + INSERT_CHUNK])
    db.session.flush()

    batches = db.session.info.setdefault("pending_push_batches", [])
    for (kind, t, b, lnk), uids in grouped.items():
        batches.append({"user_ids": uids, "kind": kind, "title": t, "body": b, "link": lnk})
    for uid, _, _, _, _ in rows:
        invalidate_unread(uid)
    return len(mappings)


def _queue(rows):
    return queue_many(rows)


def notify(user_ids, kind, title, body=None, link=None, exclude=()):
    """One notification per distinct user id. Returns how many were added. The caller commits (or uses `safely`)."""
    ids = sorted({i for i in user_ids if i} - set(exclude))
    return _queue([(uid, kind, title, body, link) for uid in ids])


def student_side_recipients(student_ids):
    """[(user_id, student_id, 'student' | 'parent')] for students that have a login and parents that have a login."""
    ids = list({i for i in student_ids if i})
    if not ids:
        return []
    out = []
    for i in range(0, len(ids), INSERT_CHUNK):
        chunk = ids[i:i + INSERT_CHUNK]
        for uid, sid in db.session.query(Student.user_id, Student.id).filter(
                Student.id.in_(chunk), Student.user_id.isnot(None)).all():
            out.append((uid, sid, "student"))
        for uid, sid in (db.session.query(Parent.user_id, StudentParent.student_id)
                         .join(StudentParent, StudentParent.parent_id == Parent.id)
                         .filter(StudentParent.student_id.in_(chunk), Parent.user_id.isnot(None)).all()):
            out.append((uid, sid, "parent"))
    return out


def notify_student_side(student_ids, kind, title, body, student_link, parent_link, exclude=(), roles=("student", "parent")):
    """Students and/or their parents. Links may contain {sid} (the student's id) - parents need it to open the right child.
    `body` may be a text or a function(student_id) -> text, for a message that names the child."""
    skip = set(exclude)
    rows = []
    for uid, sid, role in student_side_recipients(student_ids):
        if role not in roles or uid in skip:
            continue
        link = (student_link if role == "student" else parent_link)
        link = link.format(sid=sid) if link else None
        text = body(sid) if callable(body) else body
        rows.append((uid, kind, title(sid, role) if callable(title) else title, text, link))
    return _queue(rows)


def branch_admin_user_ids(branch_id):
    q = (db.session.query(User.id).join(Role, Role.id == User.role_id)
         .filter(Role.name == "branch_admin", User.is_active_user.is_(True)))
    if branch_id:
        q = q.filter(User.branch_id == branch_id)
    return [r[0] for r in q.all()]


def commit_and_push():
    """For code that commits by itself after queueing notifications."""
    db.session.commit()
    from app.services import push_service
    push_service.dispatch_pending()


def safely(fn, *args, **kwargs):
    """Run notification code after the real work is committed; commit it and push at once. Never raises: a failure here
    can never undo or break the real action that was already saved."""
    from app.services import push_service
    try:
        fn(*args, **kwargs)
        db.session.commit()
    except Exception:                                   # pragma: no cover - defensive
        db.session.rollback()
        push_service.discard_pending()
        current_app.logger.exception("Could not create notifications")
        return
    push_service.dispatch_pending()


# ---------------------------------------------------------------- reading
def unread_count(user_id, fresh=False):
    if current_app and not current_app.testing and not fresh:
        hit = _UNREAD_CACHE.get(user_id)
        now = time.monotonic()
        if hit and now < hit[0]:
            return hit[1]
        n = Notification.query.filter_by(user_id=user_id, is_read=False).count()
        _UNREAD_CACHE[user_id] = (now + _UNREAD_TTL, n)
        return n
    return Notification.query.filter_by(user_id=user_id, is_read=False).count()


def page_for(user_id, page=1, unread_only=False, per_page=20):
    q = Notification.query.filter_by(user_id=user_id)
    if unread_only:
        q = q.filter_by(is_read=False)
    return q.order_by(Notification.created_at.desc(), Notification.id.desc()).paginate(
        page=page, per_page=per_page, error_out=False)


def mark_read(notification):
    if not notification.is_read:
        notification.is_read, notification.read_at = True, datetime.utcnow()
        db.session.commit()
        invalidate_unread(notification.user_id)


def mark_all_read(user_id):
    n = Notification.query.filter_by(user_id=user_id, is_read=False).update(
        {"is_read": True, "read_at": datetime.utcnow()})
    db.session.commit()
    invalidate_unread(user_id)
    return n


def safe_link(link):
    """Only paths inside this site are followed (no redirects to other websites)."""
    return link if link and link.startswith("/") and not link.startswith("//") else None
