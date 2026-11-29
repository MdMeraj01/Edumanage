"""JSON endpoints behind every AI button.

Every endpoint is:
* POST + CSRF protected (the page sends the token in the X-CSRFToken header),
* limited to the roles / permission that may already do the same job in the app,
* rate limited per signed-in person (one shared bucket: AI_USER_LIMIT),
* branch-checked with the same helpers the rest of the app uses,
* only a DRAFT generator: nothing is saved, sent or published here.
The public website chat (`/ai/site-chat`) is the one anonymous endpoint, limited per visitor address.
"""
import logging
from datetime import date
from functools import wraps

from flask import Blueprint, current_app, jsonify, request
from flask_limiter.util import get_remote_address
from flask_login import current_user
from werkzeug.exceptions import HTTPException

from extensions import db, limiter, csrf
from app.models import Enquiry, Exam, Student, Batch, Branch
from app.services import ai_service, ai_features as feat
from app.services import audit_service
from app.services import exam_service, enquiry_service, finance_report_service, academic_service
from app.utils.branch_access import ensure_branch_access

log = logging.getLogger(__name__)
bp = Blueprint("ai", __name__, url_prefix="/ai")

ADMIN = ("owner", "branch_admin")
TEACHING = ("owner", "branch_admin", "teacher")
FINANCE = ("owner", "branch_admin", "accountant")


# ------------------------------------------------------------------ helpers
def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _fail(message, code=400):
    return jsonify(ok=False, error=message), code


def _text(data, key, limit=1000):
    value = data.get(key)
    return value.strip()[:limit] if isinstance(value, str) else ""


def _choice(data, key, allowed, default):
    value = data.get(key)
    return value if value in allowed else default


def _user_key():
    return f"user:{current_user.id}" if current_user.is_authenticated else f"ip:{get_remote_address()}"


def _user_limit():
    return current_app.config.get("AI_USER_LIMIT", "60 per hour")


def _public_limit():
    return current_app.config.get("AI_PUBLIC_CHAT_LIMIT", "20 per hour;100 per day")


def _used(feature, entity=None, entity_id=None):
    """Remember WHO used AI and for what (never the text they wrote)."""
    audit_service.log_action("ai.used", entity=entity, entity_id=entity_id, details=feature)
    db.session.commit()


def ai_endpoint(roles, perm=None):
    """Sign-in, role, permission, rate limit, 'AI is on' check, and friendly JSON errors for everything."""
    def deco(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return _fail("Please sign in again.", 401)
            if not current_user.has_role(*roles) or (perm and not current_user.has_permission(perm)):
                return _fail("You are not allowed to use this.", 403)
            if not ai_service.configured():
                return _fail("AI is not switched on for this institute.", 503)
            try:
                return view(*args, **kwargs)
            except ai_service.AIInputError as e:
                return _fail(str(e), 400)
            except ai_service.AIError as e:
                return _fail(str(e), 502)
            except HTTPException as e:
                return _fail("You cannot use this record." if e.code == 403 else "Not found.", e.code or 400)
            except Exception:
                db.session.rollback()
                log.exception("AI endpoint failed")
                return _fail("Something went wrong. Please try again.", 500)
        return limiter.shared_limit(_user_limit, scope="ai-user", key_func=_user_key)(wrapped)
    return deco


# ------------------------------------------------------------------ 1. messages and notices
@bp.route("/message", methods=["POST"])
@ai_endpoint(ADMIN)
def message():
    data = _body()
    target = _choice(data, "target", ("message", "notice"), "message")
    code = "notices.create" if target == "notice" else "notifications.create"
    if not current_user.has_permission(code):
        return _fail("You are not allowed to use this.", 403)
    from app.services import communication_service
    result = feat.draft_message(
        target, _text(data, "purpose", 600), tone=_choice(data, "tone", feat.TONES, "friendly"),
        language=_choice(data, "language", feat.LANGUAGES, "en"), current=_text(data, "current", 1200),
        placeholders=list(communication_service.PLACEHOLDERS) if target == "message" else [],
        audience=_text(data, "audience", 120))
    _used(f"draft {target}")
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 2. enquiry follow-up
@bp.route("/enquiry/<int:enquiry_id>", methods=["POST"])
@ai_endpoint(ADMIN, "enquiries.view")
def enquiry(enquiry_id):
    enq = db.get_or_404(Enquiry, enquiry_id)
    ensure_branch_access(enq.branch_id)
    result = feat.enquiry_assist(enq, language=_choice(_body(), "language", feat.LANGUAGES, "en"))
    _used("enquiry follow-up", "enquiry", enq.id)
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 3. exam remarks
@bp.route("/exam/<int:exam_id>/student/<int:student_id>", methods=["POST"])
@ai_endpoint(ADMIN, "results.view")
def exam_remarks(exam_id, student_id):
    exam, student = db.get_or_404(Exam, exam_id), db.get_or_404(Student, student_id)
    ensure_branch_access(exam.branch_id)
    ensure_branch_access(student.branch_id)
    row = exam_service.student_result(exam, student)
    if row is None:
        return _fail("This student has no marks in this exam yet.", 404)
    result = feat.exam_remarks(exam, row, language=_choice(_body(), "language", feat.LANGUAGES, "en"))
    _used("exam remarks", "exam", exam.id)
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 4. homework
@bp.route("/homework", methods=["POST"])
@ai_endpoint(TEACHING, "homework.create")
def homework():
    data = _body()
    batch_name = ""
    batch_id = data.get("batch_id")
    if isinstance(batch_id, (int, str)) and str(batch_id).isdigit():
        batch = db.session.get(Batch, int(batch_id))
        if batch:
            ensure_branch_access(batch.branch_id)
            if current_user.role_name == "teacher":                      # a teacher only works with their own batches
                me = academic_service.teacher_for_user(current_user)
                if not (me and batch.teacher_id == me.id):
                    return _fail("This is not your batch.", 403)
            batch_name = f"{batch.name} ({batch.subject.name})" if batch.subject else batch.name
    count = data.get("count")
    result = feat.homework_draft(_text(data, "topic", 300), batch_name=batch_name, level=_text(data, "level", 80),
                                 count=count if isinstance(count, int) else 8,
                                 language=_choice(data, "language", feat.LANGUAGES, "en"))
    _used("homework draft")
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 5. financial report
@bp.route("/finance", methods=["POST"])
@ai_endpoint(FINANCE, "reports.view")
def finance():
    data = _body()

    def day(key, default):
        try:
            return date.fromisoformat(data.get(key)) if data.get(key) else default
        except (TypeError, ValueError):
            return default
    today = date.today()
    start, end = day("from", today.replace(day=1)), day("to", today)
    if end < start:
        start, end = end, start
    # same scoping rule as the report page: the owner may choose a branch, everyone else only has their own
    branch_id = data.get("branch") if current_user.is_owner else current_user.branch_id
    branch_id = int(branch_id) if isinstance(branch_id, (int, str)) and str(branch_id).isdigit() else None
    summary = finance_report_service.summary(start, end, branch_id)
    series = finance_report_service.monthly_series(today.replace(day=1), 6, branch_id)
    compare = finance_report_service.branch_comparison(start, end) if current_user.is_owner and not branch_id else []
    scope = (db.session.get(Branch, branch_id).name if branch_id and db.session.get(Branch, branch_id) else "all branches")
    result = feat.finance_insights(summary, series, compare, start, end, scope)
    _used("finance insights")
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 6. website writer
@bp.route("/website", methods=["POST"])
@ai_endpoint(("owner",), "website.edit")
def website():
    data = _body()
    result = feat.website_text(_choice(data, "kind", ("news", "page", "course", "faq"), "news"), _text(data, "topic", 800),
                               tone=_choice(data, "tone", feat.TONES, "friendly"),
                               language=_choice(data, "language", feat.LANGUAGES, "en"))
    _used("website text")
    return jsonify(ok=True, **result)


# ------------------------------------------------------------------ 7. "Ask AI" assistant for admins
@bp.route("/assistant", methods=["POST"])
@ai_endpoint(ADMIN)
def assistant():
    data = _body()
    answer = feat.admin_assistant(current_user, _text(data, "question", 500), history=data.get("history"))
    _used("assistant question")
    return jsonify(ok=True, answer=answer)


# ------------------------------------------------------------------ 8. public website chat (no sign-in)
@bp.route("/site-chat", methods=["POST"])
@csrf.exempt                                                   # no login, no stored data: nothing for CSRF to protect
@limiter.limit(_public_limit, key_func=get_remote_address)
def site_chat():
    if not ai_service.configured():
        return _fail("The chat is offline right now. Please call us or fill the enquiry form.", 503)
    # Only a JSON body is accepted, so a browser on another website must pass a CORS preflight first (we never allow it).
    data = _body()
    try:
        answer = feat.site_chat(_text(data, "question", 400), history=data.get("history"))
    except ai_service.AIInputError as e:
        return _fail(str(e), 400)
    except ai_service.AIError as e:
        return _fail(str(e), 502)
    except Exception:
        log.exception("Website chat failed")
        return _fail("Something went wrong. Please try again.", 500)
    return jsonify(ok=True, answer=answer)
