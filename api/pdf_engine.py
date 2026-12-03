import io
from typing import Dict, Any, List, Tuple
import fitz
from api.db import SessionLocal
from api.repositories.business_data import get_template_spec
from api.policy.layout import DEFAULT_PDF_LAYOUT_POLICY, PDFLayoutPolicy


def _load_pdf_template_style(template_id: str, policy: PDFLayoutPolicy) -> Dict[str, Any]:
    with SessionLocal() as db:
        spec = get_template_spec(db, template_id) or get_template_spec(db, policy.default_template_id)
    if spec:
        return {
            "accent": tuple(spec["pdf_accent_rgb"]),
            "font_reg": spec["pdf_font_reg"],
            "font_bold": spec["pdf_font_bold"],
            "font_italic": spec["pdf_font_italic"],
            "margin_mm": spec["pdf_margin_mm"],
        }
    return {
        "accent": policy.fallback_accent_rgb,
        "font_reg": policy.fallback_font_reg,
        "font_bold": policy.fallback_font_bold,
        "font_italic": policy.fallback_font_italic,
        "margin_mm": policy.margin_left_pt,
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


def generate_pdf(
    document: Dict[str, Any],
    template_id: str = DEFAULT_PDF_LAYOUT_POLICY.default_template_id,
    policy: PDFLayoutPolicy = DEFAULT_PDF_LAYOUT_POLICY,
) -> bytes:
    """
    Renders the structured document tree into a high-fidelity vector PDF matching
    the candidate's selected template and layout policy.
    """
    style = _load_pdf_template_style(template_id, policy)
    accent_rgb = style["accent"]
    font_reg = style["font_reg"]
    font_bold = style["font_bold"]
    font_italic = style["font_italic"]

    margin_left = policy.margin_left_pt
    margin_right = policy.margin_right_pt
    page_width = policy.page_width_pt
    page_height = policy.page_height_pt
    content_width = page_width - margin_left - margin_right
    max_y = page_height - policy.bottom_margin_pt

    doc = fitz.open()
    page = doc.new_page(width=page_width, height=page_height)
    current_y = policy.top_y_pt

    # Helper for page breaks
    def ensure_space(needed_pt: float) -> None:
        nonlocal page, current_y
        if current_y + needed_pt > max_y:
            page = doc.new_page(width=page_width, height=page_height)
            current_y = policy.top_y_pt

    header = document.get("header", {})
    candidate_name = header.get("name", "CANDIDATE NAME").strip().upper()
    headline = header.get("title", "").strip()
    email = header.get("email", "").strip()
    phone = header.get("phone", "").strip()
    location = header.get("location", "").strip()
    links = header.get("links", [])

    # 1. Candidate Name (Header)
    name_size = policy.name_size_pt
    name_w = fitz.get_text_length(candidate_name, fontname=font_bold, fontsize=name_size)
    name_x = (page_width - name_w) / 2.0
    page.insert_text(
        fitz.Point(name_x, current_y + name_size * policy.body_line_baseline_scale),
        candidate_name,
        fontname=font_bold,
        fontsize=name_size,
        color=accent_rgb
    )
    current_y += name_size + policy.name_spacing_pt

    # 2. Professional Headline / Target Role
    if headline:
        head_size = policy.headline_size_pt
        head_w = fitz.get_text_length(headline, fontname=font_bold, fontsize=head_size)
        head_x = (page_width - head_w) / 2.0
        page.insert_text(
            fitz.Point(head_x, current_y + head_size * policy.body_line_baseline_scale),
            headline,
            fontname=font_bold,
            fontsize=head_size,
            color=(0.0, 0.0, 0.0)
        )
        current_y += head_size + policy.headline_spacing_pt

    # 3. Contact Details Line
    contact_parts = []
    if phone: contact_parts.append(phone)
    if email: contact_parts.append(email)
    if location and location.lower() not in (headline.lower() if headline else ""):
        contact_parts.append(location)
    contact_parts.extend(["LinkedIn", "GitHub", "Portfolio"])

    if contact_parts:
        contact_line = " | ".join(contact_parts)
        contact_size = policy.contact_size_pt
        c_w = fitz.get_text_length(contact_line, fontname=font_reg, fontsize=contact_size)
        c_x = (page_width - c_w) / 2.0
        page.insert_text(
            fitz.Point(c_x, current_y + contact_size * policy.body_line_baseline_scale),
            contact_line,
            fontname=font_reg,
            fontsize=contact_size,
            color=(0.0, 0.0, 0.0)
        )
        current_y += contact_size + policy.contact_spacing_pt

    # 4. Sections
    sections = document.get("sections", [])
    for sec in sections:
        sec_title = sec.get("title", "").strip().upper()
        if not sec_title:
            continue

        ensure_space(policy.section_ensure_space_pt)
        sec_size = policy.section_title_size_pt

        # Section Heading
        page.insert_text(
            fitz.Point(margin_left, current_y + sec_size * policy.body_line_baseline_scale),
            sec_title,
            fontname=font_bold,
            fontsize=sec_size,
            color=accent_rgb
        )
        current_y += sec_size + policy.section_title_spacing_pt

        # Horizontal Divider Line (Margin to Margin)
        page.draw_line(
            fitz.Point(margin_left, current_y),
            fitz.Point(page_width - margin_right, current_y),
            color=accent_rgb,
            width=policy.divider_width_pt
        )
        current_y += policy.divider_spacing_pt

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
                ensure_space(policy.block_ensure_space_pt)
                b_size = policy.block_header_size_pt

                # Left side: Role & Company
                if role and company:
                    left_w_role = fitz.get_text_length(role, fontname=font_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * policy.body_line_baseline_scale), role, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))
                    dash_str = " — "
                    dash_w = fitz.get_text_length(dash_str, fontname=font_reg, fontsize=b_size)
                    page.insert_text(fitz.Point(margin_left + left_w_role, current_y + b_size * policy.body_line_baseline_scale), dash_str, fontname=font_reg, fontsize=b_size, color=(0.0, 0.0, 0.0))
                    page.insert_text(fitz.Point(margin_left + left_w_role + dash_w, current_y + b_size * policy.body_line_baseline_scale), company, fontname=font_italic, fontsize=b_size, color=(0.0, 0.0, 0.0))
                elif role:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * policy.body_line_baseline_scale), role, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))
                elif company:
                    page.insert_text(fitz.Point(margin_left, current_y + b_size * policy.body_line_baseline_scale), company, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))

                # Right side: Period / Date (Right-aligned)
                if period:
                    per_w = fitz.get_text_length(period, fontname=font_bold, fontsize=b_size)
                    page.insert_text(fitz.Point(page_width - margin_right - per_w, current_y + b_size * policy.body_line_baseline_scale), period, fontname=font_bold, fontsize=b_size, color=(0.0, 0.0, 0.0))

                current_y += b_size + policy.block_header_spacing_pt

            # Lines / Bullets
            bullet_indent = policy.bullet_indent_pt
            avail_w = content_width - bullet_indent - policy.bullet_wrap_padding_pt
            body_sz = policy.body_font_size_pt

            lines = blk.get("lines", [])
            for line_item in lines:
                txt = line_item.get("text", "").strip()
                if not txt:
                    continue

                is_skills_sec = "skill" in sec_title.lower()
                is_summary_sec = "summary" in sec_title.lower()

                wrapped = _wrap_text(txt, font_reg, body_sz, avail_w if (not is_summary_sec) else content_width)
                for l_idx, w_line in enumerate(wrapped):
                    ensure_space(policy.body_line_ensure_space_pt)
                    y_baseline = current_y + policy.body_baseline_ref_pt * policy.body_line_baseline_scale

                    if not is_summary_sec:
                        # Draw bullet on first line of item
                        if l_idx == 0:
                            page.insert_text(fitz.Point(margin_left + 1.0, y_baseline), "•", fontname=font_bold, fontsize=body_sz, color=(0.0, 0.0, 0.0))

                        # Highlight key category in Skills (bold before colon)
                        if is_skills_sec and l_idx == 0 and ":" in w_line:
                            prefix, rest = w_line.split(":", 1)
                            prefix_with_colon = prefix + ":"
                            pw = fitz.get_text_length(prefix_with_colon, fontname=font_bold, fontsize=body_sz)
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), prefix_with_colon, fontname=font_bold, fontsize=body_sz, color=(0.0, 0.0, 0.0))
                            page.insert_text(fitz.Point(margin_left + bullet_indent + pw + 3.0, y_baseline), rest.strip(), fontname=font_reg, fontsize=body_sz, color=(0.0, 0.0, 0.0))
                        else:
                            page.insert_text(fitz.Point(margin_left + bullet_indent, y_baseline), w_line, fontname=font_reg, fontsize=body_sz, color=(0.0, 0.0, 0.0))
                    else:
                        page.insert_text(fitz.Point(margin_left, y_baseline), w_line, fontname=font_reg, fontsize=body_sz, color=(0.0, 0.0, 0.0))

                    current_y += policy.body_line_advance_pt

            current_y += policy.block_after_spacing_pt

        current_y += policy.section_after_spacing_pt

    # Set metadata
    doc.set_metadata({
        "title": f"{candidate_name} Resume",
        "author": candidate_name,
        "creator": policy.creator_label,
        "producer": policy.producer_label,
    })

    pdf_bytes = doc.tobytes(deflate=True, clean=True)
    doc.close()
    return pdf_bytes
