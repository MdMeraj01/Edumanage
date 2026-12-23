import gzip
import os
from datetime import timedelta
from flask import Flask, redirect, request, url_for, render_template, send_from_directory, abort
from flask_login import current_user
from config import config
from extensions import db, migrate, login_manager, csrf, limiter, mail

PUBLIC_MEDIA_FOLDERS = {"institute"}


def create_app(config_name=None):
    config_name = config_name or os.getenv("FLASK_ENV", "development")
    app = Flask(__name__)
    app.config.from_object(config.get(config_name, config["development"]))
    if app.testing and not (app.config.get("VAPID_PUBLIC_KEY") and app.config.get("VAPID_PRIVATE_KEY")):
        from app.services.push_service import generate_keys
        app.config["VAPID_PUBLIC_KEY"], app.config["VAPID_PRIVATE_KEY"] = generate_keys()
    if config_name == "production" and not app.testing and app.config.get("SECRET_KEY") in ("", "dev-only-change-me", None):
        raise RuntimeError("SECRET_KEY must be set to a strong random value in production.")
    if not app.testing:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    app.jinja_env.globals.setdefault("int", int)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    mail.init_app(app)

    from app import models  # noqa: F401  (register models for migrations)
    from app.utils.fast_cache import install_session_invalidation
    install_session_invalidation()
    _register_blueprints(app)
    _register_hooks(app)
    _register_errors(app)
    _register_cli(app)
    return app


def _register_blueprints(app):
    from app.blueprints.auth import bp as auth_bp
    from app.blueprints.owner import bp as owner_bp
    from app.blueprints.branches import bp as branches_bp
    from app.blueprints.settings import bp as settings_bp
    from app.blueprints.admissions import bp as admissions_bp
    from app.blueprints.students import bp as students_bp
    from app.blueprints.parents import bp as parents_bp
    from app.blueprints.teachers import bp as teachers_bp
    from app.blueprints.academics import bp as academics_bp
    from app.blueprints.batches import bp as batches_bp
    from app.blueprints.timetable import bp as timetable_bp
    from app.blueprints.attendance import bp as attendance_bp
    from app.blueprints.leave import bp as leave_bp
    from app.blueprints.exams import bp as exams_bp
    from app.blueprints.homework import bp as homework_bp
    from app.blueprints.materials import bp as materials_bp
    from app.blueprints.id_cards import bp as id_cards_bp
    from app.blueprints.certificates import bp as certificates_bp
    from app.blueprints.documents import bp as documents_bp
    from app.blueprints.verify import bp as verify_bp
    from app.blueprints.enquiries import bp as enquiries_bp, public_bp as enquire_bp
    from app.blueprints.notices import bp as notices_bp
    from app.blueprints.notifications import bp as notifications_bp
    from app.blueprints.communication import bp as communication_bp
    from app.blueprints.pwa import bp as pwa_bp
    from app.blueprints.site import bp as site_bp
    from app.blueprints.cms import bp as cms_bp
    from app.blueprints.push import bp as push_bp
    from app.blueprints.ai import bp as ai_bp
    from app.blueprints.fees import bp as fees_bp
    from app.blueprints.finance import bp as finance_bp
    from app.blueprints.payroll import bp as payroll_bp
    from app.blueprints.staff import bp as staff_bp
    from app.blueprints.branch_admin import bp as branch_admin_bp
    from app.blueprints.accountant import bp as accountant_bp
    from app.blueprints.teacher import bp as teacher_bp
    from app.blueprints.student import bp as student_bp
    from app.blueprints.parent import bp as parent_bp

    app.register_blueprint(auth_bp, url_prefix="/auth")
    for bp in (owner_bp, branches_bp, settings_bp, admissions_bp, students_bp, parents_bp, teachers_bp, staff_bp, academics_bp, batches_bp, timetable_bp, attendance_bp, leave_bp, exams_bp, homework_bp, materials_bp, id_cards_bp, certificates_bp, documents_bp, verify_bp, enquiries_bp, enquire_bp, notices_bp, notifications_bp, communication_bp, pwa_bp, push_bp, ai_bp, site_bp, cms_bp, fees_bp, finance_bp, payroll_bp, branch_admin_bp, accountant_bp,
               teacher_bp, student_bp, parent_bp):
        app.register_blueprint(bp)

    @app.route("/")
    def home():
        """The public website. The installed phone app opens with ?source=pwa and goes straight to the panel instead."""
        if request.args.get("source") == "pwa":
            from app.utils.helpers import dashboard_endpoint
            if current_user.is_authenticated:
                return redirect(url_for(dashboard_endpoint(current_user)))
            return redirect(url_for("auth.login"))
        from app.blueprints.site import render_home
        return render_home()

    @app.route("/media/<folder>/<path:filename>")
    def media(folder, filename):
        """Public images only (institute logo). Private uploads get permission-checked routes later."""
        if folder not in PUBLIC_MEDIA_FOLDERS:
            abort(404)
        from app.utils.file_upload import resolve_upload_path
        resolve_upload_path(folder, filename)
        resp = send_from_directory(os.path.join(app.config["UPLOAD_FOLDER"], folder), filename)
        resp.headers.setdefault("Cache-Control", "public, max-age=3600")
        return resp


def _register_hooks(app):
    _SKIP_PAGE_CACHE_PREFIXES = ("/auth/", "/ai/", "/verify/", "/notifications/", "/push/", "/media/", "/site-media/", "/static/", "/pwa/")

    @app.before_request
    def fast_page_cache_hit():
        if app.testing or request.method != "GET":
            return None
        from flask import session, Response
        uid = session.get("_user_id")
        if not uid or session.get("_flashes") or request.args.get("download") == "1":
            return None
        p = request.path or "/"
        if p.startswith(_SKIP_PAGE_CACHE_PREFIXES) or p.endswith((".pdf", ".xlsx", ".csv", ".png", ".jpg")):
            return None
        from app.utils.fast_cache import cached_get_response, get_version
        key = ("page", str(uid), session.get("csrf_token", ""), request.full_path, get_version())
        body = cached_get_response(key, ttl_seconds=90.0)
        if body is not None:
            resp = Response(body, status=200, mimetype="text/html")
            resp.headers["X-Em-Cache"] = "HIT"
            return resp
        return None

    @app.before_request
    def force_password_change():
        if (current_user.is_authenticated and current_user.must_change_password
                and request.endpoint not in ("auth.change_password", "auth.logout", "static")):
            return redirect(url_for("auth.change_password"))

    @app.context_processor
    def inject_globals():
        try:
            from app.services.site_service import institute_summary
            inst_name, inst_logo = institute_summary()
        except Exception:  # DB not ready (e.g. before migrations)
            db.session.rollback()
            inst_name, inst_logo = "EduManage", None
        unread = 0
        try:
            from flask_login import current_user
            if current_user.is_authenticated:
                from app.services.notification_service import unread_count
                unread = unread_count(current_user.id)
        except Exception:
            db.session.rollback()
        from app.services import ai_service
        return {
            "ai_enabled": ai_service.configured(),
            "institute_name": inst_name,
            "institute_logo": inst_logo,
            "unread_notifications": unread,
        }

    @app.template_filter("localtime")
    def localtime(value, fmt="%d %b %Y, %I:%M %p"):
        if not value:
            return "—"
        offset = timedelta(minutes=app.config["DISPLAY_UTC_OFFSET_MINUTES"])
        return (value + offset).strftime(fmt)

    @app.template_filter("inr")
    def inr(value):
        """12345.5 -> ₹12,345.50 (Indian digit grouping; whole rupees show no decimals)."""
        from decimal import Decimal
        d = Decimal(value or 0).quantize(Decimal("0.01"))
        sign, d = ("-", -d) if d < 0 else ("", d)
        whole, frac = f"{d:.2f}".split(".")
        head, tail = whole[:-3], whole[-3:]
        if head:
            parts = []
            while len(head) > 2:
                parts.insert(0, head[-2:])
                head = head[:-2]
            if head:
                parts.insert(0, head)
            whole = ",".join(parts) + "," + tail
        return f"{sign}₹{whole}" + ("" if frac == "00" else "." + frac)

    @app.after_request
    def push_leftovers(resp):
        """Safety net: send any notification that was queued during this request but not pushed yet."""
        try:
            if db.session.info.get("pending_push") or db.session.info.get("pending_push_batches"):
                from app.services import push_service
                push_service.dispatch_pending()
        except Exception:
            app.logger.exception("Push safety net failed")
        return resp

    @app.after_request
    def compress_response(resp):
        """Gzip compressible responses (>= 512 B) when the browser supports it."""
        if (app.testing or resp.direct_passthrough or resp.status_code < 200 or resp.status_code >= 300
                or "Content-Encoding" in resp.headers):
            return resp
        if "gzip" not in request.headers.get("Accept-Encoding", "").lower():
            return resp
        mt = (resp.mimetype or "").lower()
        if not (mt.startswith("text/") or mt in ("application/javascript", "application/json",
                                                 "application/xml", "image/svg+xml")):
            return resp
        data = resp.get_data()
        if len(data) < 512:
            return resp
        gz = gzip.compress(data, compresslevel=5)
        if len(gz) >= len(data):
            return resp
        resp.set_data(gz)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Content-Length"] = str(len(gz))
        resp.headers.add("Vary", "Accept-Encoding")
        return resp

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), payment=(), usb=(), geolocation=(self)")
        if request.is_secure:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.endpoint in ("auth.login", "auth.change_password"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    @app.after_request
    def store_fast_page_cache(resp):
        if (not app.testing and request.method == "GET" and resp.status_code == 200
                and not resp.direct_passthrough and (resp.mimetype or "").lower() == "text/html"
                and "X-Em-Cache" not in resp.headers and "Content-Encoding" not in resp.headers):
            from flask import session
            uid = session.get("_user_id")
            p = request.path or "/"
            if (uid and not session.get("_flashes") and request.args.get("download") != "1"
                    and not p.startswith(_SKIP_PAGE_CACHE_PREFIXES)
                    and not p.endswith((".pdf", ".xlsx", ".csv"))):
                from app.utils.fast_cache import store_get_response, get_version
                key = ("page", str(uid), session.get("csrf_token", ""), request.full_path, get_version())
                store_get_response(key, resp.get_data(), ttl_seconds=90.0)
        return resp


def _register_errors(app):
    for code in (403, 404, 500):
        app.register_error_handler(code, lambda e, c=code: (render_template(f"errors/{c}.html"), c))


def _register_cli(app):
    import click

    @app.cli.command("seed")
    def seed():
        """Create roles, permissions, institute, main branch and the Owner account."""
        from app.services.seed_service import seed_all
        for line in seed_all() or ["nothing to do - already seeded"]:
            click.echo(f"  + {line}")
        click.echo("Seed complete.")

    @app.cli.command("generate-dues")
    def generate_dues_cmd():
        """Create fee dues for active batch enrollments that have none yet."""
        from app.services.fee_service import generate_missing_dues
        click.echo(f"{generate_missing_dues()} fee due(s) created.")

    @app.cli.command("sync-permissions")
    def sync_permissions():
        """Re-apply default permissions to all roles (run after updating the app)."""
        from app.services.seed_service import sync_role_permissions
        click.echo("Updated roles: " + ", ".join(sync_role_permissions()))

    @app.cli.command("reset-password")
    @click.argument("username")
    @click.option("--force-change", is_flag=True, help="Ask the user to change it at next login.")
    def reset_password(username, force_change):
        """Set a new password for any user (also unlocks the account)."""
        from app.services.auth_service import find_user
        from app.utils.validators import validate_password_strength
        user = find_user(username)
        if not user:
            raise click.ClickException(f"No user found with username/email '{username}'.")
        pw = click.prompt("New password", hide_input=True, confirmation_prompt=True)
        problems = validate_password_strength(pw)
        if problems:
            raise click.ClickException("Password needs " + ", ".join(problems) + ".")
        user.set_password(pw)
        user.must_change_password = force_change
        user.failed_attempts = 0
        user.locked_until = None
        db.session.commit()
        click.echo(f"Password updated for {user.username}.")

    @app.cli.command("generate-vapid")
    def generate_vapid():
        """Print a new pair of push keys for .env (only needed if you want to choose your own keys)."""
        from app.services.push_service import generate_keys
        pub, priv = generate_keys()
        click.echo(f"VAPID_PUBLIC_KEY={pub}\nVAPID_PRIVATE_KEY={priv}\nVAPID_SUBJECT=mailto:office@yourinstitute.com")

    @app.cli.command("send-reminders")
    def send_reminders_cmd():
        """Daily reminders: fees, homework, exams, birthdays, enquiry follow-ups. Run once a day (evening is best)."""
        from app.services import reminder_service
        for name, n in reminder_service.run_daily().items():
            click.echo(f"{name}: {n}")

    @app.cli.command("send-class-reminders")
    def send_class_reminders_cmd():
        """Reminds teachers and students of classes starting in the next 30 minutes. Run every 10 minutes."""
        from app.services import reminder_service
        click.echo(f"class reminders: {reminder_service.run_class_reminders()}")

    @app.cli.command("ai-check")
    def ai_check():
        """Test the Gemini key from .env (sends one tiny request)."""
        from app.services import ai_service
        if not ai_service.configured():
            raise click.ClickException("GEMINI_API_KEY is empty (or AI_ENABLED=0) in .env.")
        ok, message = ai_service.check_connection()
        if not ok:
            raise click.ClickException(message)
        click.echo(f"OK - {message} (model: {app.config['GEMINI_MODEL']})")

    @app.cli.command("init-db")
    def init_db():
        """Quick table creation (use `flask db upgrade` for real migrations)."""
        db.create_all()
        click.echo("Tables created.")

    @app.cli.command("backup-create")
    @click.option("--db-only", is_flag=True, help="Export database tables only without uploaded media files.")
    def backup_create_cmd(db_only):
        """Create a full system ZIP backup inside backups/."""
        from app.services import backup_service
        fn, size_b, m = backup_service.save_backup_to_disk(include_uploads=not db_only)
        click.echo(f"Created {fn} ({size_b // 1024} KB, {m['total_rows']} rows, {m['file_count']} files).")

    @app.cli.command("backup-restore")
    @click.argument("zip_path")
    @click.option("--yes", is_flag=True, help="Skip interactive confirmation prompt.")
    def backup_restore_cmd(zip_path, yes):
        """Restore the full system database and uploads from a backup .zip file."""
        from app.services import backup_service
        if not yes and not click.confirm("This replaces all current database records with the backup. Continue?"):
            raise click.Abort()
        summary = backup_service.restore_from_zip(zip_path)
        click.echo(f"Restored {summary['rows']} rows across {summary['tables']} tables and {summary['files']} files.")
