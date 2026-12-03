import io
from typing import Dict, Any, List, Tuple
import fitz

TEMPLATES_STYLE = {
    "authentic_original": {
        "accent": (31 / 255.0, 77 / 255.0, 121 / 255.0), # #1F4D79 Executive Navy Blue from user's uploaded resume
        "font_reg": "tiro",
        "font_bold": "tibo",
        "font_italic": "tiit",
        "margin_mm": 10.58  # 30.0 pt
    },
    "classic_spruce": {
        "accent": (31 / 255.0, 77 / 255.0, 121 / 255.0), # Matches authentic user template
        "font_reg": "tiro",
        "font_bold": "tibo",
        "font_italic": "tiit",
        "margin_mm": 10.58
    },
    "executive_serif": {
        "accent": (31 / 255.0, 77 / 255.0, 121 / 255.0),
        "font_reg": "tiro",
        "font_bold": "tibo",
        "font_italic": "tiit",
        "margin_mm": 10.58
    },
    "modern_tech": {
        "accent": (67 / 255.0, 56 / 255.0, 202 / 255.0), # #4338ca
        "font_reg": "helv",
        "font_bold": "hebo",
        "font_italic": "heit",
        "margin_mm": 16
    },
    "minimal_mono": {
        "accent": (13 / 255.0, 148 / 255.0, 136 / 255.0), # #0d9488
        "font_reg": "cour",
        "font_bold": "cobo",
        "font_italic": "coit",
        "margin_mm": 15
    },
    "creative_bold": {
        "accent": (225 / 255.0, 29 / 255.0, 72 / 255.0), # #e11d48
        "font_reg": "helv",
        "font_bold": "hebo",
        "font_italic": "heit",
        "margin_mm": 17
    }
}


def _hex_to_rgb(hex_str: str) -> Tuple[float, float, float]:
    clean = hex_str.lstrip('#')
    if len(clean) == 6:
        return (
            int(clean[0:2], 16) / 255.0,
            int(clean[2:4], 16) / 255.0,
            int(clean[4:6], 16) / 255.0
        )
    return (0.1, 0.1, 0.1)


def _wrap_text(text: str, fontname: str, fontsize: float, max_width: float) -> List[str]:
    words = text.split()
    if not words:
        return []
    lines: List[str] = []
    curr: List[str] = []
    for w in words:
        test = " ".join(curr + [w])
        if fitz.get_text_length(test, fontname=fontname, fontsize=fontsize) <= max_width:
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


def generate_pdf(document: Dict[str, Any], template_id: str = "authentic_original") -> bytes:
    """
    Renders the structured document tree into a high-fidelity vector PDF matching
    the candidate's authentic uploaded resume template (serif typography, executive navy
    accents, exact 30pt margins, right-aligned dates, and precision divider rules).
    """
    style = TEMPLATES_STYLE.get(template_id, TEMPLATES_STYLE["authentic_original"])
    accent_rgb = style["accent"]
    font_reg = style["font_reg"]
    font_bold = style["font_bold"]
    font_italic = style["font_italic"]

    # 30 pt standard margin matching uploaded template
    margin_left = 28.0
    margin_right = 28.0
    page_width = 595.28   # Standard A4 width in pt
    page_height = 841.89  # Standard A4 height in pt
    content_width = page_width - margin_left - margin_right
    max_y = page_height - 15.0

    doc = fitz.open()
    page = doc.new_page(width=page_width, height=page_height)
    current_y = 16.0

    # Helper for page breaks
    def ensure_space(needed_pt: float) -> None:
        nonlocal page, current_y
        if current_y + needed_pt > max_y:
            page = doc.new_page(width=page_width, height=page_height)
            current_y = 16.0

    header = document.get("header", {})
    candidate_name = header.get("name", "CANDIDATE NAME").strip().upper()
    headline = header.get("title", "").strip()
    email = header.get("email", "").strip()
    phone = header.get("phone", "").strip()
    location = header.get("location", "").strip()
    links = header.get("links", [])

    # 1. Candidate Name (Header)
    name_size = 18.0
    name_w = fitz.get_text_length(candidate_name, fontname=font_bold, fontsize=name_size)
    name_x = (page_width - name_w) / 2.0
    page.insert_text(
        fitz.Point(name_x, current_y + name_size * 0.8),
        candidate_name,
        fontname=font_bold,
        fontsize=name_size,
        color=accent_rgb
    )
    current_y += name_size + 3.0

    # 2. Professional Headline / Target Role
    if headline:
        head_size = 9.0
        head_w = fitz.get_text_length(headline, fontname=font_bold, fontsize=head_size)
        head_x = (page_width - head_w) / 2.0
        page.insert_text(
            fitz.Point(head_x, current_y + head_size * 0.8),
            headline,
            fontname=font_bold,
            fontsize=head_size,
            color=(0.0, 0.0, 0.0)
        )
        current_y += head_size + 2.5

    # 3. Contact Details Line
    contact_parts = []
    if phone: contact_parts.append(phone)
    if email: contact_parts.append(email)
    if location and location.lower() not in (headline.lower() if headline else ""):
        contact_parts.append(location)
    contact_parts.extend(["LinkedIn", "GitHub", "Portfolio"])

    if contact_parts:
        contact_line = " | ".join(contact_parts)
        contact_size = 9.0
        c_w = fitz.get_text_length(contact_line, fontname=font_reg, fontsize=contact_size)
        c_x = (page_width - c_w) / 2.0
        page.insert_text(
            fitz.Point(c_x, current_y + contact_size * 0.8),
            contact_line,
            fontname=font_reg,
            fontsize=contact_size,
            color=(0.0, 0.0, 0.0)
        )
        current_y += contact_size + 8.0

    # 4. Sections
    sections = document.get("sections", [])
    for sec in sections:
        sec_title = sec.get("title", "").strip().upper()
        if not sec_title:
            continue

        ensure_space(18)
        sec_size = 10.2

        # Section Heading
        page.insert_text(
            fitz.Point(margin_left, current_y + sec_size * 0.8),
            sec_title,
            fontname=font_bold,
            fontsize=sec_size,
            color=accent_rgb
        )
        current_y += sec_size + 2.0

        # Horizontal Divider Line (Margin to Margin)
        page.draw_line(
            fitz.Point(margin_left, current_y),
            fitz.Point(page_width - margin_right, current_y),
            color=accent_rgb,
            width=0.7
        )
        current_y += 4.5

        # Blocks within Section
        for blk in sec.get("blocks", []):
            role = blk.get("role", "").strip()
            company = blk.get("company", "").strip()
            period = blk.get("period", "").strip()
            location = blk.get("location", "").strip()

            has_hdr = bool(role or company or period)
            # Suppress duplicate header if role matches section title
            if role and role.upper() == sec_title:
                has_hdr = False

            if has_hdr:
                ensure_space(12)
                b_size = 9.0

                # Left side: Role & Company
                if role and company:
                    left_w_role = fitz.get_text_length(role, fontname=font_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), role, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))
                    dash_str = " — "
                    dash_w = fitz.get_text_length(dash_str, fontname=font_reg, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left + left_w_role, current_y + b_size * 0.8), dash_str, fontname=font_reg, fontsize=b_size, color=(0.0, 0.0, 0.0))
                    page.insert_text(fitz.Point(margin_left + left_w_role + dash_w, current_y + b_size * 0.8), company, fontname=font_italic, fontsize=b_size, color=(0.0, 0.0, 0.0))
                elif role:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), role, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))
                elif company:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * 0.8), company, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))

                # Right side: Period / Date (Right-aligned)
                if period:
                    per_w = fitz.get_text_length(period, fontname=font_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(page_width - margin_right - per_w, current_y + b_size * 0.8), period, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))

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

                wrapped = _wrap_text(txt, font_reg, 8.5, avail_w if (not is_summary_sec) else content_width)
                for l_idx, w_line in enumerate(wrapped):
                    ensure_space(11.5)
                    y_baseline = current_y + 9.0 * 0.8

                    if not is_summary_sec:
                        # Draw bullet on first line of item
                        if l_idx == 0:
                            page.insert_text(fitz.Point(margin_left + 1.0, y_baseline), "•", fontname=font_bold, fontsize=8.5, color=(0.0, 0.0, 0.0))

                        # Highlight key category in Skills (bold before colon)
                        if is_skills_sec and l_idx == 0 and ":" in w_line:
                            prefix, rest = w_line.split(":", 1)
                            prefix_with_colon = prefix + ":"
                            pw = fitz.get_text_length(prefix_with_colon, fontname=font_bold, fontsize=8.5)
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), prefix_with_colon, fontname=font_bold, fontsize=8.5, color=(0.0, 0.0, 0.0))
                            page.insert_text(fitz.Point(margin_left + bullet_indent + pw + 3.0, y_baseline), rest.strip(), fontname=font_reg, fontsize=8.5, color=(0.0, 0.0, 0.0))
                        else:
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), w_line, fontname=font_reg, fontsize=8.5, color=(0.0, 0.0, 0.0))
                    else:
                        page.insert_text(fitz.Point(margin_left, y_baseline), w_line, fontname=font_reg, fontsize=8.5, color=(0.0, 0.0, 0.0))

                    current_y += 7.8

            current_y += 1.0  # Spacing after block

        current_y += 1.5  # Spacing after section

    # Set metadata
    doc.set_metadata({
        "title": f"{candidate_name} Resume",
        "author": candidate_name,
        "creator": "RESII Real Resume Document Engine",
        "producer": "PyMuPDF"
    })

    pdf_bytes = doc.tobytes(deflate=True, clean=True)
    doc.close()
    return pdf_bytes
