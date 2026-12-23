from flask import Blueprint, Response, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func
from extensions import db
from app.models import (Branch, User, Role, AcademicSession, AuditLog, BRANCH_ADMIN,
                        Student, Teacher, Staff, Parent, Batch)
from app.services import dashboard_service
from app.utils.date_utils import local_now
from app.utils.decorators import role_required

bp = Blueprint("owner", __name__, url_prefix="/owner")


@bp.route("/dashboard")
@role_required("owner")
def dashboard():
    from app.utils.fast_cache import cached_branches, cached_current_session
    branches = cached_branches()
    rows = (db.session.query(User.branch_id, Role.name, func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .filter(User.is_active_user.is_(True), User.branch_id.isnot(None))
            .group_by(User.branch_id, Role.name).all())
    admins, users = {}, {}
    for branch_id, role_name, n in rows:
        users[branch_id] = users.get(branch_id, 0) + n
        if role_name == BRANCH_ADMIN:
            admins[branch_id] = n

    c_row = db.session.query(
        db.session.query(func.count(User.id)).filter(User.is_active_user.is_(True)).scalar_subquery(),
        db.session.query(func.count(Student.id)).filter(Student.status == "active").scalar_subquery(),
        db.session.query(func.count(Teacher.id)).filter(Teacher.status == "active").scalar_subquery(),
        db.session.query(func.count(Staff.id)).filter(Staff.status == "active").scalar_subquery(),
        db.session.query(func.count(Parent.id)).filter(Parent.status == "active").scalar_subquery(),
        db.session.query(func.count(Batch.id)).filter(Batch.status == "active").scalar_subquery(),
    ).one()

    stats = {
        "branches": sum(1 for b in branches if b.is_active),
        "branches_total": len(branches),
        "users": int(c_row[0] or 0),
        "admins": sum(admins.values()),
        "students": int(c_row[1] or 0),
        "teachers": int(c_row[2] or 0),
        "staff": int(c_row[3] or 0),
        "parents": int(c_row[4] or 0),
        "batches": int(c_row[5] or 0),
    }
    analytics = dashboard_service.owner_analytics(branches, local_now().date())
    chart_payload = {
        "finance": {k: analytics["finance"][k] for k in ("labels", "income", "expense")},
        "branches": analytics["branch_compare"],
        "attendance": {"labels": analytics["attendance"]["labels"], "pct": analytics["attendance"]["pct"]},
        "funnel": analytics["funnel"]["values"],
    }
    return render_template(
        "owner/dashboard.html", stats=stats, branches=branches, admins=admins, users=users,
        analytics=analytics, chart_payload=chart_payload,
        session=cached_current_session(),
        activity=AuditLog.query.options(
            db.joinedload(AuditLog.user).lazyload(User.role),
            db.joinedload(AuditLog.user).lazyload(User.branch),
        ).order_by(AuditLog.created_at.desc()).limit(8).all(),
    )


@bp.route("/ai-usage")
@role_required("owner")
def ai_usage():
    from datetime import datetime, timedelta
    from flask import current_app
    from app.services import ai_service

    now = datetime.utcnow()
    since_30d = now - timedelta(days=30)
    since_24h = now - timedelta(hours=24)

    logs_30d = (AuditLog.query.filter(AuditLog.action == "ai.used", AuditLog.created_at >= since_30d)
                .order_by(AuditLog.created_at.desc()).all())
    by_feature = {}
    by_user = {}
    count_24h = 0
    for row in logs_30d:
        feat_name = row.details or "other"
        by_feature[feat_name] = by_feature.get(feat_name, 0) + 1
        uname = row.user.full_name if row.user else "System"
        by_user[uname] = by_user.get(uname, 0) + 1
        if row.created_at >= since_24h:
            count_24h += 1

    cfg = current_app.config
    config_info = {
        "configured": ai_service.configured(),
        "model": cfg.get("GEMINI_MODEL"),
        "fallback_model": cfg.get("GEMINI_FALLBACK_MODEL") or "None",
        "max_concurrent": cfg.get("AI_MAX_CONCURRENT", 12),
        "user_limit": cfg.get("AI_USER_LIMIT", "60 per hour"),
        "public_limit": cfg.get("AI_PUBLIC_CHAT_LIMIT", "20 per hour;100 per day"),
        "cache_ttl": cfg.get("AI_CACHE_TTL_SECONDS", 45),
        "student_names_shared": bool(cfg.get("AI_SEND_STUDENT_NAMES")),
    }
    return render_template(
        "owner/ai_usage.html",
        runtime=ai_service.get_runtime_stats(),
        config_info=config_info,
        total_30d=len(logs_30d),
        count_24h=count_24h,
        by_feature=sorted(by_feature.items(), key=lambda x: -x[1]),
        by_user=sorted(by_user.items(), key=lambda x: -x[1])[:15],
        recent=logs_30d[:20],
    )


# ------------------------------------------------------------------ Full System Backup & Restore
@bp.route("/backup")
@role_required("owner")
def backup():
    from app.services import backup_service
    return render_template(
        "owner/backup.html",
        overview=backup_service.system_overview(),
        backups=backup_service.list_backups(),
    )


@bp.route("/backup/download", methods=["POST"])
@role_required("owner")
def backup_download():
    from app.services import backup_service
    from app.services.audit_service import log_action
    include_uploads = request.form.get("include_uploads") != "0"
    filename, data, manifest = backup_service.create_backup_bytes(include_uploads=include_uploads)
    log_action("backup.download", "system", 0,
               f"{filename} ({manifest['total_rows']} rows, {manifest['file_count']} files)", user=current_user)
    db.session.commit()
    return Response(
        data,
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@bp.route("/backup/create", methods=["POST"])
@role_required("owner")
def backup_create():
    from app.services import backup_service
    from app.services.audit_service import log_action
    include_uploads = request.form.get("include_uploads") != "0"
    filename, size_bytes, manifest = backup_service.save_backup_to_disk(include_uploads=include_uploads)
    log_action("backup.create", "system", 0,
               f"{filename} ({manifest['total_rows']} rows, {manifest['file_count']} files, {size_bytes} B)",
               user=current_user)
    db.session.commit()
    flash(f"Saved backup {filename} ({manifest['total_rows']} records, {manifest['file_count']} files).", "success")
    return redirect(url_for("owner.backup"))


@bp.route("/backup/file/<filename>")
@role_required("owner")
def backup_file(filename):
    from app.services import backup_service
    try:
        path = backup_service.backup_file_path(filename)
    except ValueError:
        return ("Not found", 404)
    return send_file(path, as_attachment=True, download_name=filename, mimetype="application/zip")


@bp.route("/backup/delete/<filename>", methods=["POST"])
@role_required("owner")
def backup_delete(filename):
    from app.services import backup_service
    from app.services.audit_service import log_action
    try:
        backup_service.delete_backup(filename)
        log_action("backup.delete", "system", 0, filename, user=current_user)
        db.session.commit()
        flash(f"Deleted backup {filename}.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    return redirect(url_for("owner.backup"))


@bp.route("/backup/restore", methods=["POST"])
@role_required("owner")
def backup_restore():
    from app.services import backup_service
    from app.services.audit_service import log_action
    if request.form.get("confirm_restore") != "1":
        flash("Tick the confirmation box before restoring a system backup.", "warning")
        return redirect(url_for("owner.backup"))

    saved_name = (request.form.get("saved_name") or "").strip()
    upload = request.files.get("backup_file")
    try:
        if saved_name:
            path = backup_service.backup_file_path(saved_name)
            summary = backup_service.restore_from_zip(path)
            label = saved_name
        elif upload and getattr(upload, "filename", ""):
            if not upload.filename.lower().endswith(".zip"):
                raise ValueError("Upload a .zip EduManage backup archive.")
            summary = backup_service.restore_from_zip(upload.stream)
            label = upload.filename
        else:
            raise ValueError("Select a saved backup or upload a .zip backup file.")
        log_action("backup.restore", "system", 0,
                   f"Restored {label} ({summary['rows']} rows, {summary['files']} files)", user=current_user)
        db.session.commit()
        flash(f"System restored from {label}: {summary['rows']} records across {summary['tables']} tables and {summary['files']} files.", "success")
    except ValueError as e:
        flash(str(e), "danger")
    except Exception:
        current_app.logger.exception("System restore failed")
        flash("Restore failed cleanly — existing database was not changed.", "danger")
    return redirect(url_for("owner.backup"))
