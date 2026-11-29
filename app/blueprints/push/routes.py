from flask import Blueprint, jsonify, request, redirect, url_for, flash
from flask_login import current_user, login_required
from extensions import db, limiter
from app.models import PushSubscription, Notification
from app.services import notification_service, push_service

bp = Blueprint("push", __name__, url_prefix="/push")


@bp.route("/key")
@login_required
def key():
    """Is push switched on for this server, and the public key a browser needs to subscribe."""
    ok = push_service.available()
    return jsonify({"enabled": ok, "key": push_service.public_key() if ok else None})


@bp.route("/subscribe", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def subscribe():
    data = request.get_json(silent=True) or {}
    try:
        sub = push_service.save_subscription(current_user, data, request.headers.get("User-Agent"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "device": sub.device})


@bp.route("/unsubscribe", methods=["POST"])
@login_required
def unsubscribe():
    """Called when this phone turns notifications off, and right before sign-out, so the next person who signs in on the
    same phone never receives this person's notifications."""
    data = request.get_json(silent=True) or {}
    push_service.remove_endpoint(current_user, data.get("endpoint"))
    return jsonify({"ok": True})


@bp.route("/test", methods=["POST"])
@login_required
@limiter.limit("6 per minute")
def test():
    devices = push_service.user_devices(current_user.id)
    notification_service.safely(notification_service.notify, [current_user.id], "system", "Notifications are working",
                                "You will see updates from your institute here, the moment they happen.", "/notifications/")
    return jsonify({"ok": True, "devices": len(devices)})


@bp.route("/devices/<int:sub_id>/delete", methods=["POST"])
@login_required
def delete_device(sub_id):
    sub = db.session.get(PushSubscription, sub_id)
    if sub is not None and sub.user_id == current_user.id:
        db.session.delete(sub)
        db.session.commit()
        flash("Device removed. It will no longer get notifications.", "success")
    return redirect(url_for("notifications.settings"))
