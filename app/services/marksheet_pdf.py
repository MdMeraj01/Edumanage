"""Marksheet PDF (Statement of Marks) using reportlab with institutional navy/gold academic styling."""
import io
from xml.sax.saxutils import escape
from app.models import Institute
from app.services.exam_service import fmt_marks
from app.utils.file_upload import resolve_upload_path


def build_marksheet_pdf(exam, row):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer, Image

    NAVY = colors.HexColor("#172554")
    GOLD = colors.HexColor("#c5922c")
    SOFT = colors.HexColor("#f0f4fa")
    ZEBRA = colors.HexColor("#f8fafc")
    BORDER = colors.HexColor("#cbd5e1")
    PASS_TXT = colors.HexColor("#15803d")
    FAIL_TXT = colors.HexColor("#b42318")
    MUTED = colors.HexColor("#475569")

    inst, branch, st = Institute.query.first(), exam.branch, row["student"]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm,
                            bottomMargin=14 * mm, title=f"Marksheet {st.student_code}")

    ss = getSampleStyleSheet()
    norm = ParagraphStyle("n", parent=ss["Normal"], fontSize=9.5, leading=13, textColor=colors.HexColor("#0f172a"))
    bold = ParagraphStyle("b", parent=norm, fontName="Helvetica-Bold")
    hdr_title = ParagraphStyle("ht", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=16, leading=19,
                               textColor=colors.white, alignment=1, spaceAfter=1)
    hdr_sub = ParagraphStyle("hs", parent=norm, fontSize=8.5, leading=11, textColor=colors.HexColor("#e2e8f0"), alignment=1)
    th = ParagraphStyle("th", parent=bold, fontSize=9.0, textColor=colors.white)
    th_r = ParagraphStyle("thr", parent=th, alignment=2)
    th_c = ParagraphStyle("thc", parent=th, alignment=1)
    right = ParagraphStyle("r", parent=norm, alignment=2)
    center = ParagraphStyle("c", parent=norm, alignment=1)
    lbl = ParagraphStyle("lbl", parent=norm, fontSize=8.5, textColor=MUTED)
    sig_style = ParagraphStyle("sig", parent=norm, fontSize=8.5, textColor=MUTED, alignment=1)

    story = []

    # Navy institutional header block (logo + name + branch info)
    logo_cell = ""
    if inst and inst.logo:
        path = resolve_upload_path("institute", inst.logo)
        if path:
            try:
                logo_cell = Image(path, width=15 * mm, height=15 * mm, kind="proportional")
            except Exception:
                logo_cell = ""

    addr_parts = [x for x in [branch.name, branch.address, branch.city] if x]
    sub_line = ", ".join(addr_parts)
    if inst and inst.registration_no:
        sub_line = f"{sub_line}  ·  Reg. No.: {inst.registration_no}" if sub_line else f"Reg. No.: {inst.registration_no}"
    hdr_text = [
        Paragraph(escape((inst.name if inst and inst.name else "Institute").upper()), hdr_title),
        Paragraph(escape(sub_line), hdr_sub),
    ]
    if logo_cell:
        hdr = Table([[logo_cell, hdr_text]], colWidths=[20 * mm, 160 * mm])
    else:
        hdr = Table([[hdr_text]], colWidths=[180 * mm])
    hdr.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("LINEBELOW", (0, 0), (-1, -1), 2.2, GOLD),
    ]))
    story.append(hdr)
    story.append(Spacer(1, 4.5 * mm))

    # Document banner + exam metadata
    doc_bar = Table([[Paragraph("<b>STATEMENT OF MARKS</b>", ParagraphStyle("sm", parent=bold, fontSize=12.5, textColor=NAVY, alignment=1)),
                      ],
                     [Paragraph(escape(f"{exam.name}  ·  {exam.type_label}  ·  Session {exam.session.name}"), center)]],
                    colWidths=[180 * mm])
    doc_bar.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), SOFT),
        ("BOX", (0, 0), (-1, -1), 0.7, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story += [doc_bar, Spacer(1, 4 * mm)]

    # Student details box
    parent_name = st.father_name or st.mother_name or "—"
    info = Table([
        [Paragraph("Student Name", lbl), Paragraph(f"<b>{escape(st.full_name)}</b>", norm),
         Paragraph("Student ID", lbl), Paragraph(f"<b>{escape(st.student_code)}</b>", norm)],
        [Paragraph("Parent / Guardian", lbl), Paragraph(escape(parent_name), norm),
         Paragraph("Class / Grade", lbl), Paragraph(escape(st.class_name or "—"), norm)],
        [Paragraph("Branch", lbl), Paragraph(escape(branch.name), norm),
         Paragraph("Admission No.", lbl), Paragraph(escape(st.admission_no or "—"), norm)],
    ], colWidths=[30 * mm, 64 * mm, 28 * mm, 58 * mm])
    info.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#e2e8f0")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
    ]))
    story += [info, Spacer(1, 4.5 * mm)]

    # Subject marks table
    data = [[Paragraph("Subject", th), Paragraph("Exam Date", th),
             Paragraph("Max", th_r), Paragraph("Pass", th_r), Paragraph("Obtained", th_r),
             Paragraph("Grade", th_c), Paragraph("Result", th_c)]]
    for s in row["subjects"]:
        res_color = "#15803d" if s["passed"] else "#b42318"
        res_word = "Pass" if s["passed"] else "Fail"
        obt_txt = "<font color='#b42318'><b>AB</b></font>" if s["absent"] else fmt_marks(s["obtained"])
        data.append([
            Paragraph(escape(s["paper"].subject_name), norm),
            Paragraph(s["paper"].exam_date.strftime("%d %b %Y"), norm),
            Paragraph(fmt_marks(s["max"]), right),
            Paragraph(fmt_marks(s["pass_marks"]), right),
            Paragraph(obt_txt, right),
            Paragraph(escape(s["grade"]), center),
            Paragraph(f"<font color='{res_color}'><b>{res_word}</b></font>", center),
        ])

    tot_color = "#15803d" if row["passed"] else "#b42318"
    tot_word = "PASS" if row["passed"] else "FAIL"
    data.append([
        Paragraph("<b>TOTAL</b>", bold), Paragraph("", norm),
        Paragraph(f"<b>{fmt_marks(row['max'])}</b>", right), Paragraph("", norm),
        Paragraph(f"<b>{fmt_marks(row['obtained'])}</b>", right),
        Paragraph(f"<b>{row['grade']}</b>", center),
        Paragraph(f"<font color='{tot_color}'><b>{tot_word}</b></font>", center),
    ])

    t = Table(data, colWidths=[52 * mm, 27 * mm, 17 * mm, 17 * mm, 25 * mm, 18 * mm, 24 * mm], repeatRows=1)
    tbl_styles = [
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("BOX", (0, 0), (-1, -1), 0.7, NAVY),
        ("INNERGRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("BACKGROUND", (0, -1), (-1, -1), SOFT),
        ("LINEABOVE", (0, -1), (-1, -1), 1.0, NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    for r_idx in range(1, len(data) - 1):
        if r_idx % 2 == 0:
            tbl_styles.append(("BACKGROUND", (0, r_idx), (-1, r_idx), ZEBRA))
    t.setStyle(TableStyle(tbl_styles))
    story += [t, Spacer(1, 5 * mm)]

    # Performance KPI strip
    res_bg = colors.HexColor("#dcfce7") if row["passed"] else colors.HexColor("#fee2e2")
    res_fg = PASS_TXT if row["passed"] else FAIL_TXT
    summary = Table([
        [Paragraph("Percentage", sig_style), Paragraph("Overall Grade", sig_style),
         Paragraph("Rank", sig_style), Paragraph("Final Result", sig_style)],
        [Paragraph(f"<b>{row['percent']}%</b>", ParagraphStyle("kpi1", parent=bold, fontSize=12, textColor=NAVY, alignment=1)),
         Paragraph(f"<b>{row['grade']}</b>", ParagraphStyle("kpi2", parent=bold, fontSize=12, textColor=NAVY, alignment=1)),
         Paragraph(f"<b>{row['rank']}</b>", ParagraphStyle("kpi3", parent=bold, fontSize=12, textColor=NAVY, alignment=1)),
         Paragraph(f"<b>{tot_word}</b>", ParagraphStyle("kpi4", parent=bold, fontSize=12, textColor=res_fg, alignment=1))],
    ], colWidths=[45 * mm, 45 * mm, 45 * mm, 45 * mm])
    summary.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.7, BORDER),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("BACKGROUND", (0, 0), (-1, 0), ZEBRA),
        ("BACKGROUND", (3, 1), (3, 1), res_bg),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    story += [summary, Spacer(1, 4.5 * mm)]

    remarks = [f"{s['paper'].subject_name}: {s['remark']}" for s in row["subjects"] if s["remark"]]
    if remarks:
        rem_tbl = Table([[Paragraph("<b>Remarks:</b> " + escape("; ".join(remarks)), norm)]], colWidths=[180 * mm])
        rem_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), ZEBRA),
            ("BOX", (0, 0), (-1, -1), 0.5, BORDER),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(rem_tbl)

    story += [Spacer(1, 16 * mm),
              Table([[Paragraph("_____________________________<br/>Class Teacher / Branch Admin", sig_style),
                      Paragraph("_____________________________<br/>Principal / Controller of Exams", sig_style)]],
                    colWidths=[90 * mm, 90 * mm])]
    doc.build(story)
    return buf.getvalue()
