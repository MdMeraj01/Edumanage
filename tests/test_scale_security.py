"""Security hardening, campus-scale login key, and 10k bulk notification + parallel push tests."""
import json
import time
import pytest
from extensions import db
from app import create_app
from app.models import Notification, PushSubscription
from app.services import notification_service as ns, push_service
from conftest import make_user


def test_security_headers_and_no_store_on_login(client):
    r_home = client.get("/")
    assert r_home.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_home.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert r_home.headers.get("Cross-Origin-Opener-Policy") == "same-origin"
    assert "geolocation=(self)" in (r_home.headers.get("Permissions-Policy") or "")

    r_login = client.get("/auth/login")
    assert r_login.status_code == 200
    assert "no-store" in (r_login.headers.get("Cache-Control") or "")


def test_production_refuses_default_secret_key(monkeypatch):
    import config
    monkeypatch.setattr(config.ProductionConfig, "SECRET_KEY", "dev-only-change-me")
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        create_app("production")


def test_bulk_10k_notifications_and_chunked_push_dispatch(client, monkeypatch):
    u1 = make_user("student", "sub_user_1")
    u2 = make_user("student", "sub_user_2")
    db.session.add(PushSubscription(
        user_id=u1.id, endpoint_hash="h1" * 32, endpoint="https://push.example/1",
        p256dh="A" * 30, auth="B" * 16, device="Chrome on Android",
    ))
    db.session.add(PushSubscription(
        user_id=u2.id, endpoint_hash="h2" * 32, endpoint="https://push.example/2",
        p256dh="C" * 30, auth="D" * 16, device="Chrome on Windows",
    ))
    db.session.commit()

    sent = []
    monkeypatch.setattr(push_service, "_deliver", lambda info, payload, priv, subj: sent.append(
        (info["endpoint"], json.loads(payload))))

    t0 = time.perf_counter()
    # Queue 10,000 notifications (u1, u2 plus 9,998 recipient IDs)
    uids = [u1.id, u2.id] + list(range(10000, 19998))
    count = ns.notify(uids, "notice", "Holiday Tomorrow", "Campus stays closed tomorrow.", "/notices/1")
    assert count == 10000
    ns.commit_and_push()
    elapsed = time.perf_counter() - t0

    assert elapsed < 10.0
    assert Notification.query.count() == 10000
    assert len(sent) == 2
    endpoints = {ep: p for ep, p in sent}
    assert endpoints["https://push.example/1"]["title"] == "Holiday Tomorrow"
    assert "/notifications/" in endpoints["https://push.example/1"]["url"]
    assert endpoints["https://push.example/1"]["unread"] == 1


def test_login_rate_limit_key_separates_accounts_on_same_ip(app):
    from app.blueprints.auth.routes import _login_account_key
    with app.test_request_context("/auth/login", method="POST", data={"identifier": "student1"}):
        k1 = _login_account_key()
    with app.test_request_context("/auth/login", method="POST", data={"identifier": "student2"}):
        k2 = _login_account_key()
    assert k1 != k2


def test_social_share_card_and_og_tags_on_site_and_login(client):
    import io
    from PIL import Image
    from conftest import login
    r_card = client.get("/share-card.png")
    assert r_card.status_code == 200 and r_card.mimetype == "image/png"
    im = Image.open(io.BytesIO(r_card.data))
    assert im.size == (1200, 630)

    for url in ("/", "/auth/login"):
        html = client.get(url).data.decode()
        assert 'property="og:title"' in html
        assert 'property="og:description"' in html
        assert "/share-card.png" in html
        assert 'name="twitter:card"' in html

    assert "Allow: /share-card.png" in client.get("/robots.txt").data.decode()

    make_user("owner", "boss_share")
    login(client, "boss_share")
    cms_html = client.get("/cms/").data.decode()
    assert 'id="client-share-msg"' in cms_html and "wa.me/?text=" in cms_html


def test_push_deliver_uses_high_urgency_and_reuses_http_session(monkeypatch):
    import pywebpush
    calls = []

    def fake_webpush(**kw):
        calls.append(kw)
        return "ok"

    monkeypatch.setattr(pywebpush, "webpush", fake_webpush)
    push_service._deliver({"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "a", "auth": "b"}},
                          '{"title":"Hi"}', "priv", "mailto:a@b.c")
    push_service._deliver({"endpoint": "https://fcm.googleapis.com/fcm/send/y", "keys": {"p256dh": "a", "auth": "b"}},
                          '{"title":"Hi2"}', "priv", "mailto:a@b.c")
    assert len(calls) == 2
    assert calls[0]["headers"] == {"Urgency": "high"}
    assert calls[0]["timeout"] == 6
    assert calls[0]["requests_session"] is not None
    assert calls[0]["requests_session"] is calls[1]["requests_session"]


def test_pdf_and_private_files_support_inline_preview_and_download_param(app, tmp_path):
    from app.utils.file_upload import pdf_attachment_response, send_private

    with app.test_request_context("/doc.pdf"):
        r_in = pdf_attachment_response(b"%PDF-1.4\n", "card.pdf")
        assert r_in.headers["Content-Disposition"].startswith("inline;")

    with app.test_request_context("/doc.pdf?download=1"):
        r_dl = pdf_attachment_response(b"%PDF-1.4\n", "card.pdf")
        assert r_dl.headers["Content-Disposition"] == 'attachment; filename="card.pdf"'

    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "sample.pdf").write_bytes(b"%PDF-1.4\n")
    app.config["UPLOAD_FOLDER"] = str(tmp_path)

    with app.test_request_context("/documents/1/file"):
        f_in = send_private("docs", "sample.pdf", download_name="notes.pdf")
        assert f_in.headers["Content-Disposition"].startswith("inline;")
        f_in.close()

    with app.test_request_context("/documents/1/file?download=1"):
        f_dl = send_private("docs", "sample.pdf", download_name="notes.pdf")
        assert f_dl.headers["Content-Disposition"].startswith("attachment;")
        f_dl.close()


def test_sidebar_renders_categories_for_all_roles(client):
    import html as html_lib
    from conftest import login
    expected = {
        "owner": ("People & Admissions", "Academics", "Attendance & Leave", "Finance & Payroll", "Documents & Communication", "Website & Settings"),
        "branch_admin": ("People & Admissions", "Academics", "Attendance & Leave", "Finance & Payroll", "Documents & Communication"),
        "accountant": ("Finance & Payroll",),
        "teacher": ("Academics", "Attendance & Leave", "Finance & Payroll"),
        "student": ("My Learning", "Attendance & Leave", "Fees & Finance", "Portal & Notices"),
        "parent": ("Attendance & Leave", "Portal & Notices"),
    }
    for role, cats in expected.items():
        c = client.application.test_client()
        make_user(role, f"sb_{role}")
        r = c.post("/auth/login", data={"identifier": f"sb_{role}", "password": "Passw0rd!x"}, follow_redirects=True)
        assert r.status_code == 200
        body = html_lib.unescape(r.data.decode())
        for cat in cats:
            assert cat in body, f"{cat} missing for role {role}"
        if role != "owner":
            assert "Website & Settings" not in body


def test_owner_and_branch_dashboards_render_analytics_and_charts(client):
    import re
    from datetime import date
    from decimal import Decimal
    from app.models import AcademicSession, Enquiry, Expense, ExpenseCategory, FeeDue, Payment
    from app.utils.date_utils import local_now
    from test_batches import main_branch, mk_student

    branch = main_branch()
    stu = mk_student(branch, name="Ravi K")
    boss = make_user("owner", "dash_boss")
    ba = make_user("branch_admin", "dash_ba")
    today = local_now().date()
    sess_id = AcademicSession.query.first().id

    db.session.add(FeeDue(
        branch_id=branch.id, student_id=stu.id, session_id=sess_id, kind="custom", period_key="d1",
        label="Tuition", due_date=date(today.year, today.month, 1), amount=Decimal("5000"),
        discount=Decimal("0"), paid=Decimal("3000"), status="partial",
    ))
    db.session.add(Payment(
        receipt_no="REC-DASH-1", branch_id=branch.id, student_id=stu.id, session_id=sess_id,
        amount=Decimal("3000"), mode="upi", paid_on=today, received_by=boss.id, status="active",
    ))
    cat = ExpenseCategory(name="UtilitiesDash")
    db.session.add(cat)
    db.session.flush()
    db.session.add(Expense(
        branch_id=branch.id, category_id=cat.id, amount=Decimal("800"),
        expense_date=today, description="Power", mode="cash", created_by=boss.id, status="active",
    ))
    db.session.add(Enquiry(
        branch_id=branch.id, student_name="Aman", phone="9988776655", phone_key="9988776655", status="new",
    ))
    db.session.commit()

    oc = client.application.test_client()
    oc.post("/auth/login", data={"identifier": "dash_boss", "password": "Passw0rd!x"}, follow_redirects=False)
    o_html = oc.get("/owner/dashboard").data.decode()
    assert "₹3,000" in o_html and "₹800" in o_html and "charts.js" in o_html
    m_o = re.search(r'<script type="application/json" id="dash-charts">(.*?)</script>', o_html, re.S)
    assert m_o is not None
    o_payload = json.loads(m_o.group(1))
    assert sum(o_payload["finance"]["income"]) == 3000.0
    assert sum(o_payload["finance"]["expense"]) == 800.0
    assert o_payload["funnel"] == [1, 0, 0]

    bc = client.application.test_client()
    bc.post("/auth/login", data={"identifier": "dash_ba", "password": "Passw0rd!x"}, follow_redirects=False)
    b_html = bc.get("/branch-admin/dashboard").data.decode()
    assert "₹3,000" in b_html and "Today's lectures" in b_html and "charts.js" in b_html
    m_b = re.search(r'<script type="application/json" id="dash-charts">(.*?)</script>', b_html, re.S)
    assert m_b is not None
    b_payload = json.loads(m_b.group(1))
    assert b_payload["fees"][0] == 3000.0 and b_payload["fees"][1] + b_payload["fees"][2] == 2000.0

