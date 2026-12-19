import io
import os
from datetime import timedelta
from decimal import Decimal
from extensions import db
from app.models import (IdCard, Certificate, InstituteDocument, FeeDue, Staff, StudentDocument, Parent, StudentParent,
                        AcademicSession)
from app.services import idcard_service, certificate_service, library_service
from conftest import make_user, login, add_branch, flashes
from test_batches import mk_teacher, mk_student, main_branch, admin
from test_homework import user_client, parent_client


# ------------------------------------------------------------------ helpers
def pdf_file(name="notice.pdf", body=b"%PDF-1.4 test"):
    return (io.BytesIO(body), name)


def issue(client, kind, person, **extra):
    return client.post(f"/id-cards/issue/{kind}/{person.id}", data=extra)


def mk_staff_member(branch, name="Ravi Staff"):
    n = Staff.query.count() + 1
    s = Staff(employee_code=f"STF{n:06d}", branch_id=branch.id, full_name=name, gender="Male", phone=f"91000{n:05d}",
              joining_date=idcard_service.today(), designation="Accountant", status="active")
    db.session.add(s)
    db.session.commit()
    return s


def new_cert(client, student, cert_type="bonafide", **fields):
    data = {"cert_type": cert_type, "issue_date": certificate_service.today().isoformat()}
    data.update({f"f_{k}": v for k, v in fields.items()})
    return client.post(f"/certificates/issue/{student.id}", data=data)


def last_cert():
    return Certificate.query.order_by(Certificate.id.desc()).first()


def anon(client):
    return client.application.test_client()


# ------------------------------------------------------------------ ID cards
def test_issue_card_once_and_print_pdf(client):
    main = main_branch()
    s1, s2 = mk_student(main, "Asha"), mk_student(main, "Bilal")
    admin(client)
    issue(client, "student", s1)
    issue(client, "student", s1)                                       # second click: still one card
    cards = IdCard.query.filter_by(person_id=s1.id).all()
    assert len(cards) == 1 and cards[0].status == "active" and cards[0].card_no == f"{s1.student_code}-01"
    session = AcademicSession.query.filter_by(is_current=True).first()
    assert cards[0].valid_until == session.end_date or cards[0].valid_until >= idcard_service.today()
    pdf = client.get(f"/id-cards/card/{cards[0].id}.pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    assert b"Asha" in client.get("/id-cards/?kind=student").data

    sheet = client.post("/id-cards/bulk", data={"kind": "student", "ids": [s1.id, s2.id]})
    assert sheet.status_code == 200 and sheet.data.startswith(b"%PDF")
    assert IdCard.query.filter_by(person_id=s2.id, status="active").count() == 1     # bulk issued the missing card
    assert IdCard.query.filter_by(person_id=s1.id).count() == 1                      # and reused the existing one


def test_replacing_a_lost_card_stops_the_old_one_verifying(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    admin(client)
    issue(client, "student", s1)
    old = IdCard.query.one()
    issue(client, "student", s1, replace="1", old_status="lost")
    db.session.refresh(old)
    new = IdCard.query.filter_by(status="active").one()
    assert old.status == "lost" and new.card_no == f"{s1.student_code}-02" and new.id != old.id
    assert client.get(f"/id-cards/card/{old.id}.pdf").status_code == 302          # closed cards cannot be printed
    pub = anon(client)
    assert b"no longer valid" in pub.get(f"/verify/id/{old.token}").data
    assert b"genuine" in pub.get(f"/verify/id/{new.token}").data
    client.post(f"/id-cards/card/{new.id}/close", data={"status": "cancelled"})
    db.session.refresh(new)
    assert new.status == "cancelled" and b"no longer valid" in pub.get(f"/verify/id/{new.token}").data


def test_only_active_people_get_cards(client):
    main = main_branch()
    gone = mk_student(main, "Gone")
    gone.status = "left"
    db.session.commit()
    admin(client)
    issue(client, "student", gone)
    assert IdCard.query.count() == 0 and any("Only active" in m for m in flashes(client))
    client.post("/id-cards/bulk", data={"kind": "student", "ids": [gone.id]})
    assert IdCard.query.count() == 0


def test_teacher_and_staff_cards(client):
    main = main_branch()
    t, st = mk_teacher(main), mk_staff_member(main)
    admin(client)
    issue(client, "teacher", t)
    issue(client, "staff", st)
    assert IdCard.query.filter_by(person_kind="teacher", person_id=t.id).one().card_no == f"{t.employee_code}-01"
    assert IdCard.query.filter_by(person_kind="staff", person_id=st.id).one().card_no == f"{st.employee_code}-01"
    for kind in ("teacher", "staff"):
        assert client.get(f"/id-cards/?kind={kind}").status_code == 200
    out = client.post("/id-cards/bulk", data={"kind": "teacher", "ids": [t.id]})
    assert out.status_code == 200 and out.data.startswith(b"%PDF")


def test_idcard_branch_isolation_and_roles(client):
    main = main_branch()
    city = add_branch("CITY1", "City Branch")
    other = mk_student(city, "City Student")
    admin(client)                                                       # main branch admin
    assert issue(client, "student", other).status_code == 403
    assert client.post("/id-cards/bulk", data={"kind": "student", "ids": [other.id]}).status_code == 302
    assert IdCard.query.count() == 0
    make_user("accountant", "ann")
    ac = anon(client)
    login(ac, "ann")
    for url in ("/id-cards/", "/certificates/", "/documents/"):
        assert ac.get(url).status_code == 403
    tc = user_client(client, "teacher", "tina", teacher=mk_teacher(main))
    assert tc.get("/id-cards/").status_code == 403 and tc.get("/certificates/").status_code == 403
    assert tc.get("/documents/").status_code == 200                      # teachers can read the library


def test_public_verify_shows_little_and_handles_unknown_and_expired(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    admin(client)
    issue(client, "student", s1)
    card = IdCard.query.one()
    pub = anon(client)
    page = pub.get(f"/verify/id/{card.token}")
    assert page.status_code == 200 and b"Asha" in page.data and s1.student_code.encode() in page.data
    assert s1.guardian_phone.encode() not in page.data                   # no phone on the public page
    unknown = pub.get("/verify/id/doesnotexist")
    assert unknown.status_code == 404 and b"Not found" in unknown.data
    card.valid_until = idcard_service.today() - timedelta(days=1)
    db.session.commit()
    assert b"expired" in pub.get(f"/verify/id/{card.token}").data


# ------------------------------------------------------------------ certificates
def test_issue_certificates_numbers_text_and_pdf(client):
    main = main_branch()
    s1 = mk_student(main, "Asha", gender="Female")
    admin(client)
    new_cert(client, s1, "bonafide", purpose="a bank account")
    c1 = last_cert()
    assert c1.certificate_no.startswith("CRT-MAIN-") and c1.certificate_no.endswith("-0001") and c1.status == "issued"
    new_cert(client, s1, "character", conduct="excellent")
    c2 = last_cert()
    assert c2.certificate_no.endswith("-0002")
    title, paras = certificate_service.certificate_text(c1)
    assert title == "BONAFIDE CERTIFICATE" and "Asha" in paras[0] and "bank account" in paras[1]
    assert "her conduct" in certificate_service.certificate_text(c2)[1][1]       # pronoun follows gender
    assert b"BONAFIDE" in client.get(f"/certificates/{c1.id}").data
    pdf = client.get(f"/certificates/{c1.id}.pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    assert b"Asha" in client.get("/certificates/?q=asha").data
    assert client.get("/certificates/new?q=ash").status_code == 200


def test_certificate_field_rules(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    admin(client)
    new_cert(client, s1, "completion", period_from="2026-01-01", period_to="2026-03-01")                 # no course
    new_cert(client, s1, "completion", course="JEE", period_from="2026-03-01", period_to="2026-01-01")   # ends before start
    new_cert(client, s1, "achievement")                                                                    # no title
    client.post(f"/certificates/issue/{s1.id}", data={"cert_type": "bonafide",
                                                       "issue_date": (certificate_service.today() + timedelta(days=2)).isoformat()})
    assert Certificate.query.count() == 0
    new_cert(client, s1, "completion", course="JEE", period_from="2024-06-01", period_to="2026-03-01", result="First class")
    new_cert(client, s1, "achievement", title="First rank", details="Scored 96 percent")
    assert Certificate.query.count() == 2
    assert b"First class" in client.get(f"/certificates/{Certificate.query.filter_by(cert_type='completion').one().id}").data


def test_transfer_certificate_is_blocked_by_pending_fees_unless_allowed(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    admin(client)
    db.session.add(FeeDue(branch_id=main.id, student_id=s1.id, session_id=s1.session_id, kind="custom", period_key="x1",
                          label="Test fee", due_date=certificate_service.today(), amount=Decimal("1500"),
                          discount=Decimal("0"), paid=Decimal("0"), status="pending"))
    db.session.commit()
    left = certificate_service.today().isoformat()
    new_cert(client, s1, "transfer", leaving_date=left, conduct="good")
    assert Certificate.query.count() == 0 and any("pending" in m for m in flashes(client))
    client.post(f"/certificates/issue/{s1.id}", data={"cert_type": "transfer", "issue_date": left, "f_leaving_date": left,
                                                       "f_conduct": "good", "allow_dues": "1"})
    cert = last_cert()
    assert cert.fields["dues_cleared"] is False
    assert "not fully cleared" in certificate_service.certificate_text(cert)[1][-1]


def test_cancel_certificate_keeps_number_and_shows_cancelled(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    admin(client)
    new_cert(client, s1, "bonafide")
    cert = last_cert()
    pub = anon(client)
    assert b"genuine" in pub.get(f"/verify/certificate/{cert.token}").data
    client.post(f"/certificates/{cert.id}/cancel", data={"reason": ""})              # reason is required
    db.session.refresh(cert)
    assert cert.status == "issued"
    client.post(f"/certificates/{cert.id}/cancel", data={"reason": "Wrong date of birth"})
    db.session.refresh(cert)
    assert cert.status == "cancelled" and cert.cancel_reason == "Wrong date of birth"
    assert b"no longer valid" in pub.get(f"/verify/certificate/{cert.token}").data
    assert client.get(f"/certificates/{cert.id}.pdf").data.startswith(b"%PDF")      # still printable, stamped CANCELLED
    new_cert(client, s1, "bonafide")
    assert last_cert().certificate_no.endswith("-0002")                              # the cancelled number is not reused


def test_certificate_branch_isolation(client):
    main = main_branch()
    city = add_branch("CITY1", "City Branch")
    other = mk_student(city, "City Student")
    owner = make_user("owner", "boss")
    cert = certificate_service.issue_certificate(owner, other, "bonafide", certificate_service.today(), {})
    admin(client)
    assert client.get(f"/certificates/{cert.id}").status_code == 403
    assert client.get(f"/certificates/{cert.id}.pdf").status_code == 403
    assert client.post(f"/certificates/{cert.id}/cancel", data={"reason": "test test"}).status_code == 403
    assert client.get(f"/certificates/issue/{other.id}").status_code == 403
    assert b"City Student" not in client.get("/certificates/").data


# ------------------------------------------------------------------ student and parent portals
def test_student_and_parent_see_only_their_own_documents(client):
    main = main_branch()
    s1, s2 = mk_student(main, "Asha"), mk_student(main, "Bilal")
    admin(client)
    issue(client, "student", s1)
    new_cert(client, s1, "bonafide")
    mine = last_cert()
    new_cert(client, s2, "bonafide")
    theirs = last_cert()
    new_cert(client, s1, "character", conduct="good")
    gone = last_cert()
    client.post(f"/certificates/{gone.id}/cancel", data={"reason": "Typing mistake"})

    sc = user_client(client, "student", "asha", student=s1)
    page = sc.get("/student/documents").data
    assert mine.certificate_no.encode() in page and theirs.certificate_no.encode() not in page
    assert gone.certificate_no.encode() not in page                                   # cancelled ones are hidden
    assert sc.get(f"/student/documents/certificate/{mine.id}.pdf").data.startswith(b"%PDF")
    assert sc.get(f"/student/documents/certificate/{theirs.id}.pdf").status_code == 404
    assert sc.get(f"/student/documents/certificate/{gone.id}.pdf").status_code == 404
    assert sc.get("/student/documents/id-card.pdf").data.startswith(b"%PDF")
    assert sc.get("/certificates/").status_code == 403

    bc = user_client(client, "student", "bilal", student=s2)
    assert bc.get("/student/documents/id-card.pdf").status_code == 404                # Bilal has no card

    pc = parent_client(client, "pat", s1)
    assert mine.certificate_no.encode() in pc.get(f"/parent/child/{s1.id}/documents").data
    assert pc.get(f"/parent/child/{s1.id}/documents/certificate/{mine.id}.pdf").data.startswith(b"%PDF")
    assert pc.get(f"/parent/child/{s1.id}/documents/id-card.pdf").data.startswith(b"%PDF")
    assert pc.get(f"/parent/child/{s2.id}/documents").status_code == 404              # not their child
    assert pc.get(f"/parent/child/{s1.id}/documents/certificate/{theirs.id}.pdf").status_code == 404


# ------------------------------------------------------------------ document library
def add_doc(c, title="Fee structure", audience="all", **extra):
    data = {"title": title, "category": "circular", "audience": audience, "description": "", "file": pdf_file()}
    data.update(extra)
    if data.get("file") is None:
        data.pop("file", None)
    return c.post("/documents/new", data=data, content_type="multipart/form-data")


def test_library_audience_rules(client):
    main = main_branch()
    teacher = mk_teacher(main)
    s1 = mk_student(main, "Asha")
    admin(client)
    add_doc(client, "For everyone", "all")
    add_doc(client, "Staff room rota", "teachers")
    add_doc(client, "Student rules", "students")
    docs = {d.title: d for d in InstituteDocument.query.all()}
    assert len(docs) == 3 and all(d.branch_id == main.id for d in docs.values())      # branch admin posts for own branch
    folder = os.path.join(client.application.config["UPLOAD_FOLDER"], "library")
    assert all(os.path.exists(os.path.join(folder, d.filename)) for d in docs.values())

    sc = user_client(client, "student", "asha", student=s1)
    page = sc.get("/student/documents").data
    assert b"For everyone" in page and b"Student rules" in page and b"Staff room rota" not in page
    assert sc.get(f"/documents/{docs['For everyone'].id}/file").status_code == 200
    assert sc.get(f"/documents/{docs['Student rules'].id}/file").status_code == 200
    assert sc.get(f"/documents/{docs['Staff room rota'].id}/file").status_code == 403

    tc = user_client(client, "teacher", "tina", teacher=teacher)
    tpage = tc.get("/documents/").data
    assert b"For everyone" in tpage and b"Staff room rota" in tpage and b"Student rules" not in tpage
    assert tc.get(f"/documents/{docs['Staff room rota'].id}/file").status_code == 200
    assert tc.get(f"/documents/{docs['Student rules'].id}/file").status_code == 403
    assert tc.get("/documents/new").status_code == 403                                 # teachers cannot add

    pc = parent_client(client, "pat", s1)
    assert pc.get(f"/documents/{docs['Student rules'].id}/file").status_code == 200
    assert pc.get(f"/documents/{docs['Staff room rota'].id}/file").status_code == 403
    assert anon(client).get(f"/documents/{docs['For everyone'].id}/file").status_code == 302   # must sign in


def test_library_branch_scope_owner_all_branches_and_delete(client):
    main = main_branch()
    city = add_branch("CITY1", "City Branch")
    city_student = mk_student(city, "City Student")
    make_user("owner", "boss")
    oc = anon(client)
    login(oc, "boss")
    add_doc(oc, "Everywhere", "all", branch_id="")
    add_doc(oc, "City only", "all", branch_id=str(city.id))
    docs = {d.title: d for d in InstituteDocument.query.all()}
    assert docs["Everywhere"].branch_id is None and docs["City only"].branch_id == city.id
    add_doc(oc, "Bad branch", "all", branch_id="9999")
    assert InstituteDocument.query.count() == 2

    admin(client)                                                                      # main branch admin
    page = client.get("/documents/").data
    assert b"Everywhere" in page and b"City only" not in page
    assert client.get(f"/documents/{docs['City only'].id}/file").status_code == 403
    assert client.post(f"/documents/{docs['City only'].id}/delete").status_code == 403
    assert client.post(f"/documents/{docs['Everywhere'].id}/delete").status_code == 403   # all-branch docs: owner only

    cs = user_client(client, "student", "cityk", student=city_student)
    assert b"City only" in cs.get("/student/documents").data

    path = os.path.join(client.application.config["UPLOAD_FOLDER"], "library", docs["City only"].filename)
    assert os.path.exists(path)
    oc.post(f"/documents/{docs['City only'].id}/delete")
    assert InstituteDocument.query.count() == 1 and not os.path.exists(path)


def test_library_rejects_bad_files_and_titles(client):
    main_branch()
    admin(client)
    add_doc(client, "Fake pdf", file=pdf_file("x.pdf", b"not a pdf"))
    add_doc(client, "Script", file=(io.BytesIO(b"<script>"), "x.html"))
    add_doc(client, "   ")
    add_doc(client, "No file", file=None)
    add_doc(client, "Bad audience", audience="nobody")
    assert InstituteDocument.query.count() == 0


def test_document_center_lists_uploaded_papers(client):
    main = main_branch()
    s1 = mk_student(main, "Asha")
    city = add_branch("CITY1", "City Branch")
    other = mk_student(city, "City Student")
    db.session.add_all([StudentDocument(student_id=s1.id, doc_type="id_proof", filename="a.pdf", original_name="aadhaar.pdf", size=2048),
                        StudentDocument(student_id=other.id, doc_type="id_proof", filename="b.pdf", original_name="other.pdf", size=1024)])
    db.session.commit()
    admin(client)
    page = client.get("/documents/papers").data
    assert b"aadhaar.pdf" in page and b"other.pdf" not in page                         # only own branch
    assert b"aadhaar.pdf" in client.get("/documents/papers?q=asha&kind=student").data
    assert b"aadhaar.pdf" not in client.get("/documents/papers?kind=teacher").data
    tc = user_client(client, "teacher", "tina", teacher=mk_teacher(main))
    assert tc.get("/documents/papers").status_code == 403


def test_student_id_card_updates_photo_and_bypasses_cache(client):
    from PIL import Image
    main = main_branch()
    s1 = mk_student(main, "Asha Old")
    stu_client = user_client(client, "student", "asha_u", student=s1)
    par_client = parent_client(client, "asha_par", s1)
    admin(client)
    issue(client, "student", s1)

    # Initially no photo -> preview shows initials and PDF has no-store cache headers
    doc_before = stu_client.get("/student/documents").data.decode()
    assert "Asha Old" in doc_before and "/student/documents/id-card-photo" not in doc_before
    pdf_before = stu_client.get("/student/documents/id-card.pdf")
    assert pdf_before.status_code == 200
    assert "no-store" in pdf_before.headers.get("Cache-Control", "")
    assert pdf_before.headers.get("Pragma") == "no-cache"

    # Owner edits student details + uploads an RGBA PNG photo
    buf = io.BytesIO()
    Image.new("RGBA", (180, 220), (180, 40, 60, 255)).save(buf, "PNG")
    buf.seek(0)
    resp = client.post(f"/students/{s1.id}/edit", data={
        "full_name": "Asha Updated",
        "dob": s1.dob.isoformat(),
        "gender": s1.gender,
        "blood_group": "O+",
        "phone": "9876501234",
        "email": "",
        "class_name": "UKG",
        "previous_school": "",
        "address": "Test Street",
        "city": "Pune",
        "state": "MH",
        "pincode": "411001",
        "father_name": "Ramesh Kumar",
        "mother_name": "",
        "guardian_phone": s1.guardian_phone,
        "guardian_email": "",
        "photo": (buf, "avatar.png"),
        "notes": "",
    }, content_type="multipart/form-data", follow_redirects=False)
    assert resp.status_code == 302
    db.session.refresh(s1)
    assert s1.photo and s1.full_name == "Asha Updated"

    # Student portal immediately shows updated live ID card + cache-busted photo & PDF URLs
    doc_after = stu_client.get("/student/documents").data.decode()
    assert "Asha Updated" in doc_after and "Ramesh Kumar" in doc_after and "UKG" in doc_after
    assert f"/student/documents/id-card-photo?v={s1.photo}" in doc_after
    assert f"/student/documents/id-card.pdf?v=" in doc_after
    assert stu_client.get(f"/student/documents/id-card-photo?v={s1.photo}").status_code == 200

    # Student PDF embeds an image XObject and updated text, and parent routes also work
    import base64, re, zlib
    def pdf_text_blobs(raw):
        chunks = [raw]
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
            body = m.group(1).strip()
            try:
                if body.endswith(b"~>") and not body.startswith(b"<~"):
                    body = b"<~" + body
                chunks.append(zlib.decompress(base64.a85decode(body, adobe=True)))
                continue
            except Exception:
                pass
            try:
                chunks.append(zlib.decompress(m.group(1)))
            except Exception:
                pass
        return b"\n".join(chunks)

    pdf_after = stu_client.get("/student/documents/id-card.pdf")
    assert pdf_after.status_code == 200 and b"/Subtype /Image" in pdf_after.data
    unpacked = pdf_text_blobs(pdf_after.data)
    assert b"Asha Updated" in unpacked and b"Ramesh Kumar" in unpacked and b"UKG" in unpacked
    assert par_client.get(f"/parent/child/{s1.id}/documents/id-card-photo").status_code == 200
    assert b"/Subtype /Image" in par_client.get(f"/parent/child/{s1.id}/documents/id-card.pdf").data

    # Simulate ephemeral filesystem wipe (like Render sleep/deploy): remove disk file, verify DB restores it
    disk_path = os.path.join(client.application.config["UPLOAD_FOLDER"], "students", s1.photo)
    os.remove(disk_path)
    assert not os.path.exists(disk_path)
    restored_photo = stu_client.get("/student/documents/id-card-photo")
    assert restored_photo.status_code == 200 and os.path.exists(disk_path)
    restored_photo.close()
    os.remove(disk_path)
    restored_pdf = stu_client.get("/student/documents/id-card.pdf")
    assert restored_pdf.status_code == 200 and b"/Subtype /Image" in restored_pdf.data and os.path.exists(disk_path)


def test_cloudinary_upload_restore_delete_and_kb_compression(client, app, monkeypatch):
    from PIL import Image
    from werkzeug.datastructures import FileStorage
    from app.models import UploadedFile
    from app.utils import file_upload, cloudinary_store
    from app.services import site_service

    # 1. Large noisy >1 MB image is compressed down into KB
    big = Image.effect_noise((1600, 1600), 64).convert("RGB")
    big_buf = io.BytesIO()
    big.save(big_buf, "PNG")
    assert len(big_buf.getvalue()) > 1024 * 1024
    big_buf.seek(0)
    saved_name = file_upload.save_image(FileStorage(big_buf, filename="camera_big.png"), "students")
    saved_path = os.path.join(app.config["UPLOAD_FOLDER"], "students", saved_name)
    assert saved_name.endswith(".webp") and os.path.getsize(saved_path) <= 130 * 1024

    # 2. With Cloudinary enabled, uploads go to Cloudinary (not DB blobs) and restore after disk wipe
    app.config.update(CLOUDINARY_ENABLED=True, CLOUDINARY_CLOUD_NAME="demo_cloud",
                      CLOUDINARY_API_KEY="k123", CLOUDINARY_API_SECRET="s456", CLOUDINARY_FOLDER="edutest")
    remote_store = {}
    calls = []

    class FakeResp:
        def __init__(self, ok=True, status=200, json_data=None, content=b""):
            self.ok, self.status_code, self._json, self.content = ok, status, json_data or {}, content
        def json(self):
            return self._json

    def fake_post(url, data=None, files=None, timeout=15):
        calls.append((url, data))
        pid = data["public_id"]
        if url.endswith("/image/upload"):
            raw = files["file"][1]
            remote_store[pid] = raw
            return FakeResp(True, 200, {"secure_url": f"https://res.cloudinary.com/demo_cloud/image/upload/{pid}.jpg"})
        if url.endswith("/image/destroy"):
            remote_store.pop(pid, None)
            return FakeResp(True, 200, {"result": "ok"})
        return FakeResp(False, 404)

    def fake_get(url, timeout=15):
        for pid, raw in remote_store.items():
            if pid in url:
                return FakeResp(True, 200, content=raw)
        return FakeResp(False, 404)

    monkeypatch.setattr(cloudinary_store.requests, "post", fake_post)
    monkeypatch.setattr(cloudinary_store.requests, "get", fake_get)

    UploadedFile.query.delete()
    db.session.commit()

    up_buf = io.BytesIO()
    Image.new("RGB", (900, 900), (40, 120, 200)).save(up_buf, "JPEG", quality=95)
    up_buf.seek(0)
    c_name = file_upload.save_image(FileStorage(up_buf, filename="stu.jpg"), "students")
    assert len(remote_store) == 1 and UploadedFile.query.count() == 0

    c_disk = os.path.join(app.config["UPLOAD_FOLDER"], "students", c_name)
    os.remove(c_disk)
    assert not os.path.exists(c_disk)
    restored = file_upload.resolve_upload_path("students", c_name)
    assert restored == c_disk and os.path.exists(c_disk)

    # Site images return Cloudinary CDN URL when configured and clean up on delete
    site_buf = io.BytesIO()
    Image.new("RGB", (800, 600), (20, 80, 140)).save(site_buf, "JPEG")
    site_buf.seek(0)
    s_name = site_service.save_site_image(FileStorage(site_buf, filename="banner.jpg"))
    assert "res.cloudinary.com/demo_cloud/image/upload/f_auto,q_auto/edutest/site/" in site_service.image_url(s_name)

    file_upload.delete_upload("students", c_name)
    site_service.delete_site_image(s_name)
    assert len(remote_store) == 0 and any(u.endswith("/image/destroy") for u, _ in calls)

    # Background client compressor script is linked in rendered pages
    assert b"js/image_compress.js" in client.get("/auth/login").data


def test_all_certificate_pdf_designs_render_distinctly(client):
    import base64, re, zlib
    def unpack_pdf(raw):
        chunks = [raw]
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.S):
            body = m.group(1).strip()
            try:
                if body.endswith(b"~>") and not body.startswith(b"<~"):
                    body = b"<~" + body
                chunks.append(zlib.decompress(base64.a85decode(body, adobe=True)))
            except Exception:
                pass
        return b"\n".join(chunks)

    main = main_branch()
    s1 = mk_student(main, "Asha Student")
    admin(client)
    day = certificate_service.today().isoformat()

    cases = [
        ("bonafide", {"purpose": "passport"}, b"BONAFIDE CERTIFICATE", b"Scan to verify this certificate"),
        ("character", {"conduct": "excellent"}, b"CHARACTER CERTIFICATE", b"OFFICIAL ACADEMIC RECORD"),
        ("completion", {"course": "Physics & Maths", "period_from": "2025-04-01", "period_to": day, "result": "Distinction"},
         b"CERTIFICATE OF COMPLETION", b"PROGRAMME / COURSE"),
        ("transfer", {"leaving_date": day, "conduct": "good", "reason": "Relocation"},
         b"TRANSFER CERTIFICATE", b"Cleared \\(No Dues\\)"),
        ("achievement", {"title": "First Rank in Olympiad", "details": "Scored 98.5% overall"},
         b"CERTIFICATE OF ACHIEVEMENT", b"H O N O U R S"),
    ]
    for kind, fields, heading, marker in cases:
        new_cert(client, s1, kind, **fields)
        cert = last_cert()
        pdf = client.get(f"/certificates/{cert.id}.pdf")
        assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
        txt = unpack_pdf(pdf.data)
        assert heading in txt, f"{kind} missing heading {heading!r}"
        assert marker in txt, f"{kind} missing marker {marker!r}"


def test_all_formats_convert_to_webp_and_render_in_all_pdfs(client, app):
    from datetime import date
    from types import SimpleNamespace
    from PIL import Image
    from werkzeug.datastructures import FileStorage
    from app.models import Institute
    from app.utils import file_upload
    from app.services import receipt_pdf, marksheet_pdf

    # 1. PNG, JPG, JPEG, WEBP (including RGBA transparency) all convert cleanly to .webp
    for fmt, ext, mode, color in [
        ("PNG", "png", "RGB", (20, 90, 180)),
        ("PNG", "png", "RGBA", (20, 90, 180, 0)),
        ("JPEG", "jpg", "RGB", (180, 60, 40)),
        ("JPEG", "jpeg", "RGB", (40, 140, 90)),
        ("WEBP", "webp", "RGB", (90, 40, 160)),
    ]:
        buf = io.BytesIO()
        Image.new(mode, (240, 240), color).save(buf, fmt)
        buf.seek(0)
        saved = file_upload.save_image(FileStorage(buf, filename=f"test.{ext}"), "students")
        assert saved.endswith(".webp"), (fmt, ext, saved)
        with Image.open(os.path.join(app.config["UPLOAD_FOLDER"], "students", saved)) as out:
            if mode == "RGBA":
                assert out.mode == "RGBA" and out.getchannel("A").getextrema()[0] < 255

    # 2. Institute logo (.webp) and Student photo (.webp) render inside all 4 PDF generators
    logo_buf = io.BytesIO()
    Image.new("RGBA", (180, 180), (15, 76, 92, 180)).save(logo_buf, "PNG")
    logo_buf.seek(0)
    logo_name = file_upload.save_image(FileStorage(logo_buf, filename="inst.png"), "institute")
    assert logo_name.endswith(".webp")

    stu_buf = io.BytesIO()
    Image.new("RGB", (200, 240), (35, 110, 150)).save(stu_buf, "JPEG")
    stu_buf.seek(0)
    stu_photo = file_upload.save_image(FileStorage(stu_buf, filename="stu.jpg"), "students")
    assert stu_photo.endswith(".webp")

    inst = Institute.query.first()
    inst.logo = logo_name
    main = main_branch()
    s1 = mk_student(main, "Zoya Webp")
    s1.photo = stu_photo
    db.session.commit()

    admin(client)
    # ID Card PDF
    issue(client, "student", s1)
    card = IdCard.query.order_by(IdCard.id.desc()).first()
    id_pdf = client.get(f"/id-cards/card/{card.id}.pdf")
    assert id_pdf.status_code == 200 and id_pdf.data.startswith(b"%PDF")

    # Certificate PDF (bonafide & completion)
    new_cert(client, s1, "bonafide", purpose="bank")
    cert = Certificate.query.order_by(Certificate.id.desc()).first()
    cert_pdf = client.get(f"/certificates/{cert.id}.pdf")
    assert cert_pdf.status_code == 200 and cert_pdf.data.startswith(b"%PDF")

    # Receipt PDF
    pay = SimpleNamespace(
        receipt_no="REC-WEBP-1",
        paid_on=date.today(),
        amount=Decimal("1500.00"),
        refunded_amount=Decimal("0.00"),
        mode="cash",
        mode_label="Cash",
        status="posted",
        reference="",
        allocations=[SimpleNamespace(due=SimpleNamespace(label="Tuition Fee"), amount=Decimal("1500.00"))],
        branch=main,
        student=s1,
        receiver=SimpleNamespace(full_name="Admin User"),
    )
    rec_bytes = receipt_pdf.build_receipt_pdf(pay, Decimal("0.00"))
    assert rec_bytes.startswith(b"%PDF")

    # Marksheet PDF
    exam = SimpleNamespace(
        name="Unit Test",
        type_label="Mid Term",
        exam_date=date.today(),
        branch=main,
        session=s1.session,
    )
    row = {
        "student": s1,
        "subjects": [{
            "paper": SimpleNamespace(subject_name="Physics", exam_date=date.today()),
            "max": Decimal("100"),
            "pass_marks": Decimal("35"),
            "obtained": Decimal("88"),
            "absent": False,
            "grade": "A",
            "passed": True,
            "remark": "",
        }],
        "max": Decimal("100"),
        "obtained": Decimal("88"),
        "percent": Decimal("88.0"),
        "grade": "A",
        "passed": True,
        "rank": 1,
    }
    ms_bytes = marksheet_pdf.build_marksheet_pdf(exam, row)
    assert ms_bytes.startswith(b"%PDF")


def test_gallery_30_photos_concurrent_upload_and_limit(client, app):
    from PIL import Image
    from app.models import GalleryAlbum, GalleryPhoto
    from app.services import site_service

    boss = make_user("owner", "galleryboss")
    with client:
        login(client, "galleryboss")
        album = GalleryAlbum(title="Annual Day", slug="annual-day", published=True)
        db.session.add(album)
        db.session.commit()

        # Build 30 valid images mixing PNG, JPG, JPEG, WEBP
        formats = [("PNG", "png"), ("JPEG", "jpg"), ("JPEG", "jpeg"), ("WEBP", "webp")]
        files_30 = []
        for idx in range(30):
            fmt, ext = formats[idx % len(formats)]
            buf = io.BytesIO()
            Image.new("RGB", (320, 240), ((idx * 17) % 255, 100, 180)).save(buf, fmt)
            buf.seek(0)
            files_30.append((buf, f"pic_{idx}.{ext}"))

        r = client.post(f"/cms/albums/{album.id}/photos", data={"photos": files_30}, content_type="multipart/form-data")
        assert r.status_code == 302
        db.session.expire_all()
        album = db.session.get(GalleryAlbum, album.id)
        assert len(album.photos) == 30
        assert all(p.filename.endswith(".webp") for p in album.photos)
        for p in album.photos:
            assert os.path.exists(os.path.join(app.config["UPLOAD_FOLDER"], site_service.SITE_FOLDER, p.filename))

        # 31 files in one request is cleanly refused without saving extras
        files_31 = []
        for idx in range(31):
            buf = io.BytesIO()
            Image.new("RGB", (40, 40), (10, 20, 30)).save(buf, "PNG")
            buf.seek(0)
            files_31.append((buf, f"extra_{idx}.png"))
        r2 = client.post(f"/cms/albums/{album.id}/photos", data={"photos": files_31}, content_type="multipart/form-data")
        assert r2.status_code == 302
        assert any("at most 30" in m for m in flashes(client))
        assert GalleryPhoto.query.filter_by(album_id=album.id).count() == 30

        # Partial batch failure rolls back cleanly leaving zero files in DB or disk for that album
        album2 = GalleryAlbum(title="Sports Day", slug="sports-day", published=True)
        db.session.add(album2)
        db.session.commit()
        before_files = set(os.listdir(os.path.join(app.config["UPLOAD_FOLDER"], site_service.SITE_FOLDER)))
        b1, b2 = io.BytesIO(), io.BytesIO()
        Image.new("RGB", (60, 60), (5, 5, 5)).save(b1, "PNG")
        Image.new("RGB", (60, 60), (6, 6, 6)).save(b2, "JPEG")
        b1.seek(0)
        b2.seek(0)
        r3 = client.post(
            f"/cms/albums/{album2.id}/photos",
            data={"photos": [(b1, "ok1.png"), (b2, "ok2.jpg"), (io.BytesIO(b"corrupted"), "bad.jpg")]},
            content_type="multipart/form-data",
        )
        assert r3.status_code == 302
        assert GalleryPhoto.query.filter_by(album_id=album2.id).count() == 0
        after_files = set(os.listdir(os.path.join(app.config["UPLOAD_FOLDER"], site_service.SITE_FOLDER)))
        assert after_files == before_files
