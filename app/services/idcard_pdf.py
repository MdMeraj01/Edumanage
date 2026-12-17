"""ID card PDFs (reportlab). One card = 2 portrait pages (front, back) at CR80 lanyard size (54 x 85.6 mm).
A bulk sheet = A4 with 9 cards per page (3x3): all fronts, then matching mirrored backs for double-sided printing."""
import io
import math
import os
from flask import current_app
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from app.models import Institute
from app.utils.qr import public_url, draw_qr

CARD_W, CARD_H = 54 * mm, 85.6 * mm

THEMES = {
    "student": {
        "primary": colors.HexColor("#6b1d2f"),
        "dark": colors.HexColor("#4f1321"),
        "soft": colors.HexColor("#efe1de"),
        "tint": colors.HexColor("#e2c7c2"),
        "strip": colors.HexColor("#d87c74"),
        "badge_bg": colors.HexColor("#c92a2a"),
    },
    "teacher": {
        "primary": colors.HexColor("#1b365d"),
        "dark": colors.HexColor("#122643"),
        "soft": colors.HexColor("#e4ecf5"),
        "tint": colors.HexColor("#c6d5e8"),
        "strip": colors.HexColor("#4f7ab5"),
        "badge_bg": colors.HexColor("#1d4ed8"),
    },
    "staff": {
        "primary": colors.HexColor("#0f5954"),
        "dark": colors.HexColor("#093e3a"),
        "soft": colors.HexColor("#e2f1ef"),
        "tint": colors.HexColor("#bde0dc"),
        "strip": colors.HexColor("#2f8e86"),
        "badge_bg": colors.HexColor("#0f766e"),
    },
}

INK = colors.HexColor("#141b24")
GREY = colors.HexColor("#5b6472")
LIGHT = colors.HexColor("#d5dbe3")


def _t(text):
    """The built-in PDF fonts only know Latin letters; anything else would print as black boxes."""
    return (text or "").encode("latin-1", "replace").decode("latin-1")


def fit(c, text, font, size, width, min_size=4.6):
    text = _t(text)
    while size > min_size and stringWidth(text, font, size) > width:
        size -= 0.25
    return text, size


def wrap(text, font, size, width, max_lines):
    words, lines, cur = _t(text).split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if stringWidth(trial, font, size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(". ") + "..."
    return lines


def _logo_path(inst):
    if inst and inst.logo:
        from app.utils.file_upload import resolve_upload_path
        return resolve_upload_path("institute", inst.logo)
    return None


def _hex_path(c, cx, cy, rw, rh):
    """Pointed-top vertical hexagon path centered at (cx, cy)."""
    pts = [
        (cx, cy + rh),
        (cx + rw, cy + rh * 0.48),
        (cx + rw, cy - rh * 0.48),
        (cx, cy - rh),
        (cx - rw, cy - rh * 0.48),
        (cx - rw, cy + rh * 0.48),
    ]
    p = c.beginPath()
    p.moveTo(*pts[0])
    for pt in pts[1:]:
        p.lineTo(*pt)
    p.close()
    return p


def _draw_hex_photo(c, path, cx, cy, rw, rh, name, theme):
    x, y, w, h = cx - rw, cy - rh, rw * 2, rh * 2
    hp = _hex_path(c, cx, cy, rw, rh)
    c.saveState()
    c.clipPath(hp, stroke=0, fill=0)

    drew = False
    if path:
        try:
            from PIL import Image, ImageOps
            from reportlab.lib.utils import ImageReader
            with Image.open(path) as raw:
                im = ImageOps.exif_transpose(raw)
                if im.mode in ("RGBA", "LA", "P"):
                    rgba = im.convert("RGBA")
                    bg = Image.new("RGB", rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[3])
                    im = bg
                else:
                    im = im.convert("RGB")
                iw, ih = im.size
                want = w / h
                if iw / ih > want:
                    nw = max(1, int(ih * want))
                    im = im.crop(((iw - nw) // 2, 0, (iw - nw) // 2 + nw, ih))
                else:
                    nh = max(1, int(iw / want))
                    top = int((ih - nh) * 0.2)
                    im = im.crop((0, top, iw, top + nh))
                im.thumbnail((440, 520))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=90)
                buf.seek(0)
            c.drawImage(ImageReader(buf), x, y, w, h)
            drew = True
        except Exception:
            current_app.logger.warning("Failed to draw ID card photo from %s", path, exc_info=True)
            drew = False

    if not drew:
        c.setFillColor(theme["soft"])
        c.rect(x, y, w, h, stroke=0, fill=1)
        initials = "".join(p[0] for p in _t(name).split()[:2]).upper() or "?"
        c.setFillColor(theme["primary"])
        c.setFont("Helvetica-Bold", 17)
        c.drawCentredString(cx, cy - 5.5, initials)

    c.restoreState()
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(1.9)
    c.drawPath(_hex_path(c, cx, cy, rw, rh), stroke=1, fill=0)
    c.setLineWidth(1)


def _draw_scallop_badge(c, cx, cy, r_outer, top_lbl, main_val, theme):
    """Multi-point seal badge (e.g., GRADE / LKG or ROLE) matching the reference crest."""
    points = 32
    p = c.beginPath()
    for i in range(points):
        ang = (2 * math.pi * i) / points
        rad = r_outer if i % 2 == 0 else r_outer * 0.88
        px, py = cx + rad * math.cos(ang), cy + rad * math.sin(ang)
        if i == 0:
            p.moveTo(px, py)
        else:
            p.lineTo(px, py)
    p.close()
    c.setFillColor(theme["primary"])
    c.drawPath(p, stroke=0, fill=1)

    c.setFillColor(colors.white)
    c.circle(cx, cy, r_outer * 0.78, stroke=0, fill=1)
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(0.55)
    c.circle(cx, cy, r_outer * 0.70, stroke=1, fill=0)
    c.setLineWidth(1)

    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", 4.7)
    c.drawCentredString(cx, cy + 2.2 * mm, _t(top_lbl).upper())

    lines = wrap(main_val or "-", "Helvetica-Bold", 7.8, r_outer * 1.15, 2)
    c.setFillColor(INK)
    if len(lines) == 1:
        val, sz = fit(c, lines[0], "Helvetica-Bold", 8.5, r_outer * 1.2, 4.6)
        c.setFont("Helvetica-Bold", sz)
        c.drawCentredString(cx, cy - 2.3 * mm, val)
    else:
        y_line = cy - 0.5 * mm
        for ln in lines:
            val, sz = fit(c, ln, "Helvetica-Bold", 6.1, r_outer * 1.18, 4.3)
            c.setFont("Helvetica-Bold", sz)
            c.drawCentredString(cx, y_line, val)
            y_line -= 2.7 * mm


def draw_front(c, x, y, info, card, inst):
    theme = THEMES.get(info["kind"], THEMES["student"])
    c.saveState()

    # Rounded card clip so every geometric ribbon & band stays inside CR80 radius
    clip = c.beginPath()
    clip.roundRect(x, y, CARD_W, CARD_H, 2.5 * mm)
    c.clipPath(clip, stroke=0, fill=0)

    # Base white surface
    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    # Geometric diagonal background bands behind center centerpiece
    diag1 = c.beginPath()
    diag1.moveTo(x, y + 66 * mm)
    diag1.lineTo(x + CARD_W, y + 50 * mm)
    diag1.lineTo(x + CARD_W, y + 64 * mm)
    diag1.lineTo(x, y + 76 * mm)
    diag1.close()
    c.setFillColor(theme["soft"])
    c.drawPath(diag1, stroke=0, fill=1)

    diag2 = c.beginPath()
    diag2.moveTo(x, y + 36 * mm)
    diag2.lineTo(x + CARD_W, y + 48 * mm)
    diag2.lineTo(x + CARD_W, y + 53 * mm)
    diag2.lineTo(x, y + 44 * mm)
    diag2.close()
    c.setFillColor(theme["tint"])
    c.drawPath(diag2, stroke=0, fill=1)

    # Deep primary right-side sweep behind hexagon frame
    sweep = c.beginPath()
    sweep.moveTo(x + 28 * mm, y + CARD_H)
    sweep.lineTo(x + CARD_W, y + CARD_H)
    sweep.lineTo(x + CARD_W, y + 53 * mm)
    sweep.lineTo(x + 31 * mm, y + 59 * mm)
    sweep.close()
    c.setFillColor(theme["primary"])
    c.drawPath(sweep, stroke=0, fill=1)

    # Top header banner (full dark brand band with crisp white institute title & tagline)
    c.setFillColor(theme["primary"])
    c.rect(x, y + CARD_H - 13.5 * mm, CARD_W, 13.5 * mm, stroke=0, fill=1)
    # Subtle darker accent bar along the very top edge
    c.setFillColor(theme["dark"])
    c.rect(x, y + CARD_H - 1.8 * mm, CARD_W, 1.8 * mm, stroke=0, fill=1)

    inst_name = (inst.name if inst and inst.name else "EduManage Academy").upper()
    title_txt, title_sz = fit(c, inst_name, "Helvetica-Bold", 9.2, CARD_W - 5 * mm, 5.5)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", title_sz)
    c.drawCentredString(x + CARD_W / 2, y + CARD_H - 6.8 * mm, title_txt)

    sub_txt = (inst.tagline if inst and inst.tagline else info["branch"].name) or info["branch"].name
    sub_fit, sub_sz = fit(c, sub_txt, "Helvetica", 5.7, CARD_W - 6 * mm, 4.4)
    c.setFillColor(theme["soft"])
    c.setFont("Helvetica", sub_sz)
    c.drawCentredString(x + CARD_W / 2, y + CARD_H - 10.6 * mm, sub_fit)

    # Optional institute logo on upper-left above seal badge (or clean ID card pill)
    logo = _logo_path(inst)
    if logo:
        try:
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(logo), x + 9 * mm, y + 62.3 * mm, 9 * mm, 7.5 * mm,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            logo = None
    if not logo:
        c.setFillColor(theme["primary"])
        c.setFont("Helvetica-Bold", 5.5)
        c.drawCentredString(x + 13.5 * mm, y + 65.5 * mm, f"{info['role'].upper()} ID")
        c.setStrokeColor(theme["tint"])
        c.setLineWidth(0.7)
        c.line(x + 7 * mm, y + 64.2 * mm, x + 20 * mm, y + 64.2 * mm)
        c.setLineWidth(1)

    # Left: scalloped CLASS / ROLE seal badge
    badge_lbl = "GRADE" if info["kind"] == "student" else "ROLE"
    _draw_scallop_badge(c, x + 13.5 * mm, y + 52.8 * mm, 7.8 * mm, badge_lbl, info["line"], theme)

    # Right: Hexagonal portrait frame
    _draw_hex_photo(c, info["photo_path"], x + 37.8 * mm, y + 54.0 * mm, 10.4 * mm, 12.1 * mm, info["name"], theme)

    # Code pill neatly below seal/photo seam
    c.setFillColor(theme["soft"])
    c.roundRect(x + 31.3 * mm, y + 37.2 * mm, 17.5 * mm, 3.8 * mm, 1.8 * mm, stroke=0, fill=1)
    code_txt, code_sz = fit(c, f"ID: {info['code']}", "Helvetica-Bold", 5.3, 16 * mm, 4.2)
    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", code_sz)
    c.drawCentredString(x + 40.05 * mm, y + 38.4 * mm, code_txt)

    # Vertical left accent stripe beside text fields
    c.setFillColor(theme["strip"])
    c.roundRect(x + 5.2 * mm, y + 10.2 * mm, 1.15 * mm, 29.2 * mm, 0.55 * mm, stroke=0, fill=1)

    # Stacked clean details matching reference layout
    tx, tw = x + 8.3 * mm, CARD_W - 11.2 * mm
    ty = y + 37.6 * mm
    rows = [("Name:", info["name"])]
    if info["kind"] == "student" and info.get("father_name"):
        rows.append(("Father Name:", info["father_name"]))
    elif info["kind"] != "student":
        rows.append(("Branch:", info["branch"].name))
    if info["dob"]:
        rows.append(("Date of Birth:", info["dob"].strftime("%d/%m/%Y")))
    if info["phone"]:
        rows.append(("Mobile No.:", info["phone"]))
    elif info.get("blood_group"):
        rows.append(("Blood Group:", info["blood_group"]))

    step_y = 7.4 * mm if len(rows) <= 4 else 6.0 * mm
    for lbl, val in rows[:4]:
        c.setFillColor(GREY)
        c.setFont("Helvetica", 5.2)
        c.drawString(tx, ty, _t(lbl))
        vtxt, vsz = fit(c, val, "Helvetica-Bold", 7.4, tw, 4.8)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", vsz)
        c.drawString(tx, ty - 2.9 * mm, vtxt)
        ty -= step_y

    # Bottom full-width solid footer with branch address & phone
    c.setFillColor(theme["primary"])
    c.rect(x, y, CARD_W, 7.2 * mm, stroke=0, fill=1)
    branch = info["branch"]
    addr_parts = [p for p in [branch.address, branch.city] if p]
    addr_line = ", ".join(addr_parts) if addr_parts else branch.name
    contact = branch.phone or (inst.phone if inst else None)
    footer_l1, f1_sz = fit(c, addr_line, "Helvetica", 5.0, CARD_W - 5 * mm, 4.0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica", f1_sz)
    c.drawCentredString(x + CARD_W / 2, y + 4.1 * mm, footer_l1)
    line2 = f"Contact: {contact}" if contact else f"Valid till {card.valid_until.strftime('%d %b %Y')}"
    footer_l2, f2_sz = fit(c, line2, "Helvetica-Bold", 5.0, CARD_W - 5 * mm, 4.0)
    c.setFont("Helvetica-Bold", f2_sz)
    c.drawCentredString(x + CARD_W / 2, y + 1.5 * mm, footer_l2)

    c.restoreState()
    c.setStrokeColor(LIGHT)
    c.setLineWidth(0.75)
    c.roundRect(x, y, CARD_W, CARD_H, 2.5 * mm, stroke=1, fill=0)
    c.setLineWidth(1)


def draw_back(c, x, y, info, card, inst):
    theme = THEMES.get(info["kind"], THEMES["student"])
    branch = info["branch"]
    c.saveState()

    clip = c.beginPath()
    clip.roundRect(x, y, CARD_W, CARD_H, 2.5 * mm)
    c.clipPath(clip, stroke=0, fill=0)

    c.setFillColor(colors.white)
    c.rect(x, y, CARD_W, CARD_H, stroke=0, fill=1)

    # Top header bar
    c.setFillColor(theme["primary"])
    c.rect(x, y + CARD_H - 6.5 * mm, CARD_W, 6.5 * mm, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 5.6)
    c.drawString(x + 3.5 * mm, y + CARD_H - 4.3 * mm, f"CARD: {_t(card.card_no)}")
    c.drawRightString(x + CARD_W - 3.5 * mm, y + CARD_H - 4.3 * mm, info["role"].upper())

    # Soft return-to strip
    c.setFillColor(theme["soft"])
    c.rect(x, y + CARD_H - 22.5 * mm, CARD_W, 16 * mm, stroke=0, fill=1)
    ty = y + CARD_H - 10.2 * mm
    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", 5.0)
    c.drawCentredString(x + CARD_W / 2, ty, "IF FOUND, PLEASE RETURN TO")
    ty -= 3.4 * mm
    iname, isz = fit(c, inst.name if inst else "Institute", "Helvetica-Bold", 7.4, CARD_W - 6 * mm)
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", isz)
    c.drawCentredString(x + CARD_W / 2, ty, iname)
    ty -= 3.1 * mm
    address = ", ".join(p for p in [branch.name, branch.address, branch.city, branch.pincode] if p)
    c.setFillColor(GREY)
    c.setFont("Helvetica", 5.0)
    for ln in wrap(address, "Helvetica", 5.0, CARD_W - 9 * mm, 2):
        ln_fit, lsz = fit(c, ln, "Helvetica", 5.0, CARD_W - 8 * mm, 4.0)
        c.setFont("Helvetica", lsz)
        c.drawCentredString(x + CARD_W / 2, ty, ln_fit)
        ty -= 2.6 * mm

    # Centered QR card verification box
    qr_size = 21 * mm
    qx, qy = x + (CARD_W - qr_size) / 2, y + 36.5 * mm
    c.setFillColor(colors.white)
    c.setStrokeColor(theme["tint"])
    c.roundRect(qx - 2 * mm, qy - 4.2 * mm, qr_size + 4 * mm, qr_size + 6.2 * mm, 2 * mm, stroke=1, fill=1)
    draw_qr(c, public_url("verify.id_card", token=card.token), qx, qy, qr_size)
    c.setFillColor(GREY)
    c.setFont("Helvetica", 4.7)
    c.drawCentredString(x + CARD_W / 2, qy - 2.6 * mm, "Scan QR to verify authenticity")

    # Emergency / validity details below QR
    dy = y + 27.5 * mm
    meta = [
        ("Valid Till", card.valid_until.strftime("%d %b %Y")),
        ("Blood Group", info.get("blood_group") or "—"),
    ]
    phone = branch.phone or (inst.phone if inst else None)
    if phone:
        meta.append(("Helpline", phone))
    for k, v in meta:
        c.setFillColor(GREY)
        c.setFont("Helvetica", 5.1)
        c.drawString(x + 6 * mm, dy, _t(k))
        vtxt, vsz = fit(c, v, "Helvetica-Bold", 5.6, CARD_W - 25 * mm, 4.4)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", vsz)
        c.drawRightString(x + CARD_W - 6 * mm, dy, vtxt)
        dy -= 3.7 * mm

    # Signatory line & non-transferable note
    c.setStrokeColor(GREY)
    c.setLineWidth(0.6)
    c.line(x + 15 * mm, y + 10.5 * mm, x + CARD_W - 15 * mm, y + 10.5 * mm)
    c.setLineWidth(1)
    c.setFillColor(GREY)
    c.setFont("Helvetica", 4.8)
    c.drawCentredString(x + CARD_W / 2, y + 7.9 * mm, "Authorised Signatory")
    c.setFont("Helvetica", 4.3)
    c.drawCentredString(x + CARD_W / 2, y + 4.3 * mm, "This card belongs to the institute and is non-transferable.")

    c.setFillColor(theme["primary"])
    c.rect(x, y, CARD_W, 2.6 * mm, stroke=0, fill=1)

    c.restoreState()
    c.setStrokeColor(LIGHT)
    c.setLineWidth(0.75)
    c.roundRect(x, y, CARD_W, CARD_H, 2.5 * mm, stroke=1, fill=0)
    c.setLineWidth(1)


def build_id_cards_pdf(items, sheet=False):
    """items = [(info, card), ...]. Returns PDF bytes."""
    inst = Institute.query.first()
    buf = io.BytesIO()
    if not sheet:
        c = canvas.Canvas(buf, pagesize=(CARD_W, CARD_H))
        c.setTitle("ID card")
        for info, card in items:
            draw_front(c, 0, 0, info, card, inst)
            c.showPage()
            draw_back(c, 0, 0, info, card, inst)
            c.showPage()
        c.save()
        return buf.getvalue()

    from reportlab.lib.pagesizes import A4
    page_w, page_h = A4
    cols, rows_n, gap_x, gap_y = 3, 3, 7 * mm, 5 * mm
    x0 = (page_w - (cols * CARD_W + (cols - 1) * gap_x)) / 2
    y_top = page_h - (page_h - (rows_n * CARD_H + (rows_n - 1) * gap_y)) / 2
    per_page = cols * rows_n
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("ID cards")
    for start in range(0, len(items), per_page):
        chunk = items[start:start + per_page]
        for side in ("front", "back"):
            for i, (info, card) in enumerate(chunk):
                row, col = divmod(i, cols)
                if side == "back":
                    col = cols - 1 - col                        # mirror so double-sided printing matches
                x = x0 + col * (CARD_W + gap_x)
                y = y_top - (row + 1) * CARD_H - row * gap_y
                (draw_front if side == "front" else draw_back)(c, x, y, info, card, inst)
            c.showPage()
    c.save()
    return buf.getvalue()
