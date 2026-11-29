from datetime import date, timedelta
from urllib.parse import quote
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import current_user
from extensions import db, limiter
from app.models import Enquiry, Branch, Institute, ENQUIRY_STATUSES, ENQUIRY_SOURCES, CONTACT_MODES
from app.services import enquiry_service as svc
from app.services import communication_service
from app.utils.branch_access import ensure_branch_access
from app.utils.decorators import role_required, permission_required
from app.utils.exports import xlsx_response

bp = Blueprint("enquiries", __name__, url_prefix="/enquiries")
public_bp = Blueprint("enquire", __name__, url_prefix="/enquire")
ADMIN = ("owner", "branch_admin")
FIELDS = ("student_name", "guardian_name", "phone", "email", "class_interest", "source", "notes")


def guard(code):
    def deco(view):
        return role_required(*ADMIN)(permission_required(code)(view))
    return deco


def _enquiry(enquiry_id):
    enq = db.get_or_404(Enquiry, enquiry_id)
    ensure_branch_access(enq.branch_id)
    return enq


def _date(text):
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        raise ValueError("That date is not valid.")


def _branches():
    return Branch.query.filter_by(is_active=True).order_by(Branch.name).all() if current_user.is_owner else []


# ------------------------------------------------------------------ list
@bp.route("/")
@guard("enquiries.view")
def index():
    status = request.args.get("status", "open")
    source, due = request.args.get("source", ""), request.args.get("due", "")
    q, branch_id = request.args.get("q", "").strip(), request.args.get("branch", type=int)
    query = svc.list_query(current_user, status, source, q, due, branch_id)
    page = query.order_by(Enquiry.next_follow_up.is_(None), Enquiry.next_follow_up, Enquiry.id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=20, error_out=False)
    args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template("enquiries/index.html", page=page, args=args, status=status, source=source, due=due, q=q,
                           branch_id=branch_id, stats=svc.stats(current_user, branch_id), statuses=ENQUIRY_STATUSES,
                           sources=ENQUIRY_SOURCES, branches=Branch.query.order_by(Branch.name).all() if current_user.is_owner else [],
                           today=svc.today())


@bp.route("/export.xlsx")
@guard("enquiries.view")
def export():
    query = svc.list_query(current_user, request.args.get("status", "open"), request.args.get("source", ""),
                           request.args.get("q", "").strip(), request.args.get("due", ""), request.args.get("branch", type=int))
    headers, rows = svc.export_rows(query.order_by(Enquiry.id.desc()).limit(5000).all())
    return xlsx_response("enquiries.xlsx", headers, rows)


# ------------------------------------------------------------------ create / edit
@bp.route("/new", methods=["GET", "POST"])
@guard("enquiries.create")
def new():
    if request.method == "POST":
        try:
            branch_id = request.form.get("branch_id", type=int) if current_user.is_owner else current_user.branch_id
            branch = db.session.get(Branch, branch_id) if branch_id else None
            if branch is None or not branch.is_active:
                raise ValueError("Choose a branch.")
            enq = svc.create_enquiry(current_user, branch.id, {k: request.form.get(k) for k in FIELDS},
                                     _date(request.form.get("next_follow_up")),
                                     allow_duplicate=bool(request.form.get("allow_duplicate")))
            flash(f"Enquiry {enq.reference} saved. Next follow-up: {enq.next_follow_up.strftime('%d %b')}.", "success")
            return redirect(url_for("enquiries.detail", enquiry_id=enq.id))
        except ValueError as e:
            flash(str(e), "danger")
    return render_template("enquiries/form.html", enq=None, form=request.form, branches=_branches(),
                           sources=ENQUIRY_SOURCES, today=svc.today())


@bp.route("/<int:enquiry_id>/edit", methods=["GET", "POST"])
@guard("enquiries.edit")
def edit(enquiry_id):
    enq = _enquiry(enquiry_id)
    if request.method == "POST":
        try:
            svc.update_enquiry(enq, current_user, {k: request.form.get(k) for k in FIELDS},
                               _date(request.form.get("next_follow_up")),
                               allow_duplicate=bool(request.form.get("allow_duplicate")))
            flash("Saved.", "success")
            return redirect(url_for("enquiries.detail", enquiry_id=enq.id))
        except ValueError as e:
            flash(str(e), "danger")
    return render_template("enquiries/form.html", enq=enq, form=request.form, branches=[], sources=ENQUIRY_SOURCES,
                           today=svc.today())


# ------------------------------------------------------------------ one enquiry
@bp.route("/<int:enquiry_id>")
@guard("enquiries.view")
def detail(enquiry_id):
    enq = _enquiry(enquiry_id)
    inst = Institute.query.first()
    hello = (f"Hello {enq.guardian_name or ''}, thank you for your enquiry about {enq.class_interest or 'admission'} "
             f"at {inst.name if inst else 'our institute'}. ").replace("Hello ,", "Hello,")
    return render_template("enquiries/detail.html", enq=enq, modes=CONTACT_MODES, today=svc.today(),
                           follow_default=svc.today() + timedelta(days=2),
                           wa=communication_service.wa_link(enq.phone, hello))


@bp.route("/<int:enquiry_id>/note", methods=["POST"])
@guard("enquiries.edit")
def note(enquiry_id):
    enq = _enquiry(enquiry_id)
    try:
        svc.add_note(enq, current_user, request.form.get("mode"), request.form.get("note"),
                     _date(request.form.get("next_follow_up")), request.form.get("status_after"))
        flash("Note added.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("enquiries.detail", enquiry_id=enq.id))


@bp.route("/<int:enquiry_id>/lost", methods=["POST"])
@guard("enquiries.edit")
def lost(enquiry_id):
    enq = _enquiry(enquiry_id)
    try:
        svc.mark_lost(enq, current_user, request.form.get("reason"))
        flash("Marked as lost.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("enquiries.detail", enquiry_id=enq.id))


@bp.route("/<int:enquiry_id>/reopen", methods=["POST"])
@guard("enquiries.edit")
def reopen(enquiry_id):
    enq = _enquiry(enquiry_id)
    try:
        svc.reopen(enq, current_user)
        flash("Enquiry reopened. Follow-up set for tomorrow.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("enquiries.detail", enquiry_id=enq.id))


@bp.route("/<int:enquiry_id>/delete", methods=["POST"])
@guard("enquiries.delete")
def delete(enquiry_id):
    enq = _enquiry(enquiry_id)
    try:
        svc.delete_enquiry(enq, current_user)
        flash("Enquiry deleted.", "success")
        return redirect(url_for("enquiries.index"))
    except ValueError as e:
        flash(str(e), "danger")
        return redirect(url_for("enquiries.detail", enquiry_id=enq.id))


# ------------------------------------------------------------------ public website form (no sign-in)
@public_bp.route("/", methods=["GET", "POST"])
@limiter.limit("6 per hour", methods=["POST"])
def public_form():
    branches = Branch.query.filter_by(is_active=True).order_by(Branch.name).all()
    if request.method == "POST":
        if request.form.get("website"):                       # hidden field only bots fill in: pretend it worked
            return render_template("enquiries/public_thanks.html")
        try:
            branch = next((b for b in branches if b.id == request.form.get("branch_id", type=int)), None)
            if branch is None:
                raise ValueError("Choose the branch you are interested in.")
            svc.submit_public(branch, {k: request.form.get(k) for k in FIELDS})
            return render_template("enquiries/public_thanks.html")
        except ValueError as e:
            flash(str(e), "danger")
    prefill = request.form if request.method == "POST" else {"class_interest": (request.args.get("course") or "")[:80],
                                                           "branch_id": request.args.get("branch", "")}
    return render_template("enquiries/public_form.html", branches=branches, form=prefill)
