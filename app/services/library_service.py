"""Institute document library: circulars, forms, syllabus and rules shared with an audience.

- A document belongs to one branch, or to every branch (branch empty, owner only).
- Audience: everyone, teachers only, or students and parents. Owner and branch admin always see what is in their scope.
- Branch admins manage only their own branch's documents. The owner manages all.
"""
from extensions import db
from app.models import InstituteDocument, Branch, LIBRARY_CATEGORIES, LIBRARY_AUDIENCES
from app.services import events, homework_service, notification_service
from app.services.audit_service import log_action
from app.utils.file_upload import save_attachment, delete_upload

FOLDER = "library"
CATEGORIES = dict(LIBRARY_CATEGORIES)
AUDIENCES = dict(LIBRARY_AUDIENCES)


def can_manage(user, doc):
    if user.role_name == "owner":
        return True
    return user.role_name == "branch_admin" and doc.branch_id == user.branch_id


def _branch_ok(doc, branch_ids):
    return doc.branch_id is None or doc.branch_id in branch_ids


def can_view(user, doc):
    role = user.role_name
    if role == "owner":
        return True
    if role == "branch_admin":
        return _branch_ok(doc, {user.branch_id})
    if role == "teacher":
        return doc.audience in ("all", "teachers") and _branch_ok(doc, {user.branch_id})
    if role == "student":
        me = homework_service.my_student(user)
        return bool(me) and doc.audience in ("all", "students") and _branch_ok(doc, {me.branch_id})
    if role == "parent":
        ids = {c.branch_id for c in homework_service.my_children(user)}
        return doc.audience in ("all", "students") and _branch_ok(doc, ids)
    return False


def staff_query(user):
    q = InstituteDocument.query
    role = user.role_name
    if role == "owner":
        return q
    q = q.filter(db.or_(InstituteDocument.branch_id.is_(None), InstituteDocument.branch_id == user.branch_id))
    if role == "teacher":
        q = q.filter(InstituteDocument.audience.in_(("all", "teachers")))
    elif role != "branch_admin":
        q = q.filter(db.false())
    return q


def docs_for_student_side(branch_ids):
    """Documents for students / parents of the given branches."""
    return (InstituteDocument.query.filter(InstituteDocument.audience.in_(("all", "students")),
                                           db.or_(InstituteDocument.branch_id.is_(None),
                                                  InstituteDocument.branch_id.in_(list(branch_ids))))
            .order_by(InstituteDocument.created_at.desc(), InstituteDocument.id.desc()).all())


def _clean(title, category, audience, description):
    title = (title or "").strip()
    if not title:
        raise ValueError("Title is required.")
    if len(title) > 150:
        raise ValueError("Title is too long (maximum 150 characters).")
    if category not in CATEGORIES:
        raise ValueError("Choose a category.")
    if audience not in AUDIENCES:
        raise ValueError("Choose who can see this.")
    description = (description or "").strip()
    if len(description) > 500:
        raise ValueError("Description is too long (maximum 500 characters).")
    return title, description or None


def create_doc(user, branch_id, title, category, audience, description, file):
    title, description = _clean(title, category, audience, description)
    if user.role_name == "branch_admin":
        branch_id = user.branch_id                      # a branch admin can only post for their own branch
    elif user.role_name != "owner":
        raise ValueError("You cannot add documents.")
    if branch_id and db.session.get(Branch, branch_id) is None:
        raise ValueError("Choose a branch from the list.")
    if file is None or not getattr(file, "filename", ""):
        raise ValueError("Choose a file to upload.")
    stored, original, size = save_attachment(file, FOLDER)
    doc = InstituteDocument(branch_id=branch_id or None, title=title, category=category, audience=audience,
                            description=description, filename=stored, original_name=original, size=size,
                            uploaded_by=user.id)
    db.session.add(doc)
    db.session.flush()
    log_action("library_add", "institute_documents", doc.id, title, user=user)
    db.session.commit()
    notification_service.safely(events.library_doc, doc)
    return doc


def update_doc(doc, user, title, category, audience, description, file=None):
    if not can_manage(user, doc):
        raise ValueError("You cannot change this document.")
    title, description = _clean(title, category, audience, description)
    old = None
    if file is not None and getattr(file, "filename", ""):
        new = save_attachment(file, FOLDER)
        old = doc.filename
        doc.filename, doc.original_name, doc.size = new
    doc.title, doc.category, doc.audience, doc.description = title, category, audience, description
    log_action("library_edit", "institute_documents", doc.id, title, user=user)
    db.session.commit()
    if old:
        delete_upload(FOLDER, old)
    return doc


def delete_doc(doc, user):
    if not can_manage(user, doc):
        raise ValueError("You cannot delete this document.")
    old = doc.filename
    log_action("library_delete", "institute_documents", doc.id, doc.title, user=user)
    db.session.delete(doc)
    db.session.commit()
    delete_upload(FOLDER, old)
