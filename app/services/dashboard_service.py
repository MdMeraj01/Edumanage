"""Aggregated SQL analytics for Owner and Branch Admin dashboards (portable across PostgreSQL and SQLite)."""
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import func, case
from extensions import db
from app.models import (Payment, FeeDue, Expense, Enquiry, OPEN_ENQUIRY, AttendanceRecord, LectureSession,
                        Student, Admission, LeaveRequest, Testimonial)
from app.services import attendance_service as att
from app.utils.date_utils import local_now, utc_to_local


def _shift_month(year, month, delta):
    total = year * 12 + (month - 1) + delta
    return total // 12, (total % 12) + 1


def _month_series(today, count=6):
    out = []
    for offset in range(-(count - 1), 1):
        y, m = _shift_month(today.year, today.month, offset)
        d = date(y, m, 1)
        out.append((y, m, d.strftime("%b %y")))
    return out


def monthly_finance_chart(branch_id=None, today=None, months=6):
    today = today or local_now().date()
    series = _month_series(today, months)
    start_date = date(series[0][0], series[0][1], 1)

    pay_q = db.session.query(Payment.paid_on, func.coalesce(func.sum(Payment.amount - Payment.refunded_amount), 0)).filter(
        Payment.status == "active", Payment.paid_on >= start_date)
    exp_q = db.session.query(Expense.expense_date, func.coalesce(func.sum(Expense.amount), 0)).filter(
        Expense.status == "active", Expense.expense_date >= start_date)
    if branch_id is not None:
        pay_q = pay_q.filter(Payment.branch_id == branch_id)
        exp_q = exp_q.filter(Expense.branch_id == branch_id)

    inc_map, exp_map = {}, {}
    for dt, val in pay_q.group_by(Payment.paid_on).all():
        if dt:
            key = (dt.year, dt.month)
            inc_map[key] = inc_map.get(key, Decimal(0)) + Decimal(val or 0)
    for dt, val in exp_q.group_by(Expense.expense_date).all():
        if dt:
            key = (dt.year, dt.month)
            exp_map[key] = exp_map.get(key, Decimal(0)) + Decimal(val or 0)

    labels = [lbl for _, _, lbl in series]
    income = [round(float(inc_map.get((y, m), 0)), 2) for y, m, _ in series]
    expense = [round(float(exp_map.get((y, m), 0)), 2) for y, m, _ in series]
    cur_key = (today.year, today.month)
    return {
        "labels": labels,
        "income": income,
        "expense": expense,
        "month_income": Decimal(inc_map.get(cur_key, 0)),
        "month_expense": Decimal(exp_map.get(cur_key, 0)),
    }


def fee_breakdown(branch_id=None, today=None):
    today = today or local_now().date()
    due_bal = FeeDue.amount - FeeDue.discount - FeeDue.paid
    q = db.session.query(
        func.coalesce(func.sum(FeeDue.paid), 0),
        func.coalesce(func.sum(case(
            (db.and_(FeeDue.status.in_(("pending", "partial")), FeeDue.due_date < today, due_bal > 0), due_bal),
            else_=0,
        )), 0),
        func.coalesce(func.sum(case(
            (db.and_(FeeDue.status.in_(("pending", "partial")), FeeDue.due_date >= today, due_bal > 0), due_bal),
            else_=0,
        )), 0),
    ).filter(FeeDue.status != "cancelled")
    if branch_id is not None:
        q = q.filter(FeeDue.branch_id == branch_id)
    collected, overdue, upcoming = q.one()
    c_dec = Decimal(collected or 0)
    o_dec = Decimal(overdue or 0)
    u_dec = Decimal(upcoming or 0)
    return {
        "collected": c_dec,
        "overdue": o_dec,
        "upcoming": u_dec,
        "pending_total": o_dec + u_dec,
        "values": [round(float(c_dec), 2), round(float(u_dec), 2), round(float(o_dec), 2)],
    }


def attendance_trend(branch_id=None, today=None, days=7):
    today = today or local_now().date()
    start = today - timedelta(days=days - 1)
    q = (db.session.query(
        LectureSession.lecture_date,
        func.sum(case((AttendanceRecord.status.in_(("present", "late")), 1), else_=0)),
        func.count(AttendanceRecord.id),
    ).join(LectureSession, LectureSession.id == AttendanceRecord.session_id)
     .filter(LectureSession.lecture_date >= start, LectureSession.lecture_date <= today))
    if branch_id is not None:
        q = q.filter(LectureSession.branch_id == branch_id)

    by_day = {}
    for dt, ok_cnt, tot_cnt in q.group_by(LectureSession.lecture_date).all():
        by_day[dt] = (int(ok_cnt or 0), int(tot_cnt or 0))

    labels, pct, present_counts, total_counts = [], [], [], []
    sum_ok = sum_tot = 0
    for i in range(days):
        d = start + timedelta(days=i)
        labels.append(d.strftime("%d %b"))
        ok_cnt, tot_cnt = by_day.get(d, (0, 0))
        sum_ok += ok_cnt
        sum_tot += tot_cnt
        present_counts.append(ok_cnt)
        total_counts.append(tot_cnt)
        pct.append(round(ok_cnt * 100 / tot_cnt, 1) if tot_cnt else 0)

    today_ok, today_tot = by_day.get(today, (0, 0))
    return {
        "labels": labels,
        "pct": pct,
        "has_data": sum_tot > 0,
        "today_pct": round(today_ok * 100 / today_tot, 1) if today_tot else None,
        "week_pct": round(sum_ok * 100 / sum_tot, 1) if sum_tot else None,
    }


def enquiry_funnel(branch_id=None):
    q = db.session.query(Enquiry.status, func.count(Enquiry.id))
    if branch_id is not None:
        q = q.filter(Enquiry.branch_id == branch_id)
    counts = dict(q.group_by(Enquiry.status).all())
    open_n = sum(counts.get(s, 0) for s in OPEN_ENQUIRY)
    conv_n = counts.get("converted", 0)
    lost_n = counts.get("lost", 0)
    return {
        "open": open_n,
        "converted": conv_n,
        "lost": lost_n,
        "total": open_n + conv_n + lost_n,
        "values": [open_n, conv_n, lost_n],
    }


def owner_analytics(branches, today=None):
    today = today or local_now().date()
    month_start = today.replace(day=1)

    stu_by_branch = dict(
        db.session.query(Student.branch_id, func.count(Student.id))
        .filter(Student.status == "active").group_by(Student.branch_id).all()
    )
    pay_by_branch = dict(
        db.session.query(Payment.branch_id, func.coalesce(func.sum(Payment.amount - Payment.refunded_amount), 0))
        .filter(Payment.status == "active", Payment.paid_on >= month_start)
        .group_by(Payment.branch_id).all()
    )

    branch_labels = [b.name for b in branches]
    branch_students = [int(stu_by_branch.get(b.id, 0)) for b in branches]
    branch_income = [round(float(pay_by_branch.get(b.id, 0) or 0), 2) for b in branches]

    q_row = db.session.query(
        db.session.query(func.count(Admission.id)).filter(Admission.status == "pending").scalar_subquery(),
        db.session.query(func.count(LeaveRequest.id)).filter(LeaveRequest.status == "pending").scalar_subquery(),
        db.session.query(func.count(Testimonial.id)).filter(Testimonial.published.is_(False)).scalar_subquery(),
    ).one()

    return {
        "finance": monthly_finance_chart(today=today),
        "fees": fee_breakdown(today=today),
        "attendance": attendance_trend(today=today),
        "funnel": enquiry_funnel(),
        "branch_students": stu_by_branch,
        "branch_month_income": {b.id: Decimal(pay_by_branch.get(b.id, 0) or 0) for b in branches},
        "branch_compare": {"labels": branch_labels, "students": branch_students, "income": branch_income},
        "queues": {
            "admissions": int(q_row[0] or 0),
            "leaves": int(q_row[1] or 0),
            "reviews": int(q_row[2] or 0),
        },
    }


def branch_analytics(branch_id, today=None, sessions=(), leave_map=None):
    today = today or local_now().date()
    schedule = []
    for s in sorted((x for x in sessions if not x.cancelled), key=lambda x: x.start_at)[:6]:
        key, label, css = att.session_state(
            s, teacher_on_leave=att._teacher_is_on_leave(leave_map or {}, s.teacher_id, today)
        )
        schedule.append({
            "id": s.id,
            "subject": s.batch.subject.name if s.batch and s.batch.subject else s.batch.name,
            "batch": s.batch.name if s.batch else "",
            "teacher": s.teacher.full_name if s.teacher else "",
            "start": utc_to_local(s.start_at).strftime("%I:%M %p"),
            "end": utc_to_local(s.end_at).strftime("%I:%M %p"),
            "label": label,
            "css": css,
        })

    return {
        "finance": monthly_finance_chart(branch_id=branch_id, today=today),
        "fees": fee_breakdown(branch_id=branch_id, today=today),
        "attendance": attendance_trend(branch_id=branch_id, today=today),
        "pending_leaves": LeaveRequest.query.filter_by(branch_id=branch_id, status="pending").count(),
        "schedule": schedule,
    }
