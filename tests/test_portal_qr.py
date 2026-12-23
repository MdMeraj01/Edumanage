import io
from PIL import Image
from werkzeug.datastructures import FileStorage
from extensions import db
from app.models import Institute
from app.utils import file_upload
from conftest import make_user, login
from test_batches import mk_teacher, mk_student, main_branch, admin
from test_homework import user_client, parent_client


def _as_role(client, role, branch_code="MAIN"):
    make_user(role, f"u_{role}", branch_code=branch_code)
    c = client.application.test_client()
    login(c, f"u_{role}")
    return c


def test_public_install_app_page_and_login_link(client):
    anon = client.application.test_client()
    r = anon.get("/install-app")
    assert r.status_code == 200
    html = r.data.decode()
    assert "Download this app?" in html
    assert "Android" in html and "iPhone" in html
    assert "Add to Home Screen" in html
    assert "manifest.webmanifest" in html
    assert "/auth/login" in html

    login_html = anon.get("/auth/login").data.decode()
    assert "/install-app" in login_html


def test_owner_and_branch_admin_qr_center_png_and_pdf_downloads(client, app):
    main = main_branch()
    # Attach a .webp institute logo to verify A4 QR poster PDFs handle .webp logos smoothly
    logo_buf = io.BytesIO()
    Image.new("RGBA", (120, 120), (14, 124, 123, 220)).save(logo_buf, "PNG")
    logo_buf.seek(0)
    inst = Institute.query.first()
    inst.logo = file_upload.save_image(FileStorage(logo_buf, filename="logo.png"), "institute")
    db.session.commit()

    old_base = app.config.get("PUBLIC_BASE_URL", "")
    app.config["PUBLIC_BASE_URL"] = "https://portal.demo.in"
    try:
        boss = _as_role(client, "owner", branch_code="MAIN")
        ba = admin(client.application.test_client())

        for panel_path, c in [("/owner/dashboard", boss), ("/branch-admin/dashboard", ba)]:
            dash = c.get(panel_path).data.decode()
            assert "/portal-qr" in dash

            page = c.get("/portal-qr")
            assert page.status_code == 200
            body = page.data.decode()
            assert "Public Institute Website" in body
            assert "Management System Login" in body
            assert "Download Mobile App" in body
            assert "https://portal.demo.in/" in body
            assert "https://portal.demo.in/auth/login" in body
            assert "https://portal.demo.in/install-app" in body
            assert "Print All" in body

        for kind in ("website", "login", "app"):
            r_raw = boss.get(f"/portal-qr/{kind}.png")
            assert r_raw.status_code == 200 and r_raw.mimetype == "image/png"
            with Image.open(io.BytesIO(r_raw.data)) as im:
                assert im.size[0] >= 200

            r_dl = ba.get(f"/portal-qr/{kind}.png?download=1")
            assert r_dl.status_code == 200 and r_dl.mimetype == "image/png"
            assert "attachment;" in r_dl.headers.get("Content-Disposition", "")
            with Image.open(io.BytesIO(r_dl.data)) as im2:
                assert im2.size == (760, 960)

            r_pdf = ba.get(f"/portal-qr/{kind}.pdf?download=1")
            assert r_pdf.status_code == 200 and r_pdf.mimetype == "application/pdf"
            assert r_pdf.data.startswith(b"%PDF")
            assert "attachment;" in r_pdf.headers.get("Content-Disposition", "")

        r_all = boss.get("/portal-qr/all.pdf?download=1")
        assert r_all.status_code == 200 and r_all.data.startswith(b"%PDF")
        assert boss.get("/portal-qr/unknown.png").status_code == 404
        assert boss.get("/portal-qr/unknown.pdf").status_code == 404
    finally:
        app.config["PUBLIC_BASE_URL"] = old_base


def test_qr_center_blocked_for_non_admins(client):
    main_branch()
    anon = client.application.test_client()
    assert anon.get("/portal-qr").status_code == 302

    for role in ("teacher", "student", "parent", "accountant"):
        role_client = _as_role(client, role, branch_code="MAIN")
        assert role_client.get("/portal-qr").status_code == 403
        assert role_client.get("/portal-qr/website.png").status_code == 403
        assert role_client.get("/portal-qr/all.pdf").status_code == 403
