"""Certificate PDFs (reportlab):
- `bonafide` preserves the classic teal layout unchanged.
- `character`, `completion`, `transfer`, and `achievement` each use tailored, print-grade A4 landscape designs
  with distinct institutional palettes, ornamental framing, seals, structured summary blocks, and QR verification.
"""
import io
import math
from datetime import date
from flask import current_app
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph
from xml.sax.saxutils import escape
from app.models import Institute
from app.services.certificate_service import certificate_text, type_label
from app.utils.file_upload import resolve_upload_path
from app.utils.qr import public_url, draw_qr

INK = colors.HexColor("#0f4c5c")
TEXT_DARK = colors.HexColor("#17202a")
TEXT_MUTED = colors.HexColor("#52606d")
LINE_LIGHT = colors.HexColor("#d6dde4")

CERT_THEMES = {
    "character": {
        "primary": colors.HexColor("#114b3e"),
        "secondary": colors.HexColor("#1b6b59"),
        "accent": colors.HexColor("#b08938"),
        "tint": colors.HexColor("#eef6f3"),
        "paper": colors.white,
    },
    "completion": {
        "primary": colors.HexColor("#152c5b"),
        "secondary": colors.HexColor("#264b8c"),
        "accent": colors.HexColor("#c5922c"),
        "tint": colors.HexColor("#f0f4fa"),
        "paper": colors.white,
    },
    "transfer": {
        "primary": colors.HexColor("#5c1626"),
        "secondary": colors.HexColor("#7a2237"),
        "accent": colors.HexColor("#9a6e2f"),
        "tint": colors.HexColor("#faf2f3"),
        "paper": colors.white,
    },
    "achievement": {
        "primary": colors.HexColor("#1e1b4b"),
        "secondary": colors.HexColor("#3730a3"),
        "accent": colors.HexColor("#c6932b"),
        "tint": colors.HexColor("#fef9ec"),
        "paper": colors.HexColor("#fffdf7"),
    },
}


def _p(text):
    """Plain text the built-in PDF fonts can draw (anything non-Latin becomes ?)."""
    return (text or "").encode("latin-1", "replace").decode("latin-1")


def _t(text):
    """Same, escaped for Paragraph markup."""
    return escape(_p(text))


def _fit(text, font, size, max_w, min_size=6.5):
    text = _p(text)
    while size > min_size and stringWidth(text, font, size) > max_w:
        size -= 0.3
    return text, size


def _fmt_date(val):
    if not val:
        return "—"
    if isinstance(val, str):
        val = date.fromisoformat(val)
    return val.strftime("%d %b %Y")


def _logo_path(inst):
    if inst and inst.logo:
        return resolve_upload_path("institute", inst.logo)
    return None


def _draw_cancelled(c, W, H, status):
    if status != "cancelled":
        return
    c.saveState()
    c.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.22))
    c.setFont("Helvetica-Bold", 90)
    c.translate(W / 2, H / 2)
    c.rotate(28)
    c.drawCentredString(0, -30, "CANCELLED")
    c.restoreState()


def _draw_bonafide(c, W, H, cert, inst, branch, title, paragraphs):
    """Classic bonafide certificate design (preserved unchanged)."""
    c.setStrokeColor(INK)
    c.setLineWidth(2.2)
    c.rect(9 * mm, 9 * mm, W - 18 * mm, H - 18 * mm)
    c.setLineWidth(0.6)
    c.rect(12.5 * mm, 12.5 * mm, W - 25 * mm, H - 25 * mm)

    top = H - 20 * mm
    path = _logo_path(inst)
    if path:
        try:
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(path), W / 2 - 9 * mm, top - 16 * mm, 18 * mm, 18 * mm,
                        preserveAspectRatio=True, mask="auto")
            top -= 19 * mm
        except Exception:
            pass
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 21)
    c.drawCentredString(W / 2, top - 6 * mm, _p(inst.name) if inst else "Institute")
    c.setFillColor(colors.HexColor("#555555"))
    c.setFont("Helvetica", 9.5)
    line = ", ".join(p for p in [branch.name, branch.address, branch.city] if p)
    c.drawCentredString(W / 2, top - 12 * mm, _p(line)[:120])
    c.setStrokeColor(colors.HexColor("#c9d3d8"))
    c.setLineWidth(0.5)
    c.line(40 * mm, top - 16 * mm, W - 40 * mm, top - 16 * mm)

    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 25)
    c.drawCentredString(W / 2, top - 30 * mm, title)
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 9.5)
    c.drawString(24 * mm, top - 41 * mm, f"Certificate no.: {cert.certificate_no}")
    c.drawRightString(W - 24 * mm, top - 41 * mm, f"Date: {cert.issue_date.strftime('%d %B %Y')}")

    style = ParagraphStyle("body", fontName="Helvetica", fontSize=13, leading=22, alignment=TA_JUSTIFY,
                           spaceAfter=7)
    y = top - 50 * mm
    for text in paragraphs:
        p = Paragraph(_t(text), style)
        _, h = p.wrap(W - 56 * mm, H)
        p.drawOn(c, 28 * mm, y - h)
        y -= h + 7

    base = 20 * mm
    qr = 24 * mm
    draw_qr(c, public_url("verify.certificate", token=cert.token), W / 2 - qr / 2, base + 4 * mm, qr)
    c.setFont("Helvetica", 7)
    c.setFillColor(colors.HexColor("#555555"))
    c.drawCentredString(W / 2, base, "Scan to verify this certificate")
    c.setStrokeColor(colors.black)
    c.setLineWidth(0.6)
    c.line(W - 90 * mm, base + 10 * mm, W - 28 * mm, base + 10 * mm)
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 9.5)
    c.drawCentredString(W - 59 * mm, base + 5 * mm, "Authorised signatory")
    c.line(28 * mm, base + 10 * mm, 90 * mm, base + 10 * mm)
    c.drawCentredString(59 * mm, base + 5 * mm, "Date and place")


def _draw_ornate_frame(c, W, H, theme, m_outer=8 * mm, m_inner=11.5 * mm):
    c.setFillColor(theme["paper"])
    c.rect(0, 0, W, H, stroke=0, fill=1)

    # Outer thick frame & inner accent frame
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(2.4)
    c.rect(m_outer, m_outer, W - 2 * m_outer, H - 2 * m_outer, stroke=1, fill=0)

    c.setStrokeColor(theme["accent"])
    c.setLineWidth(0.9)
    c.rect(m_inner, m_inner, W - 2 * m_inner, H - 2 * m_inner, stroke=1, fill=0)

    # Corner L-brackets + accent square nodes
    arm = 8 * mm
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(1.8)
    corners = [
        (m_inner, m_inner, 1, 1),
        (W - m_inner, m_inner, -1, 1),
        (m_inner, H - m_inner, 1, -1),
        (W - m_inner, H - m_inner, -1, -1),
    ]
    for cx, cy, sx, sy in corners:
        c.line(cx, cy + sy * arm, cx, cy)
        c.line(cx, cy, cx + sx * arm, cy)
        c.setFillColor(theme["accent"])
        c.circle(cx + sx * 2.3 * mm, cy + sy * 2.3 * mm, 1.35 * mm, stroke=0, fill=1)
    c.setLineWidth(1)


def _draw_seal(c, cx, cy, r, top_word, center_word, bottom_word, theme, ribbon=False):
    c.saveState()
    if ribbon:
        for dx in (-4.5 * mm, 4.5 * mm):
            p = c.beginPath()
            p.moveTo(cx + dx - 3 * mm, cy - r * 0.55)
            p.lineTo(cx + dx + 3 * mm, cy - r * 0.55)
            p.lineTo(cx + dx + 3.4 * mm, cy - r * 1.55)
            p.lineTo(cx + dx, cy - r * 1.25)
            p.lineTo(cx + dx - 3.4 * mm, cy - r * 1.55)
            p.close()
            c.setFillColor(theme["primary"])
            c.drawPath(p, stroke=0, fill=1)

    pts = 36
    p = c.beginPath()
    for i in range(pts):
        ang = (2 * math.pi * i) / pts
        rad = r if i % 2 == 0 else r * 0.88
        px, py = cx + rad * math.cos(ang), cy + rad * math.sin(ang)
        p.moveTo(px, py) if i == 0 else p.lineTo(px, py)
    p.close()
    c.setFillColor(theme["accent"])
    c.drawPath(p, stroke=0, fill=1)

    c.setFillColor(colors.white)
    c.circle(cx, cy, r * 0.74, stroke=0, fill=1)
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(0.8)
    c.circle(cx, cy, r * 0.66, stroke=1, fill=0)

    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", 5.0)
    c.drawCentredString(cx, cy + r * 0.28, _p(top_word).upper())
    c.setFont("Times-Bold", 8.8)
    c.drawCentredString(cx, cy - 1.4 * mm, _p(center_word).upper()[:10])
    c.setFillColor(theme["accent"])
    c.setFont("Helvetica-Bold", 4.6)
    c.drawCentredString(cx, cy - r * 0.40, _p(bottom_word).upper())
    c.restoreState()


def _draw_qr_and_signatures(c, W, cert, theme, left_label="Date & Place", right_label="Authorised Signatory",
                            center_x=None, sig_y=19 * mm, qr_size=20 * mm):
    cx = center_x if center_x is not None else W / 2
    box_pad = 1.8 * mm
    c.setFillColor(colors.white)
    c.setStrokeColor(LINE_LIGHT)
    c.setLineWidth(0.6)
    c.roundRect(cx - qr_size / 2 - box_pad, sig_y + 3 * mm - box_pad,
                qr_size + 2 * box_pad, qr_size + 2 * box_pad, 1.5 * mm, stroke=1, fill=1)
    draw_qr(c, public_url("verify.certificate", token=cert.token), cx - qr_size / 2, sig_y + 3 * mm, qr_size)
    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(cx, sig_y - 1.5 * mm, "Scan QR to verify authenticity")

    # Left & Right signature lines
    lx1, lx2 = (26 * mm if center_x is None else 36 * mm), cx - qr_size / 2 - 14 * mm
    rx1, rx2 = cx + qr_size / 2 + 14 * mm, W - 26 * mm
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(0.75)
    c.line(lx1, sig_y + 9 * mm, lx2, sig_y + 9 * mm)
    c.line(rx1, sig_y + 9 * mm, rx2, sig_y + 9 * mm)

    c.setFillColor(TEXT_DARK)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString((lx1 + lx2) / 2, sig_y + 4.3 * mm, _p(left_label))
    c.drawCentredString((rx1 + rx2) / 2, sig_y + 4.3 * mm, _p(right_label))
    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica", 7.2)
    c.drawCentredString((lx1 + lx2) / 2, sig_y + 1.0 * mm, _p(cert.branch.city or cert.branch.name))
    c.drawCentredString((rx1 + rx2) / 2, sig_y + 1.0 * mm, "Official Seal & Signature")


def _draw_header_block(c, x_center, top_y, max_w, inst, branch, theme, dark_banner=False):
    path = _logo_path(inst)
    y = top_y
    if path and not dark_banner:
        try:
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(path), x_center - 8.5 * mm, y - 15 * mm, 17 * mm, 17 * mm,
                        preserveAspectRatio=True, mask="auto")
            y -= 17.5 * mm
        except Exception:
            pass
    name = (inst.name if inst and inst.name else "Institute").upper()
    ntxt, nsz = _fit(name, "Times-Bold", 20.5, max_w, 12.0)
    c.setFillColor(colors.white if dark_banner else theme["primary"])
    c.setFont("Times-Bold", nsz)
    c.drawCentredString(x_center, y - 5.5 * mm, ntxt)

    sub_parts = [p for p in [branch.name, branch.address, branch.city] if p]
    sub = ", ".join(sub_parts)
    if inst and inst.registration_no:
        sub = f"{sub}  |  Reg. No.: {inst.registration_no}" if sub else f"Reg. No.: {inst.registration_no}"
    stxt, ssz = _fit(sub, "Helvetica", 8.5, max_w, 6.5)
    c.setFillColor(colors.HexColor("#e2e8f0") if dark_banner else TEXT_MUTED)
    c.setFont("Helvetica", ssz)
    c.drawCentredString(x_center, y - 11.2 * mm, stxt)
    return y - 14.5 * mm


def _draw_diamond_divider(c, cx, y, half_w, theme):
    c.setStrokeColor(theme["accent"])
    c.setLineWidth(0.9)
    c.line(cx - half_w, y, cx - 5 * mm, y)
    c.line(cx + 5 * mm, y, cx + half_w, y)
    p = c.beginPath()
    p.moveTo(cx, y + 2 * mm)
    p.lineTo(cx + 2.5 * mm, y)
    p.lineTo(cx, y - 2 * mm)
    p.lineTo(cx - 2.5 * mm, y)
    p.close()
    c.setFillColor(theme["accent"])
    c.drawPath(p, stroke=0, fill=1)


def _draw_character(c, W, H, cert, inst, branch, title, paragraphs):
    """Dignified academic emerald layout with left spine crest, metadata pill bar, and official seal."""
    theme = CERT_THEMES["character"]
    _draw_ornate_frame(c, W, H, theme)

    # Left vertical crest spine inside inner border
    spine_x, spine_w = 11.5 * mm, 14 * mm
    c.setFillColor(theme["primary"])
    c.rect(spine_x, 11.5 * mm, spine_w, H - 23 * mm, stroke=0, fill=1)
    c.setFillColor(theme["accent"])
    c.rect(spine_x + spine_w - 1.6 * mm, 11.5 * mm, 1.6 * mm, H - 23 * mm, stroke=0, fill=1)

    c.saveState()
    c.translate(spine_x + 8.5 * mm, H / 2)
    c.rotate(90)
    c.setFillColor(colors.HexColor("#d6ebe5"))
    c.setFont("Helvetica-Bold", 7.5)
    c.drawCentredString(0, 0, f"OFFICIAL ACADEMIC RECORD  •  {_p(cert.certificate_no)}")
    c.restoreState()

    cx = (spine_x + spine_w + W - 11.5 * mm) / 2
    content_w = W - spine_x - spine_w - 34 * mm
    y = _draw_header_block(c, cx, H - 17 * mm, content_w, inst, branch, theme)
    _draw_diamond_divider(c, cx, y - 1 * mm, 65 * mm, theme)

    c.setFillColor(theme["primary"])
    c.setFont("Times-Bold", 25)
    c.drawCentredString(cx, y - 13 * mm, _p(title))

    # Meta row pill
    pill_w = content_w
    pill_x = cx - pill_w / 2
    c.setFillColor(theme["tint"])
    c.setStrokeColor(LINE_LIGHT)
    c.setLineWidth(0.6)
    c.roundRect(pill_x, y - 27 * mm, pill_w, 9 * mm, 2 * mm, stroke=1, fill=1)

    conduct = ((cert.fields or {}).get("conduct") or "Good").title()
    c.setFillColor(TEXT_DARK)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(pill_x + 4 * mm, y - 23.5 * mm, f"Ref No.: {_p(cert.certificate_no)}")
    c.drawCentredString(cx, y - 23.5 * mm, f"Student ID: {_p(cert.student.student_code)}  |  Class: {_p(cert.student.class_name)}")
    c.drawRightString(pill_x + pill_w - 4 * mm, y - 23.5 * mm, f"Conduct: {_p(conduct)}")

    # Justified formal paragraphs
    style = ParagraphStyle("char_body", fontName="Times-Roman", fontSize=13, leading=22, alignment=TA_JUSTIFY,
                           textColor=TEXT_DARK, spaceAfter=8)
    py = y - 34 * mm
    for text in paragraphs:
        p = Paragraph(_t(text), style)
        _, h = p.wrap(pill_w - 6 * mm, H)
        p.drawOn(c, pill_x + 3 * mm, py - h)
        py -= h + 8

    # Official seal beside right signature
    _draw_seal(c, W - 36 * mm, 44 * mm, 10.5 * mm, "Character", "Verified", cert.issue_date.strftime("%Y"), theme)
    _draw_qr_and_signatures(c, W, cert, theme, left_label=f"Issued: {_fmt_date(cert.issue_date)}",
                            right_label="Principal / Authorised Signatory", center_x=cx)


def _draw_completion(c, W, H, cert, inst, branch, title, paragraphs):
    """Navy & antique gold Course Completion layout with course highlight card and ribbon seal."""
    theme = CERT_THEMES["completion"]
    _draw_ornate_frame(c, W, H, theme)

    # Top deep-navy banner strip inside frame
    banner_h = 22 * mm
    c.setFillColor(theme["primary"])
    c.rect(11.5 * mm, H - 11.5 * mm - banner_h, W - 23 * mm, banner_h, stroke=0, fill=1)
    c.setFillColor(theme["accent"])
    c.rect(11.5 * mm, H - 11.5 * mm - banner_h, W - 23 * mm, 1.5 * mm, stroke=0, fill=1)

    path = _logo_path(inst)
    if path:
        try:
            from reportlab.lib.utils import ImageReader
            c.setFillColor(colors.white)
            c.roundRect(17 * mm, H - 30.5 * mm, 16 * mm, 16 * mm, 2 * mm, stroke=0, fill=1)
            c.drawImage(ImageReader(path), 18 * mm, H - 29.5 * mm, 14 * mm, 14 * mm,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            pass

    _draw_header_block(c, W / 2, H - 15.5 * mm, W - 75 * mm, inst, branch, theme, dark_banner=True)

    # Title + certificate ref pill
    c.setFillColor(theme["primary"])
    c.setFont("Times-Bold", 25.5)
    c.drawCentredString(W / 2, H - 46 * mm, _p(title))
    _draw_diamond_divider(c, W / 2, H - 51 * mm, 72 * mm, theme)

    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(24 * mm, H - 57 * mm, f"Certificate No.: {_p(cert.certificate_no)}")
    c.drawRightString(W - 24 * mm, H - 57 * mm, f"Date of Issue: {cert.issue_date.strftime('%d %B %Y')}")

    # Highlighted course & result card
    f = cert.fields or {}
    card_x, card_w, card_y, card_h = 24 * mm, W - 48 * mm, H - 83 * mm, 20 * mm
    c.setFillColor(theme["tint"])
    c.setStrokeColor(theme["accent"])
    c.setLineWidth(0.9)
    c.roundRect(card_x, card_y, card_w, card_h, 2.5 * mm, stroke=1, fill=1)

    c.setFillColor(theme["secondary"])
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(card_x + 5 * mm, card_y + 14.5 * mm, "PROGRAMME / COURSE")
    ct, csz = _fit(f.get("course", "—"), "Times-Bold", 13.5, card_w * 0.50, 9.0)
    c.setFillColor(theme["primary"])
    c.setFont("Times-Bold", csz)
    c.drawString(card_x + 5 * mm, card_y + 7.0 * mm, ct)

    # Vertical dividers inside card
    c.setStrokeColor(LINE_LIGHT)
    c.setLineWidth(0.7)
    c.line(card_x + card_w * 0.54, card_y + 3 * mm, card_x + card_w * 0.54, card_y + card_h - 3 * mm)
    c.line(card_x + card_w * 0.78, card_y + 3 * mm, card_x + card_w * 0.78, card_y + card_h - 3 * mm)

    c.setFillColor(theme["secondary"])
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(card_x + card_w * 0.565, card_y + 14.5 * mm, "DURATION")
    dur = f"{_fmt_date(f.get('period_from'))} - {_fmt_date(f.get('period_to'))}"
    dt, dsz = _fit(dur, "Helvetica-Bold", 9.0, card_w * 0.20, 6.5)
    c.setFillColor(TEXT_DARK)
    c.setFont("Helvetica-Bold", dsz)
    c.drawString(card_x + card_w * 0.565, card_y + 7.5 * mm, dt)

    c.setFillColor(theme["secondary"])
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(card_x + card_w * 0.805, card_y + 14.5 * mm, "GRADE / RESULT")
    rt, rsz = _fit(f.get("result") or "Completed", "Helvetica-Bold", 10.5, card_w * 0.17, 7.0)
    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", rsz)
    c.drawString(card_x + card_w * 0.805, card_y + 7.2 * mm, rt)

    # Citation wording
    style = ParagraphStyle("comp_body", fontName="Times-Roman", fontSize=12.5, leading=20.5, alignment=TA_CENTER,
                           textColor=TEXT_DARK, spaceAfter=6)
    py = card_y - 6 * mm
    for text in paragraphs:
        p = Paragraph(_t(text), style)
        _, h = p.wrap(card_w - 8 * mm, H)
        p.drawOn(c, card_x + 4 * mm, py - h)
        py -= h + 6

    _draw_seal(c, W - 36 * mm, 48 * mm, 10.5 * mm, "Completion", "Certified", cert.issue_date.strftime("%Y"), theme, ribbon=True)
    _draw_qr_and_signatures(c, W, cert, theme, left_label="Course Coordinator", right_label="Director / Principal")


def _draw_transfer(c, W, H, cert, inst, branch, title, paragraphs):
    """Official Registry Burgundy Transfer / Leaving Certificate with structured particulars grid."""
    theme = CERT_THEMES["transfer"]
    _draw_ornate_frame(c, W, H, theme)

    # Formal top burgundy band
    banner_h = 20 * mm
    c.setFillColor(theme["primary"])
    c.rect(11.5 * mm, H - 11.5 * mm - banner_h, W - 23 * mm, banner_h, stroke=0, fill=1)
    c.setFillColor(theme["accent"])
    c.rect(11.5 * mm, H - 11.5 * mm - banner_h, W - 23 * mm, 1.4 * mm, stroke=0, fill=1)

    path = _logo_path(inst)
    if path:
        try:
            from reportlab.lib.utils import ImageReader
            c.setFillColor(colors.white)
            c.roundRect(16 * mm, H - 29.5 * mm, 15 * mm, 15 * mm, 1.8 * mm, stroke=0, fill=1)
            c.drawImage(ImageReader(path), 17 * mm, H - 28.5 * mm, 13 * mm, 13 * mm,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            pass
    _draw_header_block(c, W / 2, H - 14.5 * mm, W - 75 * mm, inst, branch, theme, dark_banner=True)

    # Document Title & Ref bar
    c.setFillColor(theme["primary"])
    c.setFont("Times-Bold", 21.5)
    c.drawCentredString(W / 2, H - 41 * mm, _p(title))

    st, f = cert.student, cert.fields or {}
    gx, gw = 22 * mm, W - 44 * mm
    top_bar_y = H - 51 * mm
    c.setFillColor(theme["tint"])
    c.setStrokeColor(theme["primary"])
    c.setLineWidth(0.75)
    c.rect(gx, top_bar_y, gw, 7.5 * mm, stroke=1, fill=1)
    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(gx + 3 * mm, top_bar_y + 2.5 * mm, f"TC No.: {_p(cert.certificate_no)}")
    c.drawCentredString(W / 2, top_bar_y + 2.5 * mm, f"Admission No.: {_p(st.admission_no)}   |   Student ID: {_p(st.student_code)}")
    c.drawRightString(gx + gw - 3 * mm, top_bar_y + 2.5 * mm, f"Issue Date: {_fmt_date(cert.issue_date)}")

    # Structured 2-column particulars table
    dues_ok = f.get("dues_cleared", True)
    parent = st.father_name or st.mother_name or "—"
    rows = [
        ("1. Name of Student", st.full_name, "5. Date of Birth", _fmt_date(st.dob)),
        ("2. Father / Mother Name", parent, "6. Date of Admission", _fmt_date(st.admitted_on)),
        ("3. Class / Course Studied", st.class_name, "7. Last Day Attended", _fmt_date(f.get("leaving_date"))),
        ("4. Conduct & Character", (f.get("conduct") or "Good").title(),
         "8. Institute Fee Dues", "Cleared (No Dues)" if dues_ok else "Pending at Issue"),
    ]
    row_h = 8.2 * mm
    col1_w, col2_w = gw * 0.5, gw * 0.5
    gy = top_bar_y - row_h
    for idx, (l1, v1, l2, v2) in enumerate(rows):
        ry = gy - idx * row_h
        c.setFillColor(colors.white if idx % 2 == 0 else colors.HexColor("#fcf9fa"))
        c.setStrokeColor(LINE_LIGHT)
        c.setLineWidth(0.55)
        c.rect(gx, ry, col1_w, row_h, stroke=1, fill=1)
        c.rect(gx + col1_w, ry, col2_w, row_h, stroke=1, fill=1)

        c.setFillColor(TEXT_MUTED)
        c.setFont("Helvetica", 7.8)
        c.drawString(gx + 3 * mm, ry + 2.8 * mm, _p(l1))
        c.drawString(gx + col1_w + 3 * mm, ry + 2.8 * mm, _p(l2))

        val1, s1 = _fit(v1, "Helvetica-Bold", 8.8, col1_w - 43 * mm, 6.5)
        c.setFillColor(TEXT_DARK)
        c.setFont("Helvetica-Bold", s1)
        c.drawString(gx + 40 * mm, ry + 2.7 * mm, val1)

        val2, s2 = _fit(v2, "Helvetica-Bold", 8.8, col2_w - 43 * mm, 6.5)
        if idx == 3:
            c.setFillColor(colors.HexColor("#15803d") if dues_ok else colors.HexColor("#b45309"))
        else:
            c.setFillColor(TEXT_DARK)
        c.setFont("Helvetica-Bold", s2)
        c.drawString(gx + col1_w + 40 * mm, ry + 2.7 * mm, val2)

    # Reason / declaration paragraphs below table
    body_y = gy - 3 * row_h - 4 * mm
    style = ParagraphStyle("tc_body", fontName="Times-Roman", fontSize=11.5, leading=17.5, alignment=TA_LEFT,
                           textColor=TEXT_DARK, spaceAfter=4)
    for text in paragraphs:
        p = Paragraph(_t(text), style)
        _, h = p.wrap(gw - 4 * mm, H)
        p.drawOn(c, gx + 2 * mm, body_y - h)
        body_y -= h + 4

    _draw_qr_and_signatures(c, W, cert, theme, left_label="Office / Prepared By",
                            right_label="Principal / Authorised Signatory", sig_y=18 * mm, qr_size=18.5 * mm)


def _draw_achievement(c, W, H, cert, inst, branch, title, paragraphs):
    """Ceremonial Royal Indigo & Burnished Gold Achievement Award Certificate."""
    theme = CERT_THEMES["achievement"]
    _draw_ornate_frame(c, W, H, theme)

    # Top subtle gold crown band
    c.setFillColor(theme["tint"])
    c.rect(11.5 * mm, H - 35 * mm, W - 23 * mm, 23.5 * mm, stroke=0, fill=1)
    c.setStrokeColor(theme["accent"])
    c.setLineWidth(1.0)
    c.line(11.5 * mm, H - 35 * mm, W - 11.5 * mm, H - 35 * mm)

    y = _draw_header_block(c, W / 2, H - 14 * mm, W - 60 * mm, inst, branch, theme)

    c.setFillColor(theme["accent"])
    c.setFont("Helvetica-Bold", 8.0)
    c.drawCentredString(W / 2, H - 41 * mm, "H O N O U R S   &   R E C O G N I T I O N")

    c.setFillColor(theme["primary"])
    c.setFont("Times-Bold", 26.5)
    c.drawCentredString(W / 2, H - 51.5 * mm, _p(title))
    _draw_diamond_divider(c, W / 2, H - 56.5 * mm, 76 * mm, theme)

    c.setFillColor(TEXT_MUTED)
    c.setFont("Helvetica", 8.2)
    c.drawString(24 * mm, H - 62 * mm, f"Award No.: {_p(cert.certificate_no)}")
    c.drawRightString(W - 24 * mm, H - 62 * mm, f"Awarded On: {cert.issue_date.strftime('%d %B %Y')}")

    # Proud recipient showcase
    c.setFillColor(TEXT_MUTED)
    c.setFont("Times-Italic", 12)
    c.drawCentredString(W / 2, H - 70 * mm, "This honour is proudly presented to")

    st = cert.student
    rname, rsz = _fit(st.full_name, "Times-BoldItalic", 23.5, W - 64 * mm, 13.0)
    c.setFillColor(theme["primary"])
    c.setFont("Times-BoldItalic", rsz)
    c.drawCentredString(W / 2, H - 80 * mm, rname)
    c.setStrokeColor(theme["accent"])
    c.setLineWidth(1.0)
    c.line(W / 2 - 58 * mm, H - 83 * mm, W / 2 + 58 * mm, H - 83 * mm)

    # Achievement plaque
    f = cert.fields or {}
    ach_title = f.get("title") or "Outstanding Achievement"
    plaque_w = W - 76 * mm
    c.setFillColor(theme["tint"])
    c.setStrokeColor(theme["accent"])
    c.setLineWidth(1.0)
    c.roundRect(W / 2 - plaque_w / 2, H - 98 * mm, plaque_w, 11 * mm, 2.5 * mm, stroke=1, fill=1)
    atxt, asz = _fit(ach_title, "Helvetica-Bold", 11.5, plaque_w - 10 * mm, 7.5)
    c.setFillColor(theme["primary"])
    c.setFont("Helvetica-Bold", asz)
    c.drawCentredString(W / 2, H - 94.2 * mm, atxt)

    # Supporting paragraphs (details + closing)
    style = ParagraphStyle("ach_body", fontName="Times-Roman", fontSize=12.0, leading=19, alignment=TA_CENTER,
                           textColor=TEXT_DARK, spaceAfter=5)
    py = H - 103 * mm
    for text in paragraphs:
        p = Paragraph(_t(text), style)
        _, h = p.wrap(W - 60 * mm, H)
        p.drawOn(c, 30 * mm, py - h)
        py -= h + 5

    _draw_seal(c, W - 36 * mm, 48 * mm, 10.8 * mm, "Merit", "Award", cert.issue_date.strftime("%Y"), theme, ribbon=True)
    _draw_qr_and_signatures(c, W, cert, theme, left_label="Head of Department", right_label="Director / Principal")


def build_certificate_pdf(cert):
    inst, branch = Institute.query.first(), cert.branch
    title, paragraphs = certificate_text(cert)
    buf = io.BytesIO()
    W, H = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"{type_label(cert.cert_type)} {cert.certificate_no}")

    renderers = {
        "bonafide": _draw_bonafide,
        "character": _draw_character,
        "completion": _draw_completion,
        "transfer": _draw_transfer,
        "achievement": _draw_achievement,
    }
    draw_fn = renderers.get(cert.cert_type, _draw_bonafide)
    draw_fn(c, W, H, cert, inst, branch, title, paragraphs)
    _draw_cancelled(c, W, H, cert.status)
    c.showPage()
    c.save()
    return buf.getvalue()
