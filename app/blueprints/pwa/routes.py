"""Makes the website installable on phones: manifest, service worker, offline page and app icons."""
import hashlib
import io
import json
import os
import re
import textwrap
from functools import lru_cache
from flask import Blueprint, Response, current_app, render_template, request, abort, url_for
from app.models import Institute, InstituteSetting, OWNER, BRANCH_ADMIN
from app.utils.decorators import role_required
from app.utils.file_upload import pdf_attachment_response
from app.utils.qr import public_url, build_qr_png, build_qr_poster_pdf

bp = Blueprint("pwa", __name__)
TEAL = (14, 124, 123, 255)
ICON_SIZES = {48, 72, 96, 128, 144, 152, 180, 192, 384, 512}


def _institute():
    inst = Institute.query.first()
    return (inst.name if inst else "EduManage"), (inst.logo if inst else None)


def _share_meta():
    inst = Institute.query.first()
    name = inst.name if inst and inst.name else "EduManage"
    logo = inst.logo if inst else None
    rows = {r.key[5:]: (r.value or "") for r in InstituteSetting.query.filter(
        InstituteSetting.key.in_(("site.hero_subtitle", "site.meta_description", "site.primary_color"))).all()}
    tagline = (rows.get("hero_subtitle") or rows.get("meta_description") or (inst.tagline if inst else "")
               or "Admissions, courses, attendance, fees, results & live student-parent portal.")
    color = rows.get("primary_color", "#0e7c7b")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color or ""):
        color = "#0e7c7b"
    return name, logo, tagline.strip(), color


def _short(name):
    return name if len(name) <= 12 else (name.split()[0] if len(name.split()[0]) <= 12 else name[:12])


@bp.route("/manifest.webmanifest")
def manifest():
    name, _ = _institute()
    icon = lambda n, purpose, size: {"src": url_for("pwa.icon", name=n), "sizes": f"{size}x{size}", "type": "image/png",
                                      "purpose": purpose}
    data = {
        "id": "/", "name": name, "short_name": _short(name),
        "description": f"{name}: classes, fees, homework, results and notices.",
        "start_url": "/?source=pwa", "scope": "/", "display": "standalone", "orientation": "portrait",
        "background_color": "#f1f4f8", "theme_color": "#0e7c7b", "lang": "en",
        "icons": [icon("192.png", "any", 192), icon("512.png", "any", 512),
                  icon("maskable-192.png", "maskable", 192), icon("maskable-512.png", "maskable", 512)],
        "shortcuts": [{"name": "Notifications", "short_name": "Alerts", "url": "/notifications/",
                       "icons": [icon("96.png", "any", 96)]}],
    }
    resp = Response(json.dumps(data), mimetype="application/manifest+json")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.route("/sw.js")
def service_worker():
    path = os.path.join(current_app.static_folder, "sw.js")
    with open(path, encoding="utf-8") as fh:
        resp = Response(fh.read(), mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.route("/offline")
def offline():
    return render_template("pwa/offline.html")


# ---------------------------------------------------------------- icons
def _font(size):
    from PIL import ImageFont
    for path in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "C:/Windows/Fonts/arialbd.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _initials(name):
    words = [w for w in re.split(r"\s+", name.strip()) if w and w[0].isalnum()]
    return ("".join(w[0] for w in words[:2]) or "E").upper()


@lru_cache(maxsize=48)
def _render(name, logo_path, logo_stamp, size, maskable, badge):
    from PIL import Image, ImageDraw
    S = size * 3                                              # draw big, shrink for smooth edges
    if badge:                                                 # small white shape for the Android status bar
        mask = Image.new("L", (S, S), 0)
        d = ImageDraw.Draw(mask)
        d.ellipse((S * .06, S * .06, S * .94, S * .94), fill=255)
        font = _font(int(S * .52))
        letter = _initials(name)[:1]
        box = d.textbbox((0, 0), letter, font=font)
        d.text(((S - (box[2] - box[0])) / 2 - box[0], (S - (box[3] - box[1])) / 2 - box[1]), letter, font=font, fill=0)
        img = Image.new("RGBA", (S, S), (255, 255, 255, 0))
        img.putalpha(mask)
    else:
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if maskable:
            d.rectangle((0, 0, S, S), fill=TEAL)                # the phone cuts its own shape out of this
        else:
            d.rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * .22), fill=TEAL)
        inner = int(S * (.56 if maskable else .64))
        placed = False
        if logo_path and os.path.exists(logo_path):
            try:
                logo = Image.open(logo_path).convert("RGBA")
                tile = Image.new("RGBA", (inner, inner), (255, 255, 255, 255))
                logo.thumbnail((int(inner * .82), int(inner * .82)))
                tile.alpha_composite(logo, ((inner - logo.width) // 2, (inner - logo.height) // 2))
                round_mask = Image.new("L", (inner, inner), 0)
                ImageDraw.Draw(round_mask).rounded_rectangle((0, 0, inner - 1, inner - 1), radius=int(inner * .2), fill=255)
                img.paste(tile, ((S - inner) // 2, (S - inner) // 2), round_mask)
                placed = True
            except Exception:
                placed = False
        if not placed:
            text = _initials(name)
            font = _font(int(inner * (.62 if len(text) == 1 else .5)))
            box = d.textbbox((0, 0), text, font=font)
            d.text(((S - (box[2] - box[0])) / 2 - box[0], (S - (box[3] - box[1])) / 2 - box[1]), text, font=font,
                   fill=(255, 255, 255, 255))
    out = io.BytesIO()
    img.resize((size, size), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


@bp.route("/pwa/icon/<name>")
def icon(name):
    badge = name == "badge.png"
    m = re.fullmatch(r"(maskable-)?(\d{2,3})\.png", name)
    if not badge and not m:
        abort(404)
    size = 96 if badge else int(m.group(2))
    if size not in ICON_SIZES:
        abort(404)
    inst_name, logo = _institute()
    from app.utils.file_upload import resolve_upload_path
    logo_path = resolve_upload_path("institute", logo) if logo else None
    stamp = int(os.path.getmtime(logo_path)) if logo_path and os.path.exists(logo_path) else 0
    data = _render(inst_name, logo_path, stamp, size, bool(m and m.group(1)), badge)
    resp = Response(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    resp.set_etag(hashlib.md5(data).hexdigest())
    return resp.make_conditional(request)


@lru_cache(maxsize=8)
def _render_share_card(name, logo_path, logo_stamp, tagline, primary_hex):
    from PIL import Image, ImageDraw
    W, H = 1200, 630
    pr = int(primary_hex[1:3], 16)
    pg = int(primary_hex[3:5], 16)
    pb = int(primary_hex[5:7], 16)

    # Rich dark navy-to-brand-primary horizontal gradient
    img = Image.new("RGBA", (W, H), (14, 24, 42, 255))
    d = ImageDraw.Draw(img)
    for x in range(0, W, 4):
        t = x / W
        c = (int(14 + (pr - 14) * t * 0.72), int(24 + (pg - 24) * t * 0.72), int(42 + (pb - 42) * t * 0.72), 255)
        d.rectangle((x, 0, x + 4, H), fill=c)

    # Soft decorative glow accents
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((860, -140, 1340, 340), fill=(255, 255, 255, 22))
    gd.ellipse((-110, 360, 330, 800), fill=(pr, pg, pb, 48))
    img = Image.alpha_composite(img, glow)
    d = ImageDraw.Draw(img)

    # Top accent strip
    d.rectangle((0, 0, W, 10), fill=(pr, pg, pb, 255))

    # Left rounded white badge holding the institute/system logo
    card_x, card_y, card_s = 78, 155, 320
    d.rounded_rectangle((card_x, card_y, card_x + card_s, card_y + card_s), radius=46, fill=(255, 255, 255, 255))
    placed = False
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo.thumbnail((256, 256), Image.LANCZOS)
            img.alpha_composite(logo, (card_x + (card_s - logo.width) // 2, card_y + (card_s - logo.height) // 2))
            placed = True
        except Exception:
            placed = False
    if not placed:
        d.rounded_rectangle((card_x + 28, card_y + 28, card_x + card_s - 28, card_y + card_s - 28),
                            radius=36, fill=(pr, pg, pb, 255))
        init = _initials(name)
        f_init = _font(120 if len(init) == 1 else 96)
        box = d.textbbox((0, 0), init, font=f_init)
        d.text((card_x + (card_s - (box[2] - box[0])) / 2 - box[0],
                card_y + (card_s - (box[3] - box[1])) / 2 - box[1]),
               init, font=f_init, fill=(255, 255, 255, 255))

    # Right side text block
    rx = 456
    f_pill = _font(22)
    pill_txt = "SMART CAMPUS & MANAGEMENT PORTAL"
    pbox = d.textbbox((0, 0), pill_txt, font=f_pill)
    pw = (pbox[2] - pbox[0]) + 34
    d.rounded_rectangle((rx, 138, rx + pw, 182), radius=22, fill=(255, 255, 255, 36))
    d.text((rx + 17, 146), pill_txt, font=f_pill, fill=(214, 245, 242, 255))

    f_title = _font(56)
    title_lines = textwrap.wrap(name, width=19)[:2]
    ty = 205
    for line in title_lines:
        d.text((rx, ty), line, font=f_title, fill=(255, 255, 255, 255))
        ty += 66

    f_sub = _font(28)
    sub_lines = textwrap.wrap(tagline, width=42)[:3]
    sy = ty + 14
    for line in sub_lines:
        d.text((rx, sy), line, font=f_sub, fill=(208, 224, 242, 255))
        sy += 38

    f_chip = _font(22)
    d.text((rx, 505), "Admissions  |  Attendance  |  Fees  |  Results  |  Parent Portal",
           font=f_chip, fill=(148, 226, 218, 255))

    out = io.BytesIO()
    img.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


@bp.route("/share-card.png")
def share_card():
    """Branded 1200x630 Open Graph preview card featuring the institute logo and summary text."""
    name, logo, tagline, color = _share_meta()
    from app.utils.file_upload import resolve_upload_path
    logo_path = resolve_upload_path("institute", logo) if logo else None
    stamp = int(os.path.getmtime(logo_path)) if logo_path and os.path.exists(logo_path) else 0
    data = _render_share_card(name, logo_path, stamp, tagline, color)
    resp = Response(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=3600"
    resp.set_etag(hashlib.md5(data).hexdigest())
    return resp.make_conditional(request)


# ---------------------------------------------------------------- public install & Owner/Branch Admin QR Center
def _portal_qr_cards():
    return [
        {
            "key": "website",
            "badge": "Public Website",
            "icon": "bi-globe2",
            "title": "Public Institute Website",
            "subtitle": "Courses, admissions enquiry, faculty, results & gallery",
            "scan_hint": "Scan to visit our official website",
            "extra_note": "Share on brochures, banners, WhatsApp & notice boards.",
            "url": public_url("home"),
            "filename": "website-qr",
        },
        {
            "key": "login",
            "badge": "Management System",
            "icon": "bi-shield-lock",
            "title": "Management System Login",
            "subtitle": "Direct sign-in for students, parents, teachers, staff & admins",
            "scan_hint": "Scan to sign in to the management portal",
            "extra_note": "Works for Owner, Branch Admin, Teacher, Staff, Student & Parent.",
            "url": public_url("auth.login"),
            "filename": "management-login-qr",
        },
        {
            "key": "app",
            "badge": "Android & iPhone App",
            "icon": "bi-phone",
            "title": "Download Mobile App",
            "subtitle": "Shows 'Download this app' prompt on Android & iPhone",
            "scan_hint": "Scan to download & install the app (Android / iPhone)",
            "extra_note": "Android: tap Download App · iPhone Safari: Share -> Add to Home Screen",
            "url": public_url("pwa.install_app"),
            "filename": "download-app-qr",
        },
    ]


@bp.route("/install-app")
def install_app():
    """Public landing page when scanning the App Download QR (prompts Android & iPhone install)."""
    name, logo, tagline, color = _share_meta()
    return render_template(
        "pwa/install_app.html",
        inst_name=name,
        inst_logo=logo,
        inst_tagline=tagline,
        primary_color=color,
    )


@bp.route("/portal-qr")
@role_required(OWNER, BRANCH_ADMIN)
def qr_center():
    """Owner & Branch Admin QR Center for Public Website, Management Login & App Download."""
    cards = _portal_qr_cards()
    return render_template("pwa/qr_center.html", cards=cards)


@bp.route("/portal-qr/<kind>.png")
@role_required(OWNER, BRANCH_ADMIN)
def qr_png(kind):
    card = next((c for c in _portal_qr_cards() if c["key"] == kind), None)
    if not card:
        abort(404)
    download = request.args.get("download") == "1"
    inst_name, _ = _institute()
    data = build_qr_png(
        card["url"],
        title=card["title"],
        subtitle=card["scan_hint"],
        institute_name=inst_name,
        branded=download,
    )
    headers = {"Cache-Control": "no-store"}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{card["filename"]}.png"'
    return Response(data, mimetype="image/png", headers=headers)


@bp.route("/portal-qr/<kind>.pdf")
@role_required(OWNER, BRANCH_ADMIN)
def qr_pdf(kind):
    all_cards = _portal_qr_cards()
    if kind == "all":
        selected = all_cards
        out_name = "portal-qr-posters.pdf"
    else:
        match = next((c for c in all_cards if c["key"] == kind), None)
        if not match:
            abort(404)
        selected = [match]
        out_name = f"{match['filename']}.pdf"
    inst = Institute.query.first()
    pdf_bytes = build_qr_poster_pdf(selected, inst=inst)
    return pdf_attachment_response(pdf_bytes, out_name)
