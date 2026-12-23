from flask import Blueprint, render_template, redirect, url_for, request, abort, flash, jsonify
from flask_login import current_user, login_required
from extensions import db
from app.models import Notification
from app.services import notification_service as svc, push_service

bp = Blueprint("notifications", __name__, url_prefix="/notifications")


@bp.route("/")
@login_required
def index():
    unread_only = request.args.get("show") == "unread"
    page = svc.page_for(current_user.id, request.args.get("page", 1, type=int), unread_only)
    args = {"show": "unread"} if unread_only else {}
    return render_template("notifications/index.html", page=page, unread_only=unread_only, args=args)


@bp.route("/<int:notification_id>/go")
@login_required
def go(notification_id):
    n = db.get_or_404(Notification, notification_id)
    if n.user_id != current_user.id:
        abort(404)
    svc.mark_read(n)
    return redirect(svc.safe_link(n.link) or url_for("notifications.index"))


@bp.route("/read-all", methods=["POST"])
@login_required
def read_all():
    svc.mark_all_read(current_user.id)
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notifications.index"))


@bp.route("/count")
@login_required
def count():
    """Small JSON for the bell and the app-icon badge. The page asks for it every so often, so people on a phone that
    cannot receive push still see new items within a minute."""
    latest = (Notification.query.filter_by(user_id=current_user.id, is_read=False)
              .order_by(Notification.id.desc()).first())
    payload = {"unread": svc.unread_count(current_user.id, fresh=True), "latest": None}
    if latest:
        payload["latest"] = {"id": latest.id, "title": latest.title, "body": latest.body or "", "kind": latest.kind,
                             "url": f"/notifications/{latest.id}/go"}
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/settings")
@login_required
def settings():
    return render_template("notifications/settings.html", devices=push_service.user_devices(current_user.id),
                           push_ready=push_service.available(), lib_ok=push_service.library_installed())
