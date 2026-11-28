import fitz
import os
import sys
from typing import Dict, Any, List

def wrap_text(text: str, fontname: str, fontsize: float, max_w: float) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines = []
    curr = []
    for w in words:
        test = " ".join(curr + [w])
        if fitz.get_text_length(test, fontname=fontname, fontsize=fontsize) <= max_w:
            curr.append(w)
        else:
            if curr:
                lines.append(" ".join(curr))
                curr = [w]
            else:
                lines.append(w)
                curr = []
    if curr:
        lines.append(" ".join(curr))
    return lines

def render_authentic_resume_pdf(doc_tree: Dict[str, Any]) -> bytes:
    page_width = 595.28   # Standard A4 width in pt
    page_height = 841.89  # Standard A4 height in pt
    margin_left = 30.0
    margin_right = 30.0
    content_width = page_width - margin_left - margin_right

    pdf = fitz.open()
    page = pdf.new_page(width=page_width, height=page_height)

    # Standard serif font aliases supported natively by PyMuPDF / standard PDF
    f_reg = "tiro"     # Times-Roman (matches LiberationSerif)
    f_bold = "tibo"    # Times-Bold (matches LiberationSerif-Bold)
    f_italic = "tiit"  # Times-Italic (matches LiberationSerif-Italic)

    # Exact colors from candidate's original uploaded PDF
    navy_accent = (31 / 255.0, 77 / 255.0, 121 / 255.0)  # #1F4D79
    black_body = (0.0, 0.0, 0.0)
    link_purple = (123 / 255.0, 63 / 255.0, 140 / 255.0)

    current_y = 24.0

    def ensure_space(needed: float):
        nonlocal page, current_y
        if current_y + needed > page_height - 24.0:
            page = pdf.new_page(width=page_width, height=page_height)
            current_y = 24.0

    # 1. Candidate Name (Header)
    header = doc_tree.get("header", {})
    name = header.get("name", "SUMED CHALAKH").strip().upper()
    name_size = 18.0
    name_w = fitz.get_text_length(name, fontname=f_bold, fontsize=name_size)
    name_x = (page_width - name_w) / 2.0
    page.insert_text(fitz.Point(name_x, current_y + name_size * 0.8), name, fontname=f_bold, fontsize=name_size, color=navy_accent)
    current_y += name_size + 3.0

    # 2. Subtitle / Target Role
    title = header.get("title", "Data Scientist | AI/ML Engineer | Nagpur, Maharashtra").strip()
    if title:
        title_size = 9.0
        title_w = fitz.get_text_length(title, fontname=f_bold, fontsize=title_size)
        title_x = (page_width - title_w) / 2.0
        page.insert_text(fitz.Point(title_x, current_y + title_size * 0.8), title, fontname=f_bold, fontsize=title_size, color=black_body)
        current_y += title_size + 2.5

    # 3. Contact Line
    phone = header.get("phone", "+91 8329935523").strip()
    email = header.get("email", "sumedchalakh528@gmail.com").strip()
    contact_parts = []
    if phone: contact_parts.append(phone)
    if email: contact_parts.append(email)
    contact_parts.extend(["LinkedIn", "GitHub", "Portfolio"])
    contact_text = " | ".join(contact_parts)
    c_size = 9.0
    c_w = fitz.get_text_length(contact_text, fontname=f_reg, fontsize=c_size)
    c_x = (page_width - c_w) / 2.0
    page.insert_text(fitz.Point(c_x, current_y + c_size * 0.8), contact_text, fontname=f_reg, fontsize=c_size, color=black_body)
    current_y += c_size + 8.0

    # 4. Sections
    sections = doc_tree.get("sections", [])
    for sec in sections:
        sec_title = sec.get("title", "").strip().upper()
        if not sec_title:
            continue

        ensure_space(32)

        # Section Header
        sec_size = 10.2
        page.insert_text(fitz.Point(margin_left, current_y + sec_size * 0.8), sec_title, fontname=f_bold, fontsize=sec_size, color=navy_accent)
        current_y += sec_size + 2.0

        # Horizontal Divider Line (margin to margin)
        page.draw_line(
            fitz.Point(margin_left, current_y),
            fitz.Point(page_width - margin_right, current_y),
            color=navy_accent,
            width=0.7
        )
        current_y += 6.0

        # Blocks within Section
        for blk in sec.get("blocks", []):
            role = blk.get("role", "").strip()
            company = blk.get("company", "").strip()
            period = blk.get("period", "").strip()
            location = blk.get("location", "").strip()

            has_hdr = bool(role or company or period)
            # Suppress duplicate headers if role matches section title
            if role and role.upper() == sec_title:
                has_hdr = False

            if has_hdr:
                ensure_space(14)
                # Left side: Role & Company
                b_size = 9.0
                if role and company:
                    left_w_role = fitz.get_text_length(role, fontname=f_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), role, fontname=f_bold, fontsize=b_size, color=black_body)
                    dash_str = " — "
                    dash_w = fitz.get_text_length(dash_str, fontname=f_reg, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left + left_w_role, current_y + b_size * 0.8), dash_str, fontname=f_reg, fontsize=b_size, color=black_body)
                    page.insert_text(fitz.Point(margin_left + left_w_role + dash_w, current_y + b_size * 0.8), company, fontname=f_italic, fontsize=b_size, color=black_body)
                elif role:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), role, fontname=f_bold, fontsize=b_size, color=black_body)
                elif company:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), company, fontname=f_bold, fontsize=b_size, color=black_body)

                # Right side: Period / Date
                if period:
                    per_w = fitz.get_text_length(period, fontname=f_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(page_width - margin_right - per_w, current_y + b_size * 0.8), period, fontname=f_bold, fontsize=b_size, color=black_body)

                current_y += b_size + 2.5

            # Lines / Bullets
            bullet_indent = 10.0
            avail_w = content_width - bullet_indent - 2.0

            lines = blk.get("lines", [])
            for line_item in lines:
                txt = line_item.get("text", "").strip()
                if not txt:
                    continue

                is_skills_sec = "skill" in sec_title.lower()
                is_summary_sec = "summary" in sec_title.lower()

                wrapped = wrap_text(txt, f_reg, 9.0, avail_w if (not is_summary_sec) else content_width)
                for l_idx, w_line in enumerate(wrapped):
                    ensure_space(11.5)
                    y_baseline = current_y + 9.0 * 0.8

                    if not is_summary_sec:
                        # Draw bullet point on first wrapped line
                        if l_idx == 0:
                            page.insert_text(fitz.Point(margin_left + 1.0, y_baseline), "•", fontname=f_bold, fontsize=9.0, color=black_body)

                        # Highlight key colon prefixes in Skills (e.g. 'Programming:', 'ML & Deep Learning:')
                        if is_skills_sec and l_idx == 0 and ":" in w_line:
                            prefix, rest = w_line.split(":", 1)
                            prefix_with_colon = prefix + ":"
                            pw = fitz.get_text_length(prefix_with_colon, fontname=f_bold, fontsize=9.0)
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), prefix_with_colon, fontname=f_bold, fontsize=9.0, color=black_body)
                            page.insert_text(fitz.Point(margin_left + bullet_indent + pw + 3.0, y_baseline), rest.strip(), fontname=f_reg, fontsize=9.0, color=black_body)
                        else:
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), w_line, fontname=f_reg, fontsize=9.0, color=black_body)
                    else:
                        page.insert_text(fitz.Point(margin_left, y_baseline), w_line, fontname=f_reg, fontsize=9.0, color=black_body)

                    current_y += 11.2

            current_y += 2.0  # Spacing after block

        current_y += 3.0  # Spacing after section

    doc_bytes = pdf.tobytes(deflate=True, clean=True)
    pdf.close()
    return doc_bytes

if __name__ == "__main__":
    from api.db import SessionLocal
    from api.models import ResumeModel
    db = SessionLocal()
    r = db.query(ResumeModel).filter(ResumeModel.id == "rez_aede581c").first()
    b = render_authentic_resume_pdf(r.document)
    with open("scripts/output_authentic.pdf", "wb") as f:
        f.write(b)
    
    # Render PNG
    doc = fitz.open("scripts/output_authentic.pdf")
    print(f"Generated output_authentic.pdf with {len(doc)} pages.")
    pix = doc[0].get_pixmap(dpi=150)
    pix.save("scripts/output_authentic.png")
    doc.close()
    print("Saved scripts/output_authentic.png!")
