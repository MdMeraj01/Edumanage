from flask import Blueprint, render_template
from flask_login import current_user
from app.models import Student, Teacher, Staff, Admission, Batch, BranchGeo
from app.services import attendance_service as att
from app.utils.date_utils import local_now
from app.utils.decorators import role_required

bp = Blueprint("branch_admin", __name__, url_prefix="/branch-admin")


@bp.route("/dashboard")
@role_required("branch_admin")
def dashboard():
    bid = current_user.branch_id
    today = local_now().date()
    sessions = att.ensure_sessions(today, branch_id=bid)
    leave_map = att.teacher_leave_ranges([s.teacher_id for s in sessions], today, today)
    tally = {}
    for s in sessions:
        key = att.session_state(s, teacher_on_leave=att._teacher_is_on_leave(leave_map, s.teacher_id, today))[0]
        tally[key] = tally.get(key, 0) + 1
    stats = {
        "students": Student.query.filter_by(branch_id=bid, status="active").count(),
        "teachers": Teacher.query.filter_by(branch_id=bid, status="active").count(),
        "staff": Staff.query.filter_by(branch_id=bid, status="active").count(),
        "pending": Admission.query.filter_by(branch_id=bid, status="pending").count(),
        "batches": Batch.query.filter_by(branch_id=bid, status="active").count(),
        "today": len(sessions),
        "running": tally.get("running", 0),
        "problems": tally.get("late", 0) + tally.get("missed", 0),
    }
    from app.services import enquiry_service, dashboard_service
    leads = enquiry_service.due_counts_for_branch(bid) if current_user.has_permission("enquiries.view") else None
    analytics = dashboard_service.branch_analytics(bid, today, sessions, leave_map)
    chart_payload = {
        "attendance": {"labels": analytics["attendance"]["labels"], "pct": analytics["attendance"]["pct"]},
        "fees": analytics["fees"]["values"],
        "finance": {k: analytics["finance"][k] for k in ("labels", "income", "expense")},
    }
    return render_template("branch_admin/dashboard.html", stats=stats, leads=leads, analytics=analytics,
                           chart_payload=chart_payload,
                           geo_missing=BranchGeo.query.filter_by(branch_id=bid).first() is None)
