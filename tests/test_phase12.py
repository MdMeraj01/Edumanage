import io
import os
from datetime import timedelta
from decimal import Decimal
from extensions import db, mail
from app.models import (Enquiry, EnquiryNote, Notice, Notification, Message, MessageRecipient, FeeDue, Admission,
                        StudyMaterial)
from app.services import enquiry_service, notification_service, communication_service, notice_service
from conftest import make_user, login, add_branch, flashes
from test_batches import mk_teacher, mk_student, mk_batch, main_branch, admin
from test_homework import user_client, parent_client, enroll_direct
from test_admissions import admission_data
from test_exams import world as exam_world, exam_with_papers, enter

from datetime import datetime as _dt, timedelta as _td
from config import BaseConfig as _Cfg

# "today" in the institute's own time zone (same rule the services use), computed without needing an app context
TODAY = (_dt.utcnow() + _td(minutes=_Cfg.DISPLAY_UTC_OFFSET_MINUTES)).date()


# ------------------------------------------------------------------ helpers
def enq_data(**over):
    d = {"student_name": "Rohan Patil", "guardian_name": "Suresh Patil", "phone": "9876543210", "email": "",
         "class_interest": "Class 8", "source": "walk_in", "next_follow_up": "", "notes": "", "branch_id": ""}
    d.update(over)
    return d


def new_enq(client, **over):
    return client.post("/enquiries/new", data=enq_data(**over))


def last_enq():
    return Enquiry.query.order_by(Enquiry.id.desc()).first()


def anon(client):
    return client.application.test_client()


def notes_for(user):
    return Notification.query.filter_by(user_id=user.id).order_by(Notification.id).all()


def pdf(name="notice.pdf", body=b"%PDF-1.4 test"):
    return (io.BytesIO(body), name)


# ------------------------------------------------------------------ enquiries: create and rules
def test_create_enquiry_defaults_and_validation(client):
    main_branch()
    admin(client)
    new_enq(client)
    e = last_enq()
    assert e.reference == f"ENQ-{e.id:05d}" and e.status == "new" and e.branch.code == "MAIN"
    assert e.next_follow_up == TODAY + timedelta(days=1)                    # blank follow-up = tomorrow
    count = Enquiry.query.count()
    new_enq(client, student_name="   ", phone="9000000001")                  # no name
    new_enq(client, phone="12345")                                           # too few digits
    new_enq(client, phone="9000000002", email="not-an-email")
    new_enq(client, phone="9000000003", source="carrier_pigeon")
    new_enq(client, phone="9000000004", next_follow_up=(TODAY - timedelta(days=1)).isoformat())
    assert Enquiry.query.count() == count


def test_duplicate_phone_is_caught_even_when_written_differently(client):
    main_branch()
    admin(client)
    new_enq(client, phone="9876543210")
    new_enq(client, student_name="Sister", phone="+91 98765-43210")           # same number
    assert Enquiry.query.count() == 1 and any("already has an open enquiry" in m for m in flashes(client))
    new_enq(client, student_name="Sister", phone="+91 98765-43210", allow_duplicate="1")
    assert Enquiry.query.count() == 2


def test_new_enquiry_notifies_other_branch_admins_not_the_creator(client):
    main_branch()
    admin(client)
    me = user_of("bob")
    other = make_user("branch_admin", "bob2")
    new_enq(client)
    assert len(notes_for(other)) == 1 and notes_for(other)[0].link == f"/enquiries/{last_enq().id}"
    assert notes_for(me) == []


# ------------------------------------------------------------------ enquiries: follow-up flow
def test_notes_move_the_lead_forward_and_lost_and_reopen(client):
    main_branch()
    admin(client)
    new_enq(client)
    e = last_enq()
    later = (TODAY + timedelta(days=3)).isoformat()
    client.post(f"/enquiries/{e.id}/note", data={"mode": "call", "note": "Spoke to father", "next_follow_up": later})
    db.session.refresh(e)
    assert e.status == "contacted" and e.next_follow_up == TODAY + timedelta(days=3) and len(e.followups) == 1
    client.post(f"/enquiries/{e.id}/note", data={"mode": "visit", "note": "Coming Saturday", "status_after": "visit",
                                                  "next_follow_up": later})
    db.session.refresh(e)
    assert e.status == "visit"
    client.post(f"/enquiries/{e.id}/note", data={"mode": "call", "note": "x" * 3, "next_follow_up":
                                                  (TODAY - timedelta(days=1)).isoformat()})      # past date refused
    client.post(f"/enquiries/{e.id}/note", data={"mode": "pigeon", "note": "hello", "next_follow_up": later})
    assert len(e.followups) == 2

    client.post(f"/enquiries/{e.id}/lost", data={"reason": ""})                                  # reason required
    db.session.refresh(e)
    assert e.status == "visit"
    client.post(f"/enquiries/{e.id}/lost", data={"reason": "Joined another institute"})
    db.session.refresh(e)
    assert e.status == "lost" and e.next_follow_up is None and e.lost_reason == "Joined another institute"
    client.post(f"/enquiries/{e.id}/note", data={"mode": "call", "note": "again", "next_follow_up": later})
    assert len(e.followups) == 2                                                                # lost: reopen first
    client.post(f"/enquiries/{e.id}/reopen")
    db.session.refresh(e)
    assert e.status == "contacted" and e.next_follow_up == TODAY + timedelta(days=1) and e.lost_reason is None


def test_cannot_reopen_when_another_open_enquiry_has_the_number(client):
    main_branch()
    admin(client)
    new_enq(client)
    first = last_enq()
    client.post(f"/enquiries/{first.id}/lost", data={"reason": "Not interested"})
    new_enq(client, student_name="Again")                                                        # same phone, now allowed
    client.post(f"/enquiries/{first.id}/reopen")
    db.session.refresh(first)
    assert first.status == "lost"


def test_list_filters_and_stats(client):
    main_branch()
    admin(client)
    for i, name in enumerate(["Due Today", "Overdue One", "Later One", "No Date"]):
        new_enq(client, student_name=name, phone=f"90000000{i:02d}")
    by = {e.student_name: e for e in Enquiry.query.all()}
    by["Due Today"].next_follow_up = TODAY
    by["Overdue One"].next_follow_up = TODAY - timedelta(days=2)
    by["Later One"].next_follow_up = TODAY + timedelta(days=5)
    by["No Date"].next_follow_up = None
    db.session.commit()
    today_page = client.get("/enquiries/?due=today").data
    assert b"Due Today" in today_page and b"Overdue One" not in today_page and b"Later One" not in today_page
    assert b"Overdue One" in client.get("/enquiries/?due=overdue").data
    assert b"No Date" in client.get("/enquiries/?due=none").data
    assert b"Later One" in client.get("/enquiries/?q=later").data
    assert b"Due Today" not in client.get("/enquiries/?q=later").data
    counts = enquiry_service.due_counts_for_branch(by["Due Today"].branch_id)
    assert counts == {"due_today": 1, "overdue": 1, "open": 4}
    assert client.get("/enquiries/").status_code == 200                                         # stat cards render
    xl = client.get("/enquiries/export.xlsx")
    assert xl.status_code == 200 and xl.data[:2] == b"PK"


# ------------------------------------------------------------------ enquiry -> admission
def test_create_admission_from_enquiry_prefills_and_links(client):
    main_branch()
    admin(client)
    new_enq(client, student_name="Rohan Patil", phone="9811111111", class_interest="Class 8", email="dad@example.com")
    e = last_enq()
    page = client.get(f"/admissions/new?enquiry={e.id}").data
    assert b"Rohan Patil" in page and b"9811111111" in page and b"dad@example.com" in page and b'name="enquiry_id"' in page
    data = admission_data(full_name="Rohan Patil", guardian_phone="9811111111")
    data["enquiry_id"] = e.id
    assert client.post("/admissions/new", data=data).status_code == 302
    db.session.refresh(e)
    adm = Admission.query.one()
    assert e.status == "converted" and e.admission_id == adm.id and e.next_follow_up is None
    assert any("Admission application" in f.note for f in e.followups)
    assert b"Admitted" in client.get(f"/enquiries/{e.id}").data
    client.post(f"/enquiries/{e.id}/delete")                                                    # admitted: cannot delete
    assert Enquiry.query.count() == 1
    client.post(f"/enquiries/{e.id}/note", data={"mode": "call", "note": "hello", "next_follow_up": ""})
    assert len(e.followups) == 1


def test_admission_ignores_a_foreign_or_unknown_enquiry_id(client):
    main = main_branch()
    city = add_branch("CITY1", "City Branch")
    admin(client)
    owner = make_user("owner", "boss")
    foreign = enquiry_service.create_enquiry(owner, city.id, {"student_name": "Far Away", "phone": "9822222222"})
    data = admission_data()
    data["enquiry_id"] = foreign.id
    assert client.post("/admissions/new", data=data).status_code == 403                        # another branch's lead
    assert client.get(f"/admissions/new?enquiry={foreign.id}").status_code == 403
    db.session.refresh(foreign)
    assert foreign.status == "new" and Admission.query.count() == 0
    data2 = admission_data(full_name="Other Child")
    data2["enquiry_id"] = 99999                                                                 # unknown id is just ignored
    assert client.post("/admissions/new", data=data2).status_code == 302
    assert Admission.query.count() == 1


# ------------------------------------------------------------------ enquiries: access and public form
def test_enquiry_branch_isolation_and_roles(client):
    main = main_branch()
    city = add_branch("CITY1", "City Branch")
    owner = make_user("owner", "boss")
    far = enquiry_service.create_enquiry(owner, city.id, {"student_name": "Far Away", "phone": "9822222222"})
    admin(client)
    assert client.get(f"/enquiries/{far.id}").status_code == 403
    assert client.post(f"/enquiries/{far.id}/lost", data={"reason": "test"}).status_code == 403
    assert client.post(f"/enquiries/{far.id}/delete").status_code == 403
    assert b"Far Away" not in client.get("/enquiries/").data
    for role in ("accountant", "teacher"):
        c = anon(client)
        make_user(role, f"{role}1")
        login(c, f"{role}1")
        assert c.get("/enquiries/").status_code == 403
        assert c.get("/communication/").status_code == 403


def test_public_enquiry_form(client):
    main = main_branch()
    pub = anon(client)
    assert pub.get("/enquire/").status_code == 200
    post = lambda **o: pub.post("/enquire/", data={**enq_data(branch_id=str(main.id)), **o})
    assert b"Thank you" in post(student_name="Web Kid", phone="9833333333").data
    e = Enquiry.query.one()
    assert e.source == "website" and e.created_by is None and e.next_follow_up == TODAY + timedelta(days=1)
    post(student_name="Web Kid Again", phone="+91 98333 33333", notes="Please call after 5")     # same number
    assert Enquiry.query.count() == 1
    db.session.refresh(e)
    assert len(e.followups) == 1 and e.next_follow_up == TODAY
    assert b"Thank you" in post(student_name="Bot", phone="9844444444", website="http://spam").data
    assert Enquiry.query.count() == 1                                                           # honeypot: silently dropped
    assert b"Thank you" not in post(student_name="Short", phone="123").data
    assert b"Thank you" not in post(student_name="No Branch", phone="9855555555", branch_id="").data
    assert Enquiry.query.count() == 1


# ------------------------------------------------------------------ notices
def mk_world_users(client):
    """Main branch: teacher + batch + two students (one enrolled), each with a login, plus a parent for s1."""
    main = main_branch()
    teacher = mk_teacher(main)
    batch = mk_batch(main, teacher, subject="Physics")
    s1, s2 = mk_student(main, "Asha"), mk_student(main, "Bilal")
    enroll_direct(batch, s1)
    sc1 = user_client(client, "student", "asha", student=s1)
    sc2 = user_client(client, "student", "bilal", student=s2)
    pc = parent_client(client, "pat", s1)
    tc = user_client(client, "teacher", "tina", teacher=teacher)
    return main, batch, s1, s2, sc1, sc2, pc, tc


def post_notice(c, title="Holiday", audience="all", **extra):
    data = {"title": title, "body": "School is closed on Monday.", "audience": audience, "branch_id": "", "batch_id": "",
            "expires_on": ""}
    data.update(extra)
    return c.post("/notices/new", data=data, content_type="multipart/form-data")


def user_of(c_user_name):
    from app.models import User
    return User.query.filter_by(username=c_user_name).one()


def test_notice_audiences_visibility_and_bell(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    admin(client)
    post_notice(client, "For everyone", "all")
    post_notice(client, "Teachers only", "teachers")
    post_notice(client, "Families", "students_parents")
    post_notice(client, "Physics batch", "students_parents", batch_id=str(batch.id))
    assert Notice.query.count() == 4
    page = lambda c: c.get("/notices/").data
    s1_page, s2_page, p_page, t_page = page(sc1), page(sc2), page(pc), page(tc)
    assert b"For everyone" in s1_page and b"Families" in s1_page and b"Physics batch" in s1_page and b"Teachers only" not in s1_page
    assert b"Physics batch" not in s2_page and b"Families" in s2_page                           # s2 is not in the batch
    assert b"Physics batch" in p_page and b"Teachers only" not in p_page                         # parent of s1
    assert b"Teachers only" in t_page and b"For everyone" in t_page and b"Families" not in t_page
    assert b"Teachers only" in client.get("/notices/").data and b"Families" in client.get("/notices/").data
    # bell: who got what
    assert sorted(n.title for n in notes_for(user_of("asha"))) == ["Families", "For everyone", "Physics batch"]
    assert sorted(n.title for n in notes_for(user_of("bilal"))) == ["Families", "For everyone"]
    assert sorted(n.title for n in notes_for(user_of("pat"))) == ["Families", "For everyone", "Physics batch"]
    assert sorted(n.title for n in notes_for(user_of("tina"))) == ["For everyone", "Teachers only"]
    nid = Notice.query.filter_by(title="Families").one().id
    assert Notification.query.filter_by(user_id=user_of("asha").id, link=f"/notices/{nid}").count() == 1
    assert sc1.get(f"/notices/{nid}").status_code == 200
    teachers_notice = Notice.query.filter_by(title="Teachers only").one()
    assert sc1.get(f"/notices/{teachers_notice.id}").status_code == 404
    assert sc1.get("/notices/new").status_code == 403 and tc.get("/notices/new").status_code == 403


def test_notice_expiry_pin_and_validation(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    admin(client)
    post_notice(client, "Old news", "all")
    post_notice(client, "Pinned one", "all", pinned="1")
    post_notice(client, "Newest", "all")
    old = Notice.query.filter_by(title="Old news").one()
    old.expires_on = TODAY - timedelta(days=1)
    db.session.commit()
    page = sc1.get("/notices/").data
    assert b"Old news" not in page
    assert page.index(b"Pinned one") < page.index(b"Newest")                                      # pinned first
    assert b"Old news" in client.get("/notices/").data                                           # managers still see it
    before = Notice.query.count()
    post_notice(client, "   ")
    post_notice(client, "No body", body="  ")
    post_notice(client, "Past", expires_on=(TODAY - timedelta(days=1)).isoformat())
    post_notice(client, "Bad audience", audience="martians")
    post_notice(client, "Batch with all", "all", batch_id=str(batch.id))
    post_notice(client, "Bad file", file=pdf("x.pdf", b"nope"))
    assert Notice.query.count() == before


def test_notice_branch_scope_owner_all_branches_and_manage_rights(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    city = add_branch("CITY1", "City Branch")
    city_student = mk_student(city, "City Kid")
    cc = user_client(client, "student", "citykid", student=city_student)
    oc = anon(client)
    make_user("owner", "boss")
    login(oc, "boss")
    post_notice(oc, "Everywhere", "all")
    post_notice(oc, "City only", "all", branch_id=str(city.id))
    everywhere, city_only = Notice.query.filter_by(title="Everywhere").one(), Notice.query.filter_by(title="City only").one()
    assert everywhere.branch_id is None and city_only.branch_id == city.id
    assert b"Everywhere" in sc1.get("/notices/").data and b"City only" not in sc1.get("/notices/").data
    assert b"Everywhere" in cc.get("/notices/").data and b"City only" in cc.get("/notices/").data
    admin(client)                                                                                # main branch admin
    assert b"Everywhere" in client.get("/notices/").data and b"City only" not in client.get("/notices/").data
    assert client.post(f"/notices/{everywhere.id}/delete").status_code == 403                    # owner's all-branch notice
    assert client.get(f"/notices/{city_only.id}/edit").status_code == 403
    assert client.get(f"/notices/{city_only.id}").status_code == 404
    admin_post = post_notice(client, "Mine", "all", branch_id=str(city.id))                       # forced to own branch
    assert Notice.query.filter_by(title="Mine").one().branch_id == main.id


def test_notice_attachment_download_edit_and_delete(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    admin(client)
    post_notice(client, "With file", "teachers", file=pdf("rota.pdf"))
    n = Notice.query.one()
    path = os.path.join(client.application.config["UPLOAD_FOLDER"], "notices", n.attachment)
    assert os.path.exists(path) and n.attachment_name == "rota.pdf"
    assert tc.get(f"/notices/{n.id}/file").status_code == 200
    assert sc1.get(f"/notices/{n.id}/file").status_code == 403                                   # not for students
    before = len(notes_for(user_of("tina")))
    client.post(f"/notices/{n.id}/edit", data={"title": "Renamed", "body": "New text", "audience": "teachers",
                                                "remove_file": "1"}, content_type="multipart/form-data")
    db.session.refresh(n)
    assert n.title == "Renamed" and n.attachment is None and not os.path.exists(path)
    assert len(notes_for(user_of("tina"))) == before                                             # edits do not notify again
    client.post(f"/notices/{n.id}/delete")
    assert Notice.query.count() == 0


# ------------------------------------------------------------------ notifications
def test_notification_inbox_read_state_and_safe_links(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    me, other = user_of("asha"), user_of("bilal")
    notification_service.notify([me.id], "system", "Hello", "Body", "/student/homework")
    notification_service.notify([me.id], "system", "Sneaky", None, "https://evil.example.com/phish")
    notification_service.notify([me.id], "system", "Protocol-relative", None, "//evil.example.com")
    notification_service.notify([other.id], "system", "Not yours")
    db.session.commit()
    assert notification_service.unread_count(me.id) == 3
    page = sc1.get("/notifications/").data
    assert b"Hello" in page and b"Not yours" not in page
    hello = Notification.query.filter_by(title="Hello").one()
    resp = sc1.get(f"/notifications/{hello.id}/go")
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/student/homework")
    db.session.refresh(hello)
    assert hello.is_read and hello.read_at is not None
    for title in ("Sneaky", "Protocol-relative"):
        n = Notification.query.filter_by(title=title).one()
        loc = sc1.get(f"/notifications/{n.id}/go").headers["Location"]
        assert "evil" not in loc and loc.endswith("/notifications/")                              # never leaves the site
    notyours = Notification.query.filter_by(title="Not yours").one()
    assert sc1.get(f"/notifications/{notyours.id}/go").status_code == 404
    db.session.add(Notification(user_id=me.id, kind="system", title="Unread again"))
    db.session.commit()
    assert b"Unread again" in sc1.get("/notifications/?show=unread").data
    assert b"Hello" not in sc1.get("/notifications/?show=unread").data
    sc1.post("/notifications/read-all")
    assert notification_service.unread_count(me.id) == 0
    assert notification_service.unread_count(other.id) == 1


def test_bell_badge_shows_unread_count(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    assert b"unread)" not in sc1.get("/student/dashboard").data
    notification_service.notify([user_of("asha").id], "system", "One", None, None)
    notification_service.notify([user_of("asha").id], "system", "Two", None, None)
    db.session.commit()
    assert b"(2 unread)" in sc1.get("/student/dashboard").data


# ------------------------------------------------------------------ notifications from other modules
def test_homework_exam_and_certificate_notify_students_and_parents(client):
    main, teacher, batches, s1, s2 = exam_world(("Physics",))
    sc, pc = user_client(client, "student", "asha", student=s1), parent_client(client, "pat", s1)
    bc = user_client(client, "student", "bilal", student=s2)
    exam = exam_with_papers(client, batches)                                                    # also signs the branch admin in
    # homework
    client.post("/homework/new", data={"batch_id": batches[0].id, "title": "Chapter 1", "description": "",
                                        "due_date": (TODAY + timedelta(days=2)).isoformat()}, content_type="multipart/form-data")
    from app.models import Homework
    hw = Homework.query.one()
    mine = [n for n in notes_for(user_of("asha")) if n.kind == "homework"]
    assert len(mine) == 1 and mine[0].link == f"/student/homework/{hw.id}" and "Chapter 1" in mine[0].title
    parents = [n for n in notes_for(user_of("pat")) if n.kind == "homework"]
    assert len(parents) == 1 and parents[0].link == f"/parent/child/{s1.id}/homework/{hw.id}"
    assert sc.get(mine[0].link).status_code == 200 and pc.get(parents[0].link).status_code == 200   # links really open
    # exam results
    enter(client, exam.papers[0], {s1: "88", s2: "60"}, action="submit")
    assert [n for n in notes_for(user_of("asha")) if n.kind == "result"] == []
    client.post(f"/exams/{exam.id}/publish")
    res = [n for n in notes_for(user_of("asha")) if n.kind == "result"]
    assert len(res) == 1 and res[0].link == f"/student/results/{exam.id}" and sc.get(res[0].link).status_code == 200
    pres = [n for n in notes_for(user_of("pat")) if n.kind == "result"]
    assert pres[0].link == f"/parent/child/{s1.id}/results/{exam.id}" and pc.get(pres[0].link).status_code == 200
    assert len([n for n in notes_for(user_of("bilal")) if n.kind == "result"]) == 1
    # certificate
    client.post(f"/certificates/issue/{s1.id}", data={"cert_type": "bonafide", "issue_date": TODAY.isoformat()})
    cert = [n for n in notes_for(user_of("asha")) if n.kind == "certificate"]
    assert len(cert) == 1 and cert[0].link == "/student/documents"
    assert [n.link for n in notes_for(user_of("pat")) if n.kind == "certificate"] == [f"/parent/child/{s1.id}/documents"]
    assert [n for n in notes_for(user_of("bilal")) if n.kind == "certificate"] == []


def test_a_failing_notification_never_breaks_the_real_action(client):
    main, teacher, batches, s1, s2 = exam_world(("Physics",))
    admin(client)
    orig = notification_service.notify_student_side
    notification_service.notify_student_side = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        client.post("/homework/new", data={"batch_id": batches[0].id, "title": "Still saved", "description": "",
                                            "due_date": (TODAY + timedelta(days=2)).isoformat()},
                    content_type="multipart/form-data")
    finally:
        notification_service.notify_student_side = orig
    from app.models import Homework
    assert Homework.query.filter_by(title="Still saved").count() == 1


# ------------------------------------------------------------------ communication
def test_personalise_and_whatsapp_link_helpers(client):
    assert communication_service.personalise("Hi {student}, {amount_due} due. {unknown} {", {"student": "Asha", "amount_due": "1,500"}) \
        == "Hi Asha, 1,500 due. {unknown} {"
    assert communication_service.wa_link("+91 98765-43210", "Hello there & more") == \
        "https://wa.me/919876543210?text=Hello%20there%20%26%20more"
    assert communication_service.wa_link("12345", "x") is None and communication_service.wa_link(None, "x") is None
    assert communication_service.money(Decimal("1500.00")) == "1,500" and communication_service.money(Decimal("99.5")) == "99.50"


def test_message_to_a_batch_reaches_only_its_students_and_parents(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    admin(client)
    client.post("/communication/new", data={"kind": "batch", "batch_id": batch.id, "subject": "Class moved",
                                             "body": "Hi {student} ({class}), Physics is at 5 pm at {institute}."})
    msg = Message.query.one()
    assert msg.recipient_count == 1 and msg.in_app_count == 1 and msg.audience_label.startswith("Batch ")
    rec = MessageRecipient.query.one()
    assert rec.name == "Asha" and rec.body.startswith("Hi Asha (Class 10), Physics is at 5 pm at ") and "{" not in rec.body
    asha = [n for n in notes_for(user_of("asha")) if n.kind == "message"]
    pat = [n for n in notes_for(user_of("pat")) if n.kind == "message"]
    assert len(asha) == 1 and len(pat) == 1 and asha[0].body == rec.body                       # parent gets the child's text
    assert [n for n in notes_for(user_of("bilal")) if n.kind == "message"] == []               # Bilal not in the batch
    assert [n for n in notes_for(user_of("tina")) if n.kind == "message"] == []
    detail = client.get(f"/communication/{msg.id}").data
    assert b"https://wa.me/919876543210?text=Hi%20Asha" in detail and b"Class moved" in detail
    assert b"Class moved" in client.get("/communication/").data


def test_message_to_all_students_class_and_teachers(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    s3 = mk_student(main, "Chetan")
    s3.class_name = "Class 12"
    db.session.commit()
    admin(client)
    client.post("/communication/new", data={"kind": "students", "subject": "All", "body": "Hello {student}"})
    assert Message.query.order_by(Message.id.desc()).first().recipient_count == 3
    client.post("/communication/new", data={"kind": "students", "class_name": "Class 12", "subject": "Twelve", "body": "Hi"})
    last = Message.query.order_by(Message.id.desc()).first()
    assert last.recipient_count == 1 and last.audience_label == "Class Class 12"
    client.post("/communication/new", data={"kind": "teachers", "subject": "Staff", "body": "Meeting at 4"})
    last = Message.query.order_by(Message.id.desc()).first()
    assert last.recipient_count == 1 and last.in_app_count == 1
    assert [n.title for n in notes_for(user_of("tina")) if n.kind == "message"] == ["Staff"]


def test_fee_reminder_goes_only_to_students_with_overdue_fees(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)

    def due(student, key, days_ago, amount, paid="0"):
        db.session.add(FeeDue(branch_id=main.id, student_id=student.id, session_id=student.session_id, kind="custom",
                              period_key=key, label="Fee", due_date=TODAY - timedelta(days=days_ago), amount=Decimal(amount),
                              discount=Decimal("0"), paid=Decimal(paid), status="partial" if paid != "0" else "pending"))
    due(s1, "a", 10, "1500")
    due(s1, "b", 5, "1000", paid="500")
    due(s2, "c", -5, "2000")                                                                      # not yet due
    db.session.commit()
    admin(client)
    assert b"{amount_due}" in client.get("/communication/new?kind=dues").data                      # template pre-filled
    client.post("/communication/new", data={"kind": "dues", "subject": "Fee reminder",
                                             "body": "{student}: pay Rs {amount_due} please"})
    msg = Message.query.one()
    rec = MessageRecipient.query.one()
    assert msg.recipient_count == 1 and rec.name == "Asha" and rec.body == "Asha: pay Rs 2,000 please"   # 1500 + 500 left
    assert [n.body for n in notes_for(user_of("pat")) if n.kind == "message"] == ["Asha: pay Rs 2,000 please"]


def test_message_rules_and_branch_scope(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    city = add_branch("CITY1", "City Branch")
    city_batch = mk_batch(city, mk_teacher(city, "City Teacher"), course="JEE", subject="Chemistry", name="JEE City Chem")
    admin(client)
    ok = {"kind": "batch", "batch_id": batch.id, "subject": "S", "body": "B"}
    post = lambda **o: client.post("/communication/new", data={**ok, **o})
    post(subject="  ")
    post(body="  ")
    post(body="x" * 1001)
    post(batch_id=city_batch.id)                                                                  # batch of another branch
    post(batch_id="")
    post(kind="martians")
    empty_batch = mk_batch(main, mk_teacher(main, "Second Teacher"), subject="Chemistry", name="Empty batch")
    post(batch_id=empty_batch.id)                                                                 # nobody enrolled
    assert Message.query.count() == 0
    assert post().status_code == 302 and Message.query.count() == 1


def test_message_email_is_optional_and_reports_failures(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    s1.guardian_email = "asha.parent@example.com"
    db.session.commit()
    admin(client)
    with mail.record_messages() as outbox:
        client.post("/communication/new", data={"kind": "batch", "batch_id": batch.id, "subject": "Hello",
                                                 "body": "Hi {student}", "send_email": "1"})
    assert len(outbox) == 1 and outbox[0].recipients == ["asha.parent@example.com"] and outbox[0].body == "Hi Asha"
    msg = Message.query.one()
    assert msg.send_email and msg.email_sent == 1 and msg.email_failed == 0
    assert MessageRecipient.query.one().email_status == "sent"
    # without email set up the box is refused with a clear message
    client.application.config["MAIL_SERVER"] = ""
    try:
        client.post("/communication/new", data={"kind": "batch", "batch_id": batch.id, "subject": "Again", "body": "Hi",
                                                 "send_email": "1"})
        assert Message.query.count() == 1 and any("Email is not set up" in m for m in flashes(client))
    finally:
        client.application.config["MAIL_SERVER"] = "localhost"


def test_message_history_is_per_branch(client):
    main, batch, s1, s2, sc1, sc2, pc, tc = mk_world_users(client)
    city = add_branch("CITY1", "City Branch")
    owner = make_user("owner", "boss")
    city_student = mk_student(city, "City Kid")
    far = communication_service.send_message(owner, city, "students", "City news", "Hello")
    admin(client)
    assert client.get(f"/communication/{far.id}").status_code == 403
    assert b"City news" not in client.get("/communication/").data
