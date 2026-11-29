from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import current_user
from extensions import db
from app.models import Message, MessageRecipient, Branch, Batch, Student, MESSAGE_AUDIENCES
from app.services import communication_service as svc
from app.services import email_service, reminder_service
from app.utils.branch_access import scope_to_branch, ensure_branch_access
from app.utils.decorators import role_required, permission_required

bp = Blueprint("communication", __name__, url_prefix="/communication")
ADMIN = ("owner", "branch_admin")


def guard(code):
    def deco(view):
        return role_required(*ADMIN)(permission_required(code)(view))
    return deco


@bp.route("/")
@guard("notifications.view")
def index():
    query = scope_to_branch(Message.query, Message)
    page = query.order_by(Message.id.desc()).paginate(page=request.args.get("page", 1, type=int), per_page=20,
                                                      error_out=False)
    return render_template("communication/index.html", page=page, args={})


@bp.route("/new", methods=["GET", "POST"])
@guard("notifications.create")
def new():
    kind = request.values.get("kind", "batch")
    if kind not in svc.KINDS:
        kind = "batch"
    if request.method == "POST":
        try:
            branch_id = request.form.get("branch_id", type=int) if current_user.is_owner else current_user.branch_id
            branch = db.session.get(Branch, branch_id) if branch_id else None
            if branch is None:
                raise ValueError("Choose a branch.")
            ensure_branch_access(branch.id)
            msg = svc.send_message(current_user, branch, request.form.get("kind"), request.form.get("subject"),
                                   request.form.get("body"), bool(request.form.get("send_email")),
                                   request.form.get("batch_id", type=int), (request.form.get("class_name") or "").strip() or None)
            flash(f"Sent to {msg.recipient_count} people ({msg.in_app_count} in the app"
                  + (f", {msg.email_sent} by email" if msg.send_email else "") + ").", "success")
            return redirect(url_for("communication.detail", message_id=msg.id))
        except ValueError as e:
            flash(str(e), "danger")
    branches = Branch.query.filter_by(is_active=True).order_by(Branch.name).all() if current_user.is_owner else []
    batch_q = Batch.query.filter_by(status="active")
    class_q = db.session.query(Student.class_name).filter(Student.status == "active").distinct()
    if not current_user.is_owner:
        batch_q = batch_q.filter_by(branch_id=current_user.branch_id)
        class_q = class_q.filter(Student.branch_id == current_user.branch_id)
    default_body = svc.DUES_TEMPLATE if kind == "dues" else ""
    return render_template("communication/form.html", form=request.form, kind=kind, kinds=MESSAGE_AUDIENCES,
                           branches=branches, batches=batch_q.order_by(Batch.name).all(),
                           classes=[r[0] for r in class_q.order_by(Student.class_name).all() if r[0]],
                           default_body=default_body, placeholders=svc.PLACEHOLDERS,
                           email_ready=email_service.configured())


@bp.route("/<int:message_id>")
@guard("notifications.view")
def detail(message_id):
    msg = db.get_or_404(Message, message_id)
    ensure_branch_access(msg.branch_id)
    page = (MessageRecipient.query.filter_by(message_id=msg.id)
            .order_by(MessageRecipient.id)
            .paginate(page=request.args.get("page", 1, type=int), per_page=100, error_out=False))
    return render_template("communication/detail.html", msg=msg, page=page, wa_link=svc.wa_link)


@bp.route("/reminders", methods=["POST"])
@guard("notifications.create")
def reminders():
    """Run the automatic reminders now (they are also run by the scheduled commands)."""
    branch_id = None if current_user.is_owner else current_user.branch_id
    out = reminder_service.run_daily(branch_id)
    out["classes starting soon"] = reminder_service.run_class_reminders(branch_id)
    total = sum(out.values())
    flash("Reminders sent: " + (", ".join(f"{k} {v}" for k, v in out.items() if v) if total else "nothing is due right now.") + ".",
          "success")
    return redirect(url_for("communication.index"))
