from datetime import date
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import current_user, login_required
from extensions import db
from app.models import Notice, Branch, NOTICE_AUDIENCES
from app.services import notice_service as svc
from app.services import homework_service
from app.utils.decorators import role_required, permission_required
from app.utils.file_upload import send_private

bp = Blueprint("notices", __name__, url_prefix="/notices")
ADMIN = ("owner", "branch_admin")


def guard(code):
    def deco(view):
        return role_required(*ADMIN)(permission_required(code)(view))
    return deco


def _notice(notice_id):
    n = db.get_or_404(Notice, notice_id)
    if not svc.can_manage(current_user, n):
        abort(403)
    return n


def _date(text):
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        raise ValueError("That date is not valid.")


@bp.route("/")
@permission_required("notices.view")
def index():
    from app.utils.fast_cache import fast_paginate
    q = svc.visible_query(current_user)
    page = fast_paginate(q, page=request.args.get("page", 1, type=int), per_page=15)
    return render_template("notices/index.html", page=page, today=svc.today(), can_manage=svc.can_manage,
                           can_post=current_user.role_name in ADMIN and current_user.has_permission("notices.create"),
                           args={})


@bp.route("/<int:notice_id>")
@permission_required("notices.view")
def detail(notice_id):
    n = db.get_or_404(Notice, notice_id)
    if not svc.can_view(current_user, n):
        abort(404)
    return render_template("notices/detail.html", n=n, can_manage=svc.can_manage(current_user, n), today=svc.today())


@bp.route("/<int:notice_id>/file")
@login_required
def file(notice_id):
    n = db.get_or_404(Notice, notice_id)
    if not svc.can_view(current_user, n):
        abort(403)
    if not n.attachment or not homework_service.file_exists(svc.FOLDER, n.attachment):
        abort(404)
    return send_private(svc.FOLDER, n.attachment, download_name=n.attachment_name)


@bp.route("/new", methods=["GET", "POST"])
@guard("notices.create")
def new():
    branches = Branch.query.filter_by(is_active=True).order_by(Branch.name).all() if current_user.is_owner else []
    if request.method == "POST":
        try:
            n = svc.create_notice(current_user, request.form.get("branch_id", type=int), request.form.get("title"),
                                  request.form.get("body"), request.form.get("audience"),
                                  request.form.get("batch_id", type=int), bool(request.form.get("pinned")),
                                  _date(request.form.get("expires_on")), request.files.get("file"))
            flash("Notice published. People in the audience have been notified.", "success")
            return redirect(url_for("notices.detail", notice_id=n.id))
        except ValueError as e:
            flash(str(e), "danger")
    return render_template("notices/form.html", n=None, form=request.form, branches=branches,
                           batches=svc.posting_batches(current_user), audiences=NOTICE_AUDIENCES, today=svc.today())


@bp.route("/<int:notice_id>/edit", methods=["GET", "POST"])
@guard("notices.edit")
def edit(notice_id):
    n = _notice(notice_id)
    if request.method == "POST":
        try:
            svc.update_notice(n, current_user, request.form.get("title"), request.form.get("body"),
                              request.form.get("audience"), bool(request.form.get("pinned")),
                              _date(request.form.get("expires_on")), request.files.get("file"),
                              remove_file=bool(request.form.get("remove_file")))
            flash("Saved. Edits do not notify people again.", "success")
            return redirect(url_for("notices.detail", notice_id=n.id))
        except ValueError as e:
            flash(str(e), "danger")
    return render_template("notices/form.html", n=n, form=request.form, branches=[], batches=[],
                           audiences=NOTICE_AUDIENCES, today=svc.today())


@bp.route("/<int:notice_id>/delete", methods=["POST"])
@guard("notices.delete")
def delete(notice_id):
    n = _notice(notice_id)
    try:
        svc.delete_notice(n, current_user)
        flash("Notice deleted.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("notices.index"))
