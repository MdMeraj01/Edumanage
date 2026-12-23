import io
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
import pytest
from extensions import db
from app.models import (User, PushSubscription, Notification, FeeDue, Payment, Refund, Homework, Exam, ExamPaper, Enquiry,
                        LectureSession, LeaveRequest, Payroll, SalaryPayment, ReminderSent, IdCard, StudyMaterial)
from app.services import (push_service, notification_service, reminder_service, events, academic_service, idcard_service)
from conftest import make_user, login, add_branch, flashes
from test_batches import mk_teacher, mk_student, mk_batch, main_branch, admin, slot
from test_homework import user_client, parent_client, enroll_direct
from test_fees import three_month_batch, enroll as enroll_fee, pay, dues_of
from test_attendance import mk_session, set_geo, NEAR, enroll as enroll_yesterday
from test_finance import accountant, set_salary, PREV_ARG

from datetime import datetime as _dt, timedelta as _td
from config import BaseConfig as _Cfg

# "today" in the institute's own time zone (same rule the services use), computed without needing an app context
TODAY = (_dt.utcnow() + _td(minutes=_Cfg.DISPLAY_UTC_OFFSET_MINUTES)).date()


# ------------------------------------------------------------------ helpers
def sub_data(n):
    return {"endpoint": f"https://push.example.com/send/{n}", "keys": {"p256dh": "B" + "x" * 86, "auth": "a" * 22}}


def add_device(user, n):
    push_service.save_subscription(user, sub_data(n), "Mozilla/5.0 (Linux; Android 14) AppleWebKit Chrome/120 Mobile Safari")
    return sub_data(n)["endpoint"]


@pytest.fixture
def pushes(monkeypatch):
    """Every push that would reach a phone: [(endpoint, payload dict)]."""
    sent = []
    monkeypatch.setattr(push_service, "_deliver",
                        lambda info, payload, priv, subject: sent.append((info["endpoint"], json.loads(payload))))
    return sent


def user_of(name):
    return User.query.filter_by(username=name).one()


def mk_world(client):
    """Main branch, teacher tina, students Asha + Bilal, their parents pat + pam - everyone has a login and one phone."""
    main = main_branch()
    teacher = mk_teacher(main)
    s1, s2 = mk_student(main, "Asha"), mk_student(main, "Bilal")
    clients = {"asha": user_client(client, "student", "asha", student=s1), "bilal": user_client(client, "student", "bilal", student=s2),
               "tina": user_client(client, "teacher", "tina", teacher=teacher),
               "pat": parent_client(client, "pat", s1), "pam": parent_client(client, "pam", s2)}
    eps = {name: add_device(user_of(name), i) for i, name in enumerate(clients, start=1)}
    return main, teacher, s1, s2, clients, eps


def who(pushes, eps, title_part=None):
    """Names of the people whose phones got a push (optionally only those whose title contains a text)."""
    by_ep = {ep: name for name, ep in eps.items()}
    return sorted({by_ep[ep] for ep, p in pushes if ep in by_ep and (title_part is None or title_part in p["title"])})


def notes(name, kind=None):
    q = Notification.query.filter_by(user_id=user_of(name).id)
    if kind:
        q = q.filter_by(kind=kind)
    return q.order_by(Notification.id).all()


def anon(client):
    return client.application.test_client()


# ------------------------------------------------------------------ the installable app
def test_manifest_service_worker_offline_page_and_icons(client):
    pub = anon(client)
    m = pub.get("/manifest.webmanifest")
    assert m.status_code == 200 and m.mimetype == "application/manifest+json"
    data = json.loads(m.data)
    assert data["display"] == "standalone" and data["scope"] == "/" and data["start_url"].startswith("/")
    sizes = {(i["sizes"], i["purpose"]) for i in data["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("192x192", "maskable"), ("512x512", "maskable")} <= sizes
    sw = pub.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.mimetype and sw.headers["Service-Worker-Allowed"] == "/"
    assert b"addEventListener(\"push\"" in sw.data and b"setAppBadge" in sw.data and b"notificationclick" in sw.data
    assert pub.get("/offline").status_code == 200
    from PIL import Image
    for name, size in [("192.png", 192), ("512.png", 512), ("maskable-512.png", 512), ("180.png", 180), ("badge.png", 96)]:
        r = pub.get(f"/pwa/icon/{name}")
        assert r.status_code == 200 and r.mimetype == "image/png" and Image.open(io.BytesIO(r.data)).size == (size, size), name
    for bad in ("123.png", "x.png", "maskable-badge.png", "192.jpg"):
        assert pub.get(f"/pwa/icon/{bad}").status_code == 404
    again = pub.get("/pwa/icon/192.png", headers={"If-None-Match": pub.get("/pwa/icon/192.png").headers["ETag"]})
    assert again.status_code == 304


def test_pages_link_the_manifest_and_load_the_app_script(client):
    html = anon(client).get("/login").data
    assert b'rel="manifest"' in html and b"apple-touch-icon" in html and b"js/pwa.js" in html and b'name="csrf-token"' in html
    main_branch()
    c = user_client(client, "student", "asha", student=mk_student(main_branch(), "Asha"))
    page = c.get("/student/dashboard").data
    assert b'data-user-id="' in page and b"js-bell-badge" in page and b'id="pushPrompt"' in page and b'id="iosPrompt"' in page
    assert b"Notification settings" in page


# ------------------------------------------------------------------ devices
def test_subscribe_validates_and_belongs_to_the_signed_in_person(client):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    asha = clients["asha"]
    assert anon(client).post("/push/subscribe", json=sub_data(50)).status_code in (302, 401)
    assert asha.get("/push/key").get_json() == {"enabled": True, "key": client.application.config["VAPID_PUBLIC_KEY"]}
    ok = asha.post("/push/subscribe", json=sub_data(50), headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/120 Mobile"})
    assert ok.status_code == 200 and ok.get_json()["ok"] and "Android" in ok.get_json()["device"]
    assert PushSubscription.query.filter_by(user_id=user_of("asha").id).count() == 2
    bad_endpoint = dict(sub_data(51), endpoint="http://insecure.example.com/x")
    assert asha.post("/push/subscribe", json=bad_endpoint).status_code == 400
    assert asha.post("/push/subscribe", json=dict(sub_data(52), keys={"p256dh": "short", "auth": "x"})).status_code == 400
    assert asha.post("/push/subscribe", json={}).status_code == 400
    # a phone shared by two people goes to whoever is signed in now
    clients["bilal"].post("/push/subscribe", json=sub_data(50))
    row = PushSubscription.query.filter_by(endpoint=sub_data(50)["endpoint"]).one()
    assert row.user_id == user_of("bilal").id
    # nobody can remove somebody else's phone
    asha.post("/push/unsubscribe", json={"endpoint": sub_data(50)["endpoint"]})
    assert PushSubscription.query.filter_by(endpoint=sub_data(50)["endpoint"]).count() == 1
    clients["bilal"].post("/push/unsubscribe", json={"endpoint": sub_data(50)["endpoint"]})
    assert PushSubscription.query.filter_by(endpoint=sub_data(50)["endpoint"]).count() == 0


def test_only_the_newest_eight_devices_are_kept(client):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    me = user_of("asha")
    for n in range(100, 110):
        add_device(me, n)
    assert PushSubscription.query.filter_by(user_id=me.id).count() == push_service.MAX_DEVICES_PER_USER
    assert PushSubscription.query.filter_by(endpoint=sub_data(109)["endpoint"]).count() == 1


def test_settings_page_lists_own_devices_and_removes_only_own(client):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    page = clients["asha"].get("/notifications/settings")
    assert page.status_code == 200 and b"Chrome on Android" in page.data and b"data-push-enable" in page.data
    mine = PushSubscription.query.filter_by(user_id=user_of("asha").id).one()
    theirs = PushSubscription.query.filter_by(user_id=user_of("bilal").id).one()
    clients["asha"].post(f"/push/devices/{theirs.id}/delete")
    assert PushSubscription.query.filter_by(id=theirs.id).count() == 1
    clients["asha"].post(f"/push/devices/{mine.id}/delete")
    assert PushSubscription.query.filter_by(id=mine.id).count() == 0


# ------------------------------------------------------------------ delivery
def test_push_goes_at_once_to_the_right_devices_with_the_unread_count(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    me = user_of("asha")
    notification_service.safely(notification_service.notify, [me.id], "notice", "Holiday", "Closed Monday", "/notices/1")
    notification_service.safely(notification_service.notify, [me.id], "notice", "Second", None, "/notices/2")
    assert who(pushes, eps) == ["asha"] and len(pushes) == 2
    first, second = pushes[0][1], pushes[1][1]
    n1 = Notification.query.filter_by(title="Holiday").one()
    assert first["title"] == "Holiday" and first["body"] == "Closed Monday" and first["url"] == f"/notifications/{n1.id}/go"
    assert first["tag"] == f"n{n1.id}" and first["unread"] == 1 and second["unread"] == 2
    assert first["badge"].endswith("/pwa/icon/badge.png") and first["icon"].endswith("/pwa/icon/192.png")
    # tapping it opens the right page and counts it as read
    go = clients["asha"].get(first["url"])
    assert go.status_code == 302 and go.headers["Location"].endswith("/notices/1")
    assert notification_service.unread_count(me.id) == 1


def test_nothing_is_pushed_for_work_that_was_rolled_back(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    me = user_of("asha")
    notification_service.notify([me.id], "system", "Ghost", None, None)
    db.session.rollback()
    notification_service.notify([me.id], "system", "Real", None, None)
    db.session.commit()
    push_service.dispatch_pending()
    assert Notification.query.filter_by(title="Ghost").count() == 0
    assert [p["title"] for _, p in pushes] == ["Real"]                      # the Ghost never reaches the phone


def test_dead_and_failing_devices_are_cleaned_up(client, monkeypatch):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    me = user_of("asha")
    gone_ep, bad_ep = eps["asha"], add_device(me, 77)

    def fake(info, payload, priv, subject):
        if info["endpoint"] == gone_ep:
            raise push_service.PushGone("410")
        raise push_service.PushError("server busy")
    monkeypatch.setattr(push_service, "_deliver", fake)
    notification_service.safely(notification_service.notify, [me.id], "system", "One", None, None)
    assert PushSubscription.query.filter_by(endpoint=gone_ep).count() == 0                 # 410: forgotten at once
    bad = PushSubscription.query.filter_by(endpoint=bad_ep).one()
    assert bad.failures == 1 and bad.last_error == "server busy"
    for i in range(push_service.MAX_FAILURES - 1):
        notification_service.safely(notification_service.notify, [me.id], "system", f"Again {i}", None, None)
    assert PushSubscription.query.filter_by(endpoint=bad_ep).count() == 0                   # too many failures: dropped
    # the notifications themselves are never lost
    assert Notification.query.filter_by(user_id=me.id).count() == push_service.MAX_FAILURES


def test_successful_delivery_resets_failures(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    sub = PushSubscription.query.filter_by(user_id=user_of("asha").id).one()
    sub.failures, sub.last_error = 3, "old"
    db.session.commit()
    notification_service.safely(notification_service.notify, [user_of("asha").id], "system", "Hi", None, None)
    db.session.refresh(sub)
    assert sub.failures == 0 and sub.last_error is None and sub.last_used_at is not None


def test_a_broken_push_service_never_breaks_the_action(client, monkeypatch):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    monkeypatch.setattr(push_service, "_prepare", lambda items: (_ for _ in ()).throw(RuntimeError("boom")))
    notification_service.safely(notification_service.notify, [user_of("asha").id], "system", "Still saved", None, None)
    assert Notification.query.filter_by(title="Still saved").count() == 1


def test_push_is_switched_off_cleanly_without_keys_or_library(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    client.application.config["PUSH_DISABLED"] = True
    try:
        notification_service.safely(notification_service.notify, [user_of("asha").id], "system", "Quiet", None, None)
        assert pushes == [] and Notification.query.filter_by(title="Quiet").count() == 1
        assert clients["asha"].get("/push/key").get_json()["enabled"] is False
        assert b"not switched on" in clients["asha"].get("/notifications/settings").data
    finally:
        client.application.config["PUSH_DISABLED"] = False


def test_bell_count_endpoint_and_test_push(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    c = clients["asha"]
    assert c.get("/notifications/count").get_json() == {"unread": 0, "latest": None}
    c.post("/push/test")
    data = c.get("/notifications/count").get_json()
    assert data["unread"] == 1 and data["latest"]["title"] == "Notifications are working"
    assert data["latest"]["url"] == f"/notifications/{data['latest']['id']}/go"
    assert who(pushes, eps) == ["asha"]
    assert anon(client).get("/notifications/count").status_code in (302, 401)


# ------------------------------------------------------------------ targeted events: fees
def test_fee_events_reach_only_that_student_and_their_parents(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    batch = three_month_batch(main, teacher=teacher)
    boss = admin(client)
    enroll_fee(boss, batch, s1)
    assert who(pushes, eps, "You joined") == ["asha", "pat"] and who(pushes, eps, "New student") == ["tina"]
    pushes.clear()
    pay(boss, s1, 500)
    assert who(pushes, eps) == ["asha", "pat"]                                               # Bilal's family hears nothing
    assert notes("asha", "fee")[0].title == "Payment received: ₹500" and notes("asha", "fee")[0].link == "/student/fees"
    assert notes("pat", "fee")[0].link == f"/parent/child/{s1.id}/fees"
    assert notes("bilal", "fee") == [] and notes("pam", "fee") == []
    pushes.clear()
    pay(boss, s1, 300)
    first, second = Payment.query.order_by(Payment.id).all()
    pushes.clear()
    boss.post(f"/fees/payment/{second.id}/cancel", data={"reason": "wrong student"})
    assert who(pushes, eps, "Payment cancelled") == ["asha", "pat"]
    pushes.clear()
    boss.post(f"/fees/payment/{first.id}/refund", data={"amount": "100", "mode": "cash", "reason": "extra"})
    assert who(pushes, eps, "Refund") == ["asha", "pat"] and notes("asha", "fee")[-1].title == "Refund processed: ₹100"
    d = dues_of(s1)[1]
    boss.post(f"/fees/due/{d.id}/discount", data={"discount": "300", "reason": "sibling"})
    assert any("Discount of ₹300" in n.title for n in notes("pat", "fee"))
    assert notes("pam", "fee") == [] and notes("tina", "fee") == []


def test_leaving_a_batch_and_changing_teacher_and_timetable(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    other = mk_teacher(main, "Other Teacher")
    other_user = make_user("teacher", "oscar")
    other.user_id = other_user.id
    db.session.commit()
    other_ep = add_device(other_user, 90)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_direct(batch, s1)
    boss = admin(client)
    bob = user_of("bob")
    academic_service.update_batch(batch, {"teacher_id": other.id}, bob)
    assert who(pushes, eps, "New teacher") == ["asha", "pat"]
    assert [n.title for n in notes("tina", "batch")] == [f"You no longer teach {batch.name}"]
    assert [n.title for n in Notification.query.filter_by(user_id=other_user.id)] == [f"You now teach {batch.name}"]
    assert any(ep == other_ep for ep, _ in pushes)
    pushes.clear()
    slot(boss, batch, day=2, start="09:00", end="10:00")
    assert who(pushes, eps, "Timetable changed") == ["asha", "pat"] and notes("bilal", "timetable") == []
    assert any(ep == other_ep for ep, _ in pushes)
    s = batch.slots[0]
    boss.post(f"/batches/{batch.id}/slots/{s.id}/delete")
    assert any("Lecture removed" in n.body for n in notes("asha", "timetable"))


# ------------------------------------------------------------------ targeted events: attendance and classes
def test_absent_and_late_marks_tell_only_that_students_family(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    set_geo(main)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_yesterday(batch, s1)
    enroll_yesterday(batch, s2)
    third = mk_student(main, "Chetan")
    enroll_yesterday(batch, third)
    session = mk_session(batch, teacher, 5)
    me = clients["tina"]
    me.post(f"/attendance/session/{session.id}/checkin", data=NEAR)
    pushes.clear()
    me.post(f"/attendance/session/{session.id}/mark", data={f"status_{s1.id}": "absent", f"status_{s2.id}": "present",
                                                           f"status_{third.id}": "late", **NEAR})
    assert who(pushes, eps) == ["asha", "pat"]                                               # Bilal was present, Chetan has no login
    assert notes("asha", "attendance")[0].title == "You were marked absent"
    assert notes("pat", "attendance")[0].title == "Asha was marked absent"
    assert notes("pat", "attendance")[0].link == f"/parent/child/{s1.id}/attendance"
    assert notes("bilal", "attendance") == [] and notes("pam", "attendance") == []
    pushes.clear()
    me.post(f"/attendance/session/{session.id}/mark", data={f"status_{s1.id}": "absent", f"status_{s2.id}": "present",
                                                           f"status_{third.id}": "late", **NEAR})
    assert pushes == []                                                                      # same marks again: no repeat
    me.post(f"/attendance/session/{session.id}/mark", data={f"status_{s1.id}": "late", f"status_{s2.id}": "absent",
                                                           f"status_{third.id}": "late", **NEAR})
    assert who(pushes, eps) == ["asha", "bilal", "pam", "pat"] and notes("asha", "attendance")[-1].title == "You were marked late"


def test_self_checkin_tells_only_the_parents_and_cancelling_a_class_tells_the_batch(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    set_geo(main)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_yesterday(batch, s1)
    enroll_yesterday(batch, s2)
    other_batch = mk_batch(main, mk_teacher(main, "Second"), subject="Chemistry")
    session = mk_session(batch, teacher, 5)
    clients["asha"].post(f"/attendance/session/{session.id}/self-checkin", data=NEAR)
    assert who(pushes, eps, "reached class") == ["pat"]
    pushes.clear()
    clients["asha"].post(f"/attendance/session/{session.id}/self-checkin", data=NEAR)         # again: not announced twice
    assert pushes == []
    boss = admin(client)
    boss.post(f"/attendance/session/{session.id}/cancel", data={"note": "Teacher unwell"})
    assert who(pushes, eps, "Class cancelled") == ["asha", "bilal", "pam", "pat", "tina"]
    assert "Teacher unwell" in notes("asha", "timetable")[-1].body
    pushes.clear()
    boss.post(f"/attendance/session/{session.id}/cancel", data={})
    assert who(pushes, eps, "Class is on again") == ["asha", "bilal", "pam", "pat", "tina"]


# ------------------------------------------------------------------ targeted events: leave and salary
def test_leave_request_goes_to_admins_and_the_decision_only_to_the_person(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss = admin(client)
    bob = user_of("bob")
    eps["bob"] = add_device(bob, 80)
    soon = (TODAY + timedelta(days=1)).isoformat()
    clients["tina"].post("/leave/new", data={"from_date": soon, "to_date": soon, "reason": "wedding"})
    assert who(pushes, eps, "Leave request") == ["bob"]
    req = LeaveRequest.query.one()
    pushes.clear()
    boss.post(f"/leave/{req.id}/decide", data={"action": "approve", "note": "enjoy"})
    assert who(pushes, eps) == ["tina"] and notes("tina", "leave")[0].title == "Leave approved"
    assert "enjoy" in notes("tina", "leave")[0].body


def test_salary_slip_and_payment_reach_only_that_teacher(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss, acc = admin(client), accountant(client)
    set_salary(boss, "teacher", teacher, "fixed", base="20000")
    acc.post("/payroll/generate", data={"m": PREV_ARG})
    p = Payroll.query.one()
    assert pushes == []                                                                      # a draft is nobody's business yet
    boss.post(f"/payroll/{p.id}/finalize")
    assert who(pushes, eps) == ["tina"] and notes("tina", "salary")[0].title.startswith("Salary slip ready")
    assert notes("tina", "salary")[0].link == "/payroll/my"
    pushes.clear()
    acc.post(f"/payroll/{p.id}/pay", data={"amount": "10000", "mode": "cash", "paid_on": TODAY.isoformat()})
    assert who(pushes, eps) == ["tina"] and notes("tina", "salary")[-1].title == "Salary paid: ₹10,000"
    sp = SalaryPayment.query.one()
    pushes.clear()
    boss.post(f"/payroll/payment/{sp.id}/cancel", data={"reason": "wrong amount"})
    assert who(pushes, eps) == ["tina"] and "cancelled" in notes("tina", "salary")[-1].title


# ------------------------------------------------------------------ targeted events: exams, homework, materials, documents
def test_exam_schedule_homework_follow_up_and_materials_reach_the_right_people(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_direct(batch, s1)                                                                 # Bilal is NOT in this batch
    boss = admin(client)
    boss.post("/exams/new", data={"name": "Unit Test 1", "exam_type": "unit_test", "start_date": TODAY.isoformat(),
                                  "end_date": (TODAY + timedelta(days=5)).isoformat(), "note": ""})
    exam = Exam.query.one()
    boss.post(f"/exams/{exam.id}/papers", data={"batch_id": [batch.id], "exam_date": (TODAY + timedelta(days=3)).isoformat(),
                                               "max_marks": "100", "pass_marks": "35"})
    assert who(pushes, eps, "Exam scheduled") == ["asha", "pat"] and who(pushes, eps, "Exam paper") == ["tina"]
    assert notes("asha", "exam")[0].link == "/student/exams" and notes("pat", "exam")[0].link == f"/parent/child/{s1.id}/exams"
    assert clients["asha"].get("/student/exams").status_code == 200 and b"Unit Test 1" in clients["asha"].get("/student/exams").data
    assert b"Unit Test 1" in clients["pat"].get(f"/parent/child/{s1.id}/exams").data
    assert clients["pam"].get(f"/parent/child/{s1.id}/exams").status_code == 404
    pushes.clear()
    # homework check: only "not done" / "partly done" are worth a message
    boss.post("/homework/new", data={"batch_id": batch.id, "title": "Chapter 2", "description": "", "due_date":
                                     (TODAY + timedelta(days=2)).isoformat()}, content_type="multipart/form-data")
    hw = Homework.query.one()
    pushes.clear()
    boss.post(f"/homework/{hw.id}/check", data={f"s_{s1.id}": "not_done"})
    assert who(pushes, eps) == ["asha", "pat"] and notes("pat", "homework")[-1].title == "Asha: homework not done"
    assert notes("pat", "homework")[-1].link == f"/parent/child/{s1.id}/homework/{hw.id}"
    pushes.clear()
    boss.post(f"/homework/{hw.id}/check", data={f"s_{s1.id}": "not_done"})                   # unchanged: nothing
    boss.post(f"/homework/{hw.id}/check", data={f"s_{s1.id}": "done"})                       # good news: no alarm
    assert pushes == []
    # study material: students only, not parents
    boss.post("/materials/new", data={"batch_id": batch.id, "kind": "link", "title": "Video", "url": "https://example.com/v"})
    assert who(pushes, eps, "study material") == ["asha"] and notes("pat", "material") == []


def test_library_documents_follow_their_audience(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss = admin(client)

    def add(title, audience):
        boss.post("/documents/new", data={"title": title, "category": "circular", "audience": audience, "description": "",
                                          "file": (io.BytesIO(b"%PDF-1.4 x"), "a.pdf")}, content_type="multipart/form-data")
    add("Rota", "teachers")
    assert who(pushes, eps) == ["tina"]
    pushes.clear()
    add("Syllabus", "students")
    assert who(pushes, eps) == ["asha", "bilal", "pam", "pat"] and notes("pam", "document")[-1].link == f"/parent/child/{s2.id}/documents"
    pushes.clear()
    add("For all", "all")
    assert who(pushes, eps) == ["asha", "bilal", "pam", "pat", "tina"]


def test_id_card_and_password_reset_tell_only_that_person(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss = admin(client)
    boss.post(f"/id-cards/issue/student/{s1.id}")
    assert who(pushes, eps, "ID card") == ["asha", "pat"] and notes("bilal", "idcard") == []
    boss.post(f"/id-cards/issue/teacher/{teacher.id}")
    assert who(pushes, eps, "ID card") == ["asha", "pat", "tina"]
    pushes.clear()
    from app.services import branch_service
    branch_service.reset_user_password(user_of("bilal"))
    assert who(pushes, eps) == ["bilal"] and notes("bilal", "security")[0].title == "Your password was reset"


# ------------------------------------------------------------------ automatic reminders
def test_fee_reminders_follow_the_due_date_and_never_repeat(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)

    def due(student, key, delta, amount="1500"):
        db.session.add(FeeDue(branch_id=main.id, student_id=student.id, session_id=student.session_id, kind="custom",
                              period_key=key, label=f"Fee {key}", due_date=TODAY + timedelta(days=delta), amount=Decimal(amount),
                              discount=Decimal("0"), paid=Decimal("0"), status="pending"))
    due(s1, "a", 1)                    # due tomorrow
    due(s1, "b", 1, "500")             # also tomorrow: one combined reminder
    due(s2, "c", -3)                   # 3 days late
    due(s2, "d", 9)                    # nothing to say yet
    db.session.commit()
    out = reminder_service.run_daily()
    assert out["fees"] == 2
    assert who(pushes, eps) == ["asha", "bilal", "pam", "pat"]
    assert notes("asha", "fee")[0].title == "Fee due tomorrow: ₹2,000" and notes("pam", "fee")[0].title == "Fee overdue by 3 days: ₹1,500"
    pushes.clear()
    assert reminder_service.run_daily()["fees"] == 0 and pushes == []                         # a second run repeats nothing
    # paid dues are left alone
    due(s1, "e", 0)
    db.session.commit()
    d = FeeDue.query.filter_by(period_key="e").one()
    d.status, d.paid = "paid", d.amount
    db.session.commit()
    assert reminder_service.run_daily()["fees"] == 0


def test_homework_exam_enquiry_and_birthday_reminders(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_direct(batch, s1)
    enroll_direct(batch, s2)
    boss = admin(client)
    bob = user_of("bob")
    eps["bob"] = add_device(bob, 81)
    tomorrow = TODAY + timedelta(days=1)
    boss.post("/homework/new", data={"batch_id": batch.id, "title": "Due soon", "description": "", "due_date": tomorrow.isoformat()},
              content_type="multipart/form-data")
    hw = Homework.query.one()
    boss.post(f"/homework/{hw.id}/check", data={f"s_{s2.id}": "done"})                        # Bilal already did it
    boss.post("/exams/new", data={"name": "Quiz", "exam_type": "unit_test", "start_date": tomorrow.isoformat(),
                                  "end_date": tomorrow.isoformat(), "note": ""})
    exam = Exam.query.one()
    boss.post(f"/exams/{exam.id}/papers", data={"batch_id": [batch.id], "exam_date": tomorrow.isoformat(), "max_marks": "50",
                                               "pass_marks": "20"})
    boss.post("/enquiries/new", data={"student_name": "Lead", "phone": "9811111111", "source": "walk_in",
                                      "next_follow_up": TODAY.isoformat()})
    s1.dob = date(2010, TODAY.month, TODAY.day)
    db.session.commit()
    pushes.clear()
    out = reminder_service.run_daily()
    assert out["homework"] == 1 and out["exams"] == 1 and out["enquiries"] == 1 and out["birthdays"] == 1
    assert who(pushes, eps, "Homework due tomorrow") == ["asha", "pat"]                         # Bilal is done: left out
    assert who(pushes, eps, "Exam tomorrow") == ["asha", "bilal", "pam", "pat", "tina"]
    assert who(pushes, eps, "enquiry follow-up") == ["bob"]
    assert notes("asha", "birthday")[0].title == "Happy birthday, Asha! 🎂"
    assert notes("pat", "birthday")[0].title == "Today is Asha's birthday 🎂" and notes("bilal", "birthday") == []
    pushes.clear()
    assert sum(reminder_service.run_daily().values()) == 0 and pushes == []
    assert ReminderSent.query.count() == 4


def test_class_reminders_only_for_classes_about_to_start(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_yesterday(batch, s1)
    soon = mk_session(batch, teacher, 20, day=TODAY)
    later = mk_session(batch, teacher, 120, day=TODAY)
    cancelled = mk_session(batch, teacher, 10, day=TODAY)
    cancelled.cancelled = True
    db.session.commit()
    assert reminder_service.run_class_reminders() == 1
    assert who(pushes, eps) == ["asha", "pat", "tina"] and notes("tina", "timetable")[0].link == f"/attendance/session/{soon.id}"
    pushes.clear()
    assert reminder_service.run_class_reminders() == 0 and pushes == []
    assert ReminderSent.query.filter_by(key=f"lec:{later.id}").count() == 0


def test_send_reminders_button_is_for_admins_of_the_branch(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss = admin(client)
    db.session.add(FeeDue(branch_id=main.id, student_id=s1.id, session_id=s1.session_id, kind="custom", period_key="z",
                          label="Fee z", due_date=TODAY, amount=Decimal("700"), discount=Decimal("0"), paid=Decimal("0"),
                          status="pending"))
    db.session.commit()
    r = boss.post("/communication/reminders")
    assert r.status_code == 302 and any("fees 1" in m for m in flashes(boss))
    assert who(pushes, eps) == ["asha", "pat"]
    assert clients["asha"].post("/communication/reminders").status_code == 403
    assert b"Send reminders now" in boss.get("/communication/").data


# ------------------------------------------------------------------ the earlier hooks still push
def test_notices_homework_results_and_certificates_push_to_phones(client, pushes):
    main, teacher, s1, s2, clients, eps = mk_world(client)
    batch = mk_batch(main, teacher, subject="Physics")
    enroll_direct(batch, s1)
    boss = admin(client)
    boss.post("/notices/new", data={"title": "Holiday", "body": "Closed", "audience": "students_parents", "branch_id": "",
                                    "batch_id": "", "expires_on": ""}, content_type="multipart/form-data")
    assert who(pushes, eps, "Holiday") == ["asha", "bilal", "pam", "pat"]
    pushes.clear()
    boss.post("/homework/new", data={"batch_id": batch.id, "title": "Ch 1", "description": "", "due_date":
                                     (TODAY + timedelta(days=2)).isoformat()}, content_type="multipart/form-data")
    assert who(pushes, eps, "New homework") == ["asha", "pat"]
    pushes.clear()
    boss.post(f"/certificates/issue/{s1.id}", data={"cert_type": "bonafide", "issue_date": TODAY.isoformat()})
    assert who(pushes, eps, "New certificate") == ["asha", "pat"]          # only the student it was issued to
    pushes.clear()
    boss.post("/communication/new", data={"kind": "batch", "batch_id": batch.id, "subject": "Hi", "body": "Hello {student}"})
    assert who(pushes, eps, "Hi") == ["asha", "pat"]
    assert pushes[0][1]["body"] == "Hello Asha"


def test_immediate_parallel_push_when_sync_flag_false(client, app, pushes):
    """When PUSH_SYNC=False (production mode), bursts <= 30 deliver immediately in parallel to all subscribed phones."""
    main, teacher, s1, s2, clients, eps = mk_world(client)
    boss = admin(client)
    app.config["PUSH_SYNC"] = False
    try:
        boss.post(
            "/notices/new",
            data={"title": "Urgent Update", "body": "All classes at 8 AM", "audience": "all",
                  "branch_id": "", "batch_id": "", "expires_on": ""},
            content_type="multipart/form-data",
        )
        # All 5 subscribed recipients (asha, pat, bilal, pam, tina) receive push immediately without waiting on async queue
        assert who(pushes, eps, "Urgent Update") == ["asha", "bilal", "pam", "pat", "tina"]
    finally:
        app.config["PUSH_SYNC"] = True
