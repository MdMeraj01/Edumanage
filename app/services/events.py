"""Who gets which notification.

Each function here is called right after the real action was saved (always through `notification_service.safely`), and it
tells exactly the people the action is about - nobody else:
  - a payment, discount or refund        -> that student and that student's parents
  - an absence or late mark              -> that student and parents (not the rest of the class)
  - a leave decision                     -> the person who asked (and the student's parents)
  - a salary slip or payment             -> that teacher / staff member
  - a class cancelled                    -> the batch's students, their parents and the teacher
  ... and so on. Students and parents are sent different links (parents need the child's id in the link).
"""
from decimal import Decimal
from extensions import db
from app.models import (Student, Teacher, Staff, Batch, BatchStudent, User, Role, Parent, StudentParent)
from app.services import notification_service as ns
from app.utils.date_utils import utc_to_local

# links inside the site: (student link, parent link). {sid} is replaced by the child's id.
FEES = ("/student/fees", "/parent/child/{sid}/fees")
ATTENDANCE = ("/student/attendance", "/parent/child/{sid}/attendance")
HOME = ("/student/dashboard", "/parent/dashboard")
DOCUMENTS = ("/student/documents", "/parent/child/{sid}/documents")
EXAMS = ("/student/exams", "/parent/child/{sid}/exams")
LEAVE = ("/leave/", "/leave/")


def rupees(value):
    v = Decimal(value or 0)
    return "₹" + (f"{v:,.0f}" if v == v.to_integral() else f"{v:,.2f}")


def _side(student_ids, kind, title, body, links, **kw):
    return ns.notify_student_side(student_ids, kind, title, body, links[0], links[1], **kw)


def batch_student_ids(batch_id):
    rows = (db.session.query(BatchStudent.student_id).join(Student, Student.id == BatchStudent.student_id)
            .filter(BatchStudent.batch_id == batch_id, BatchStudent.status == "active", Student.status == "active").all())
    return [r[0] for r in rows]


def _names(student_ids):
    return {s.id: s.full_name for s in Student.query.filter(Student.id.in_(list(student_ids) or [0])).all()}


def _teacher_user(teacher_id):
    t = db.session.get(Teacher, teacher_id) if teacher_id else None
    return t.user_id if t else None


# ---------------------------------------------------------------- fees
def fee_payment(payment):
    _side([payment.student_id], "fee", f"Payment received: {rupees(payment.amount)}",
          f"Receipt {payment.receipt_no} · {payment.mode.replace('_', ' ')}", FEES)


def fee_payment_cancelled(payment):
    _side([payment.student_id], "fee", f"Payment cancelled: receipt {payment.receipt_no}",
          f"{rupees(payment.amount)} was cancelled by the office. Please ask them if this is a surprise.", FEES)


def fee_refund(refund):
    _side([refund.student_id], "fee", f"Refund processed: {rupees(refund.amount)}",
          f"Refund {refund.refund_no} · {refund.mode.replace('_', ' ')}", FEES)


def fee_discount(due):
    if Decimal(due.discount or 0) > 0:
        _side([due.student_id], "fee", f"Discount of {rupees(due.discount)} given",
              f"{due.label}. Amount to pay now: {rupees(due.balance)}.", FEES)


def fee_charge(due):
    _side([due.student_id], "fee", f"New fee added: {due.label}", f"{rupees(due.amount)} due on {due.due_date:%d %b %Y}", FEES)


def fee_due_cancelled(due):
    _side([due.student_id], "fee", f"Fee removed: {due.label}", "This fee no longer has to be paid.", FEES)


# ---------------------------------------------------------------- batches and timetable
def enrolled(enr):
    batch, student = enr.batch, enr.student
    teacher = f"Teacher: {batch.teacher.full_name}" if batch.teacher else ""
    _side([student.id], "batch", f"You joined {batch.name}", teacher or "Welcome!", HOME)
    ns.notify([_teacher_user(batch.teacher_id)], "batch", f"New student: {student.full_name}", f"Joined {batch.name}",
              "/teacher/dashboard")


def left_batch(enr):
    _side([enr.student_id], "batch", f"You left {enr.batch.name}", "You will not get new lectures or homework from this batch.", HOME)


def teacher_changed(batch, old_teacher_id, new_teacher_id):
    if old_teacher_id == new_teacher_id:
        return
    ns.notify([_teacher_user(new_teacher_id)], "batch", f"You now teach {batch.name}", "Open your dashboard for the timetable.",
              "/teacher/dashboard")
    ns.notify([_teacher_user(old_teacher_id)], "batch", f"You no longer teach {batch.name}", None, "/teacher/dashboard")
    new = db.session.get(Teacher, new_teacher_id) if new_teacher_id else None
    if new:
        _side(batch_student_ids(batch.id), "batch", f"New teacher for {batch.name}", f"Your teacher is now {new.full_name}.", HOME)


def slot_changed(batch, added, text, teacher_id=None):
    verb = "New lecture" if added else "Lecture removed"
    _side(batch_student_ids(batch.id), "timetable", f"Timetable changed: {batch.name}", f"{verb}: {text}", HOME)
    ns.notify([_teacher_user(teacher_id or batch.teacher_id)], "timetable", f"{verb}: {batch.name}", text, "/teacher/dashboard")


def lecture_cancelled(session, cancelled):
    start = utc_to_local(session.start_at)
    when = f"{start:%a %d %b, %I:%M %p}".replace(" 0", " ")
    subject = session.batch.subject.name
    if cancelled:
        title, body = f"Class cancelled: {subject}", f"{when}." + (f" {session.note}" if session.note else "")
    else:
        title, body = f"Class is on again: {subject}", f"{when}."
    _side(batch_student_ids(session.batch_id), "timetable", title, body, HOME)
    ns.notify([_teacher_user(session.teacher_id)], "timetable", title, body, f"/attendance/session/{session.id}")


# ---------------------------------------------------------------- attendance
def attendance_marked(session, flagged):
    """flagged = [(student_id, 'absent' | 'late')] - only people whose mark changed to one of these."""
    if not flagged:
        return
    status = dict(flagged)
    names = _names(status)
    subject = session.batch.subject.name
    day = f"{session.lecture_date:%d %b}"

    def title(sid, role):
        word = "absent" if status[sid] == "absent" else "late"
        return f"You were marked {word}" if role == "student" else f"{names.get(sid, 'Your child')} was marked {word}"
    _side(list(status), "attendance", title, lambda sid: f"{subject} on {day} ({session.batch.name})", ATTENDANCE)


def student_checkin(session, student):
    when = utc_to_local(session.start_at)
    _side([student.id], "attendance", f"{student.full_name} reached class",
          f"{session.batch.subject.name} · {when:%I:%M %p}".replace(" 0", " "), ATTENDANCE, roles=("parent",))


# ---------------------------------------------------------------- leave
def _leave_person(req):
    return req.student.full_name if req.kind == "student" else req.teacher.full_name


def leave_applied(req):
    ns.notify(ns.branch_admin_user_ids(req.branch_id), "leave", f"Leave request: {_leave_person(req)}",
              f"{req.from_date:%d %b} to {req.to_date:%d %b} · {req.reason}", "/leave/", exclude=[req.requested_by])


def leave_decided(req):
    word = "approved" if req.status == "approved" else "not approved"
    body = f"{req.from_date:%d %b} to {req.to_date:%d %b}" + (f" · {req.decision_note}" if req.decision_note else "")
    title = f"Leave {word}"
    skip = [req.decided_by]
    ns.notify([req.requested_by], "leave", title, body, "/leave/", exclude=skip)
    if req.kind == "student":
        _side([req.student_id], "leave", title, body, LEAVE, exclude=skip + [req.requested_by])
    elif req.teacher and req.teacher.user_id != req.requested_by:
        ns.notify([req.teacher.user_id], "leave", title, body, "/leave/", exclude=skip)


# ---------------------------------------------------------------- salary
def _payee_user(payroll):
    if payroll.teacher_id:
        t = db.session.get(Teacher, payroll.teacher_id)
        return t.user_id if t else None, "/payroll/my"
    s = db.session.get(Staff, payroll.staff_id) if payroll.staff_id else None
    if s and s.user_id:
        role = db.session.get(User, s.user_id).role_name
        return s.user_id, ("/payroll/my" if role == "accountant" else "/")
    return None, "/"


def salary_ready(payroll):
    uid, link = _payee_user(payroll)
    ns.notify([uid], "salary", f"Salary slip ready: {payroll.month:%B %Y}", f"Net salary {rupees(payroll.net_amount)}.", link)


def salary_paid(sp):
    uid, link = _payee_user(sp.payroll)
    ns.notify([uid], "salary", f"Salary paid: {rupees(sp.amount)}",
              f"{sp.payroll.month:%B %Y} · {sp.mode.replace('_', ' ')}", link)


def salary_payment_cancelled(sp):
    uid, link = _payee_user(sp.payroll)
    ns.notify([uid], "salary", f"Salary payment cancelled: {rupees(sp.amount)}",
              f"{sp.payroll.month:%B %Y}. Please check with the office.", link)


# ---------------------------------------------------------------- exams, homework, materials
def exam_papers_added(exam, papers):
    per_student = {}
    for p in papers:
        line = f"{p.batch.subject.name} on {p.exam_date:%d %b}"
        for sid in batch_student_ids(p.batch_id):
            per_student.setdefault(sid, []).append(line)
        ns.notify([_teacher_user(p.batch.teacher_id)], "exam", f"Exam paper: {exam.name}",
                  f"{p.batch.name} on {p.exam_date:%d %b}. You will enter the marks.", f"/exams/{exam.id}")
    _side(list(per_student), "exam", f"Exam scheduled: {exam.name}", lambda sid: "; ".join(per_student[sid]), EXAMS)


def homework_checked(hw, flagged):
    """flagged = [(student_id, 'not_done' | 'partial')] - only people whose note changed to one of these."""
    if not flagged:
        return
    status = dict(flagged)
    names = _names(status)

    def title(sid, role):
        word = "not done" if status[sid] == "not_done" else "partly done"
        return f"Homework {word}: {hw.title}" if role == "student" else f"{names.get(sid, 'Your child')}: homework {word}"
    _side(list(status), "homework", title, lambda sid: f"{hw.batch.subject.name}. Last date {hw.due_date:%d %b}.",
          (f"/student/homework/{hw.id}", f"/parent/child/{{sid}}/homework/{hw.id}"))


def material_shared(m):
    _side(batch_student_ids(m.batch_id), "material", f"New study material: {m.title}", m.batch.subject.name,
          ("/student/materials", None), roles=("student",))


def library_doc(doc):
    students = Student.query.filter(Student.status == "active")
    teachers = Teacher.query.filter(Teacher.status == "active", Teacher.user_id.isnot(None))
    if doc.branch_id:
        students, teachers = students.filter(Student.branch_id == doc.branch_id), teachers.filter(Teacher.branch_id == doc.branch_id)
    if doc.audience in ("all", "students"):
        _side([s.id for s in students.all()], "document", f"New document: {doc.title}", doc.category_label, DOCUMENTS)
    if doc.audience in ("all", "teachers"):
        ns.notify([t.user_id for t in teachers.all()], "document", f"New document: {doc.title}", doc.category_label,
                  "/documents/", exclude=[doc.uploaded_by])
    if doc.audience == "all":
        ns.notify(ns.branch_admin_user_ids(doc.branch_id), "document", f"New document: {doc.title}", doc.category_label,
                  "/documents/", exclude=[doc.uploaded_by])


# ---------------------------------------------------------------- cards and accounts
def id_card_issued(card):
    title, body = "Your ID card is ready", f"Card {card.card_no}, valid till {card.valid_until:%d %b %Y}."
    if card.person_kind == "student":
        _side([card.person_id], "idcard", title, body, DOCUMENTS)
        return
    model = Teacher if card.person_kind == "teacher" else Staff
    person = db.session.get(model, card.person_id)
    if person and person.user_id:
        ns.notify([person.user_id], "idcard", title, body, "/", exclude=[card.issued_by])


def password_reset(user):
    ns.notify([user.id], "security", "Your password was reset",
              "The office reset your password. If you did not ask for this, tell the office.", "/change-password")
