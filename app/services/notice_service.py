"""Notices (announcements).

- A notice belongs to one branch, or to every branch (owner only). A branch admin can only post for their own branch.
- Audience: everyone, teachers only, or students and parents (optionally just one batch).
- People see only notices meant for them. Expired notices disappear for everyone except the people who manage notices.
- Publishing also drops a bell notification to every person in the audience who has a login.
"""
from datetime import date
from extensions import db
from app.models import (Notice, Batch, Branch, BatchStudent, Student, Teacher, Staff, User, Role, NOTICE_AUDIENCES)
from app.services import homework_service, notification_service
from app.services.audit_service import log_action
from app.utils.date_utils import local_now
from app.utils.file_upload import save_attachment, delete_upload

FOLDER = "notices"
AUDIENCES = dict(NOTICE_AUDIENCES)


def today():
    return local_now().date()


def can_manage(user, notice):
    if user.role_name == "owner":
        return True
    return user.role_name == "branch_admin" and notice.branch_id == user.branch_id


def _enrolled_batch_ids(student_ids):
    if not student_ids:
        return []
    rows = (db.session.query(BatchStudent.batch_id)
            .filter(BatchStudent.student_id.in_(student_ids), BatchStudent.status == "active").all())
    return [r[0] for r in rows]


def visible_query(user):
    """Notices this user may see (a query, newest and pinned first)."""
    q = Notice.query
    role = user.role_name
    if role == "owner":
        pass
    elif role == "branch_admin":
        q = q.filter(db.or_(Notice.branch_id.is_(None), Notice.branch_id == user.branch_id))
    elif role == "teacher":
        q = q.filter(Notice.audience.in_(("all", "teachers")),
                     db.or_(Notice.branch_id.is_(None), Notice.branch_id == user.branch_id))
    elif role in ("student", "parent"):
        kids = [homework_service.my_student(user)] if role == "student" else homework_service.my_children(user)
        kids = [k for k in kids if k]
        branch_ids = list({k.branch_id for k in kids}) or [0]
        batch_ids = _enrolled_batch_ids([k.id for k in kids]) or [0]
        q = q.filter(Notice.audience.in_(("all", "students_parents")),
                     db.or_(Notice.branch_id.is_(None), Notice.branch_id.in_(branch_ids)),
                     db.or_(Notice.batch_id.is_(None), Notice.batch_id.in_(batch_ids)))
    else:
        return q.filter(db.false())
    if role not in ("owner", "branch_admin"):
        q = q.filter(db.or_(Notice.expires_on.is_(None), Notice.expires_on >= today()))
    return q.order_by(Notice.pinned.desc(), Notice.created_at.desc(), Notice.id.desc())


def can_view(user, notice):
    return visible_query(user).filter(Notice.id == notice.id).first() is not None


def posting_batches(user):
    """Active batches this user may aim a notice at."""
    q = Batch.query.filter(Batch.status == "active")
    if user.role_name == "branch_admin":
        q = q.filter(Batch.branch_id == user.branch_id)
    elif user.role_name != "owner":
        return []
    return q.order_by(Batch.name).all()


# ---------------------------------------------------------------- audience -> people with a login
def recipient_user_ids(notice):
    ids = set()
    if notice.audience in ("all", "students_parents"):
        students = Student.query.filter(Student.status == "active")
        if notice.branch_id:
            students = students.filter(Student.branch_id == notice.branch_id)
        if notice.batch_id:
            students = (students.join(BatchStudent, BatchStudent.student_id == Student.id)
                        .filter(BatchStudent.batch_id == notice.batch_id, BatchStudent.status == "active"))
        student_ids = [r[0] for r in students.with_entities(Student.id).all()]
        ids |= {uid for uid, _, _ in notification_service.student_side_recipients(student_ids)}
    if notice.audience in ("all", "teachers"):
        for model in ((Teacher, Staff) if notice.audience == "all" else (Teacher,)):
            q = db.session.query(model.user_id).filter(model.status == "active", model.user_id.isnot(None))
            if notice.branch_id:
                q = q.filter(model.branch_id == notice.branch_id)
            ids |= {r[0] for r in q.all()}
    if notice.audience == "all":
        ids |= set(notification_service.branch_admin_user_ids(notice.branch_id))
    ids.discard(notice.created_by)
    return ids


def _announce(notice):
    notification_service.notify(recipient_user_ids(notice), "notice", notice.title, notice.body, "/notices/%d" % notice.id)


# ---------------------------------------------------------------- create / update / delete
def _clean(title, body, audience, expires_on):
    title = (title or "").strip()
    body = (body or "").strip()
    if not title:
        raise ValueError("Title is required.")
    if len(title) > 150:
        raise ValueError("Title is too long (maximum 150 characters).")
    if not body:
        raise ValueError("Write the notice.")
    if len(body) > 5000:
        raise ValueError("The notice is too long (maximum 5000 characters).")
    if audience not in AUDIENCES:
        raise ValueError("Choose who the notice is for.")
    if expires_on is not None and expires_on < today():
        raise ValueError("The “show until” date cannot be in the past.")
    return title, body


def create_notice(user, branch_id, title, body, audience, batch_id=None, pinned=False, expires_on=None, file=None):
    title, body = _clean(title, body, audience, expires_on)
    if user.role_name == "branch_admin":
        branch_id = user.branch_id
    elif user.role_name != "owner":
        raise ValueError("You cannot post notices.")
    if branch_id and db.session.get(Branch, branch_id) is None:
        raise ValueError("Choose a branch from the list.")
    batch = None
    if batch_id:
        batch = db.session.get(Batch, batch_id)
        if audience != "students_parents":
            raise ValueError("A batch can only be chosen for “Students and parents”.")
        if batch is None or batch.status != "active":
            raise ValueError("Choose an active batch.")
        if user.role_name == "branch_admin" and batch.branch_id != user.branch_id:
            raise ValueError("Choose a batch of your branch.")
        branch_id = batch.branch_id
    stored = original = None
    if file is not None and getattr(file, "filename", ""):
        stored, original, _ = save_attachment(file, FOLDER)
    notice = Notice(branch_id=branch_id or None, batch_id=batch.id if batch else None, title=title, body=body,
                    audience=audience, pinned=bool(pinned), expires_on=expires_on, attachment=stored,
                    attachment_name=original, created_by=user.id)
    db.session.add(notice)
    db.session.flush()
    log_action("notice_create", "notices", notice.id, title, user=user)
    db.session.commit()
    notification_service.safely(_announce, notice)
    return notice


def update_notice(notice, user, title, body, audience, pinned=False, expires_on=None, file=None, remove_file=False):
    """Edits do not notify again. The audience can change but the branch and batch stay."""
    if not can_manage(user, notice):
        raise ValueError("You cannot change this notice.")
    title, body = _clean(title, body, audience, expires_on)
    if notice.batch_id and audience != "students_parents":
        raise ValueError("A notice aimed at one batch must stay for “Students and parents”.")
    new = None
    if file is not None and getattr(file, "filename", ""):
        new = save_attachment(file, FOLDER)
    old = notice.attachment
    notice.title, notice.body, notice.audience = title, body, audience
    notice.pinned, notice.expires_on = bool(pinned), expires_on
    if new:
        notice.attachment, _, _ = new
        notice.attachment_name = new[1]
    elif remove_file:
        notice.attachment = notice.attachment_name = None
    log_action("notice_edit", "notices", notice.id, title, user=user)
    db.session.commit()
    if old and old != notice.attachment:
        delete_upload(FOLDER, old)
    return notice


def delete_notice(notice, user):
    if not can_manage(user, notice):
        raise ValueError("You cannot delete this notice.")
    old = notice.attachment
    log_action("notice_delete", "notices", notice.id, notice.title, user=user)
    db.session.delete(notice)
    db.session.commit()
    delete_upload(FOLDER, old)
