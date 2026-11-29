"""Automatic reminders. Run `send-reminders` once a day and `send-class-reminders` every 10 minutes (Windows Task Scheduler
or cron), or press "Send reminders now" on the Messages page. Each reminder is remembered, so running twice never repeats it.

Daily:   fee due tomorrow / today / 3, 7 and 14 days late  -> that student and parents
         homework due tomorrow (not yet done)               -> that batch's students and parents
         exam tomorrow                                      -> that batch's students, parents and the teacher
         enquiry follow-ups waiting                         -> the branch admins
         birthdays                                          -> the student (greeting) and parents
Classes: a class starting within 30 minutes                -> the teacher, the students and parents
"""
from datetime import datetime, timedelta
from decimal import Decimal
from extensions import db
from app.models import (FeeDue, Homework, HomeworkCheck, ExamPaper, Exam, Enquiry, OPEN_ENQUIRY, Student, LectureSession,
                        Institute, ReminderSent)
from app.services import attendance_service, events, notification_service as ns
from app.utils.date_utils import local_now, utc_to_local

FEE_STEPS = (1, 0, -3, -7, -14)           # days until due (negative = days late)


def _once(key):
    if ReminderSent.query.filter_by(key=key).first():
        return False
    db.session.add(ReminderSent(key=key))
    return True


def _in_branch(query, column, branch_id):
    return query.filter(column == branch_id) if branch_id else query


# ---------------------------------------------------------------- daily
def fees(today, branch_id=None):
    days = [today + timedelta(days=d) for d in FEE_STEPS]
    dues = _in_branch(FeeDue.query.filter(FeeDue.status.in_(("pending", "partial")), FeeDue.due_date.in_(days)),
                      FeeDue.branch_id, branch_id).all()
    active = {s.id for s in Student.query.filter(Student.id.in_(list({d.student_id for d in dues}) or [0]),
                                                 Student.status == "active").all()}
    groups = {}
    for d in dues:
        if d.student_id in active and d.balance > 0:
            groups.setdefault((d.student_id, d.due_date), []).append(d)
    sent = 0
    for (sid, due_date), items in groups.items():
        delta = (due_date - today).days
        if not _once(f"fee:{sid}:{due_date.isoformat()}:{delta}"):
            continue
        total = sum((d.balance for d in items), Decimal("0"))
        title = {1: "Fee due tomorrow", 0: "Fee due today"}.get(delta, f"Fee overdue by {-delta} days")
        events._side([sid], "fee", f"{title}: {events.rupees(total)}", ", ".join(d.label for d in items)[:200], events.FEES)
        sent += 1
    return sent


def homework(today, branch_id=None):
    sent = 0
    for hw in _in_branch(Homework.query.filter(Homework.due_date == today + timedelta(days=1)), Homework.branch_id, branch_id).all():
        if not _once(f"hw:{hw.id}:tomorrow"):
            continue
        done = {c.student_id for c in HomeworkCheck.query.filter_by(homework_id=hw.id, status="done").all()}
        ids = [s for s in events.batch_student_ids(hw.batch_id) if s not in done]
        events._side(ids, "homework", f"Homework due tomorrow: {hw.title}", hw.batch.subject.name,
                     (f"/student/homework/{hw.id}", f"/parent/child/{{sid}}/homework/{hw.id}"))
        sent += 1
    return sent


def exams(today, branch_id=None):
    sent = 0
    q = ExamPaper.query.join(Exam, Exam.id == ExamPaper.exam_id).filter(ExamPaper.exam_date == today + timedelta(days=1))
    for p in _in_branch(q, Exam.branch_id, branch_id).all():
        if not _once(f"exam:{p.id}:tomorrow"):
            continue
        events._side(events.batch_student_ids(p.batch_id), "exam", f"Exam tomorrow: {p.exam.name}",
                     f"{p.batch.subject.name}. Max marks {p.max_marks:g}.", events.EXAMS)
        ns.notify([events._teacher_user(p.batch.teacher_id)], "exam", f"Exam tomorrow: {p.exam.name}", p.batch.name,
                  f"/exams/{p.exam_id}")
        sent += 1
    return sent


def enquiries(today, branch_id=None):
    rows = (db.session.query(Enquiry.branch_id, db.func.count(Enquiry.id))
            .filter(Enquiry.status.in_(OPEN_ENQUIRY), Enquiry.next_follow_up <= today).group_by(Enquiry.branch_id).all())
    sent = 0
    for bid, count in rows:
        if branch_id and bid != branch_id:
            continue
        if not _once(f"enq:{bid}:{today.isoformat()}"):
            continue
        ns.notify(ns.branch_admin_user_ids(bid), "enquiry", f"{count} enquiry follow-up{'s' if count != 1 else ''} to do",
                  "Open the list to see who to call today.", "/enquiries/?due=today")
        sent += 1
    return sent


def birthdays(today, branch_id=None):
    inst = Institute.query.first()
    place = inst.name if inst else "the institute"
    q = Student.query.filter(Student.status == "active", db.extract("month", Student.dob) == today.month,
                             db.extract("day", Student.dob) == today.day)
    sent = 0
    for s in _in_branch(q, Student.branch_id, branch_id).all():
        if not _once(f"bday:{s.id}:{today.year}"):
            continue
        first = (s.full_name or "").split()[0] if s.full_name else "there"

        def title(sid, role, first=first, name=s.full_name):
            return f"Happy birthday, {first}! 🎂" if role == "student" else f"Today is {name}'s birthday 🎂"
        events._side([s.id], "birthday", title,
                     lambda sid, place=place: f"Everyone at {place} wishes you a wonderful year ahead.",
                     events.HOME)
        sent += 1
    return sent


def run_daily(branch_id=None, today=None):
    today = today or local_now().date()
    out = {"fees": fees(today, branch_id), "homework": homework(today, branch_id), "exams": exams(today, branch_id),
           "enquiries": enquiries(today, branch_id), "birthdays": birthdays(today, branch_id)}
    ns.commit_and_push()
    return out


# ---------------------------------------------------------------- classes
def run_class_reminders(branch_id=None, window_minutes=30, now_utc=None):
    now_utc = now_utc or datetime.utcnow()
    day = (now_utc + (local_now() - datetime.utcnow())).date()          # today's date where the institute is
    attendance_service.ensure_sessions(day, branch_id)
    q = LectureSession.query.filter(LectureSession.lecture_date == day, LectureSession.cancelled.is_(False),
                                    LectureSession.start_at > now_utc,
                                    LectureSession.start_at <= now_utc + timedelta(minutes=window_minutes))
    sent = 0
    for s in _in_branch(q, LectureSession.branch_id, branch_id).all():
        if not _once(f"lec:{s.id}"):
            continue
        when = f"{utc_to_local(s.start_at):%I:%M %p}".lstrip("0")
        title, body = f"Class starts soon: {s.batch.subject.name}", f"{when} · {s.batch.name}"
        events._side(events.batch_student_ids(s.batch_id), "timetable", title, body, events.HOME)
        ns.notify([events._teacher_user(s.teacher_id)], "timetable", title, body, f"/attendance/session/{s.id}")
        sent += 1
    ns.commit_and_push()
    return sent
