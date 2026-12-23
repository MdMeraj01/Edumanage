"""QR codes drawn straight into PDFs (reportlab's own generator, no extra packages) and public link building."""
import io
from flask import current_app, url_for


def public_url(endpoint, **values):
    """Absolute URL of a public page. Set PUBLIC_BASE_URL (e.g. https://school.example.com) if the app runs behind a
    proxy or on an internal address, so the QR codes on printed cards open the real website."""
    base = (current_app.config.get("PUBLIC_BASE_URL") or "").rstrip("/")
    if base:
        return base + url_for(endpoint, _external=False, **values)
    return url_for(endpoint, _external=True, **values)


def draw_qr(c, text, x, y, size):
    """Draw a QR code of `text` with its lower-left corner at (x, y), `size` points wide and high."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode import qr
    from reportlab.graphics.shapes import Drawing
    widget = qr.QrCodeWidget(text, barLevel="M", barBorder=1)
    x0, y0, x1, y1 = widget.getBounds()
    w, h = x1 - x0, y1 - y0
    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(widget)
    renderPDF.draw(d, c, x, y)


def _poster_font(size, bold=False):
    from PIL import ImageFont
    names = (
        ("DejaVuSans-Bold.ttf", "arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "C:/Windows/Fonts/arialbd.ttf")
        if bold else
        ("DejaVuSans.ttf", "arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "C:/Windows/Fonts/arial.ttf")
    )
    for path in names:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def build_qr_png(url, title=None, subtitle=None, institute_name=None, branded=False):
    """Generate a crisp QR PNG. When branded=True, wraps the QR in a print/share-ready labeled card."""
    import qrcode
    qr_obj = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=12,
        border=3,
    )
    qr_obj.add_data(url)
    qr_obj.make(fit=True)
    qr_img = qr_obj.make_image(fill_color="#0f172a", back_color="#ffffff").convert("RGB")
    if not branded:
        buf = io.BytesIO()
        qr_img.save(buf, "PNG", optimize=True)
        return buf.getvalue()

    from PIL import Image, ImageDraw
    qr_size = 560
    qr_img = qr_img.resize((qr_size, qr_size), Image.NEAREST)
    W, H = 760, 960
    card = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(card)

    # Top accent bar + soft card frame
    d.rectangle((0, 0, W, 18), fill="#0e7c7b")
    d.rounded_rectangle((28, 40, W - 28, H - 28), radius=28, outline="#d7e1eb", width=3)

    f_inst = _poster_font(26, bold=True)
    f_title = _poster_font(36, bold=True)
    f_sub = _poster_font(22, bold=False)
    f_url = _poster_font(18, bold=False)

    def _center(y, text, font, fill):
        if not text:
            return
        box = d.textbbox((0, 0), text, font=font)
        tw = box[2] - box[0]
        d.text(((W - tw) / 2 - box[0], y), text, font=font, fill=fill)

    _center(74, (institute_name or "EduManage")[:38], f_inst, "#0e7c7b")
    _center(118, (title or "Scan QR Code")[:30], f_title, "#0f172a")

    qx = (W - qr_size) // 2
    qy = 186
    d.rounded_rectangle((qx - 18, qy - 18, qx + qr_size + 18, qy + qr_size + 18),
                        radius=22, outline="#cbd5e1", width=2, fill="#ffffff")
    card.paste(qr_img, (qx, qy))

    _center(786, (subtitle or "Point your phone camera here")[:52], f_sub, "#334155")
    display_url = url if len(url) <= 56 else url[:53] + "..."
    _center(836, display_url, f_url, "#64748b")

    buf = io.BytesIO()
    card.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def build_qr_poster_pdf(cards, inst=None):
    """Build an A4 PDF poster for 1 card (full-page standee) or multiple cards (multi-card sheet)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from app.utils.file_upload import pdf_image_source

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    W, H = A4
    inst_name = (inst.name if inst and inst.name else "EduManage")
    logo_src = pdf_image_source("institute", inst.logo) if inst and inst.logo else None

    if len(cards) == 1:
        item = cards[0]
        # Clean A4 Standee Poster
        c.setFillColor(colors.HexColor("#f8fafc"))
        c.rect(0, 0, W, H, stroke=0, fill=1)

        margin = 18 * mm
        c.setFillColor(colors.white)
        c.setStrokeColor(colors.HexColor("#cbd5e1"))
        c.setLineWidth(1.2)
        c.roundRect(margin, margin, W - 2 * margin, H - 2 * margin, 8 * mm, stroke=1, fill=1)

        # Header accent band
        c.setFillColor(colors.HexColor("#0e7c7b"))
        c.roundRect(margin, H - margin - 34 * mm, W - 2 * margin, 34 * mm, 8 * mm, stroke=0, fill=1)
        c.rect(margin, H - margin - 34 * mm, W - 2 * margin, 10 * mm, stroke=0, fill=1)

        if logo_src:
            try:
                c.setFillColor(colors.white)
                c.roundRect(W / 2 - 11 * mm, H - margin - 14 * mm, 22 * mm, 22 * mm, 4 * mm, stroke=0, fill=1)
                c.drawImage(ImageReader(logo_src), W / 2 - 9 * mm, H - margin - 12 * mm, 18 * mm, 18 * mm,
                            preserveAspectRatio=True, mask="auto")
                name_y = H - margin - 24 * mm
            except Exception:
                name_y = H - margin - 18 * mm
        else:
            name_y = H - margin - 18 * mm

        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 16)
        c.drawCentredString(W / 2, name_y, inst_name[:46])

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 24)
        c.drawCentredString(W / 2, H - margin - 52 * mm, item["title"][:40])

        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 12)
        c.drawCentredString(W / 2, H - margin - 61 * mm, item["subtitle"][:72])

        qr_size = 112 * mm
        qx = (W - qr_size) / 2
        qy = H / 2 - qr_size / 2 - 4 * mm
        c.setStrokeColor(colors.HexColor("#cbd5e1"))
        c.setFillColor(colors.white)
        c.roundRect(qx - 8 * mm, qy - 8 * mm, qr_size + 16 * mm, qr_size + 16 * mm, 6 * mm, stroke=1, fill=1)
        draw_qr(c, item["url"], qx, qy, qr_size)

        c.setFillColor(colors.HexColor("#0e7c7b"))
        c.setFont("Helvetica-Bold", 13)
        c.drawCentredString(W / 2, qy - 20 * mm, item["scan_hint"][:64])

        if item.get("extra_note"):
            c.setFillColor(colors.HexColor("#475569"))
            c.setFont("Helvetica", 10.5)
            c.drawCentredString(W / 2, qy - 28 * mm, item["extra_note"][:80])

        c.setFillColor(colors.HexColor("#64748b"))
        c.setFont("Helvetica", 9.5)
        c.drawCentredString(W / 2, margin + 12 * mm, item["url"][:90])
        c.showPage()
        c.save()
        return buf.getvalue()

    # Multi-card A4 sheet (up to 3 stacked/grid clean cuttable cards)
    c.setFillColor(colors.HexColor("#0f172a"))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(16 * mm, H - 16 * mm, f"{inst_name} · Official QR Codes")
    c.setFillColor(colors.HexColor("#64748b"))
    c.setFont("Helvetica", 9.5)
    c.drawString(16 * mm, H - 22 * mm, "Cut and display at reception, notice board, brochures or classrooms.")

    card_h = 78 * mm
    gap = 6 * mm
    start_y = H - 30 * mm
    for idx, item in enumerate(cards[:3]):
        top_y = start_y - idx * (card_h + gap)
        bot_y = top_y - card_h
        c.setFillColor(colors.white)
        c.setStrokeColor(colors.HexColor("#cbd5e1"))
        c.setLineWidth(1)
        c.roundRect(16 * mm, bot_y, W - 32 * mm, card_h, 4 * mm, stroke=1, fill=1)

        # Left color bar
        c.setFillColor(colors.HexColor("#0e7c7b"))
        c.rect(16 * mm, bot_y, 3.5 * mm, card_h, stroke=0, fill=1)

        # QR on left inside card
        q_s = 58 * mm
        qx = 26 * mm
        qy = bot_y + (card_h - q_s) / 2
        draw_qr(c, item["url"], qx, qy, q_s)

        # Text on right
        tx = 92 * mm
        c.setFillColor(colors.HexColor("#0e7c7b"))
        c.setFont("Helvetica-Bold", 10)
        c.drawString(tx, top_y - 14 * mm, item["badge"].upper())

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 16)
        c.drawString(tx, top_y - 23 * mm, item["title"][:34])

        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 10.5)
        c.drawString(tx, top_y - 31 * mm, item["subtitle"][:58])

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 10)
        c.drawString(tx, top_y - 43 * mm, item["scan_hint"][:56])

        if item.get("extra_note"):
            c.setFillColor(colors.HexColor("#475569"))
            c.setFont("Helvetica", 9.5)
            c.drawString(tx, top_y - 51 * mm, item["extra_note"][:60])

        c.setFillColor(colors.HexColor("#64748b"))
        c.setFont("Helvetica", 8.5)
        c.drawString(tx, bot_y + 9 * mm, item["url"][:70])

    c.showPage()
    c.save()
    return buf.getvalue()
