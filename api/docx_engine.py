import io
from typing import Dict, Any, List
import docx
from docx.shared import Pt, Mm, RGBColor, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from api.db import SessionLocal
from api.repositories.business_data import get_template_spec
from api.policy.layout import DEFAULT_DOCX_LAYOUT_POLICY, DOCXLayoutPolicy


def _load_docx_template_style(template_id: str, policy: DOCXLayoutPolicy) -> Dict[str, Any]:
    with SessionLocal() as db:
        spec = get_template_spec(db, template_id) or get_template_spec(db, policy.default_template_id)
    if spec:
        r, g, b = spec["docx_accent_rgb"]
        return {
            "accent": RGBColor(int(r), int(g), int(b)),
            "margin_mm": int(spec["docx_margin_mm"]),
        }
    r, g, b = policy.fallback_accent_rgb
    return {
        "accent": RGBColor(int(r), int(g), int(b)),
        "margin_mm": policy.default_margin_mm,
    }


def generate_docx(
    document: Dict[str, Any],
    template_id: str = DEFAULT_DOCX_LAYOUT_POLICY.default_template_id,
    policy: DOCXLayoutPolicy = DEFAULT_DOCX_LAYOUT_POLICY,
) -> bytes:
    """
    Renders the structured document tree into a genuine DOCX document using python-docx.
    Configures document margins, headings with template accent colors, role blocks, and bullet lists.
    """
    style = _load_docx_template_style(template_id, policy)
    accent_rgb = style["accent"]
    margin_mm = style["margin_mm"]

    doc = docx.Document()

    # Set page margins
    for section in doc.sections:
        section.top_margin = Mm(margin_mm)
        section.bottom_margin = Mm(margin_mm)
        section.left_margin = Mm(margin_mm)
        section.right_margin = Mm(margin_mm)

    header = document.get("header", {})
    candidate_name = header.get("name", "Candidate").strip()
    headline = header.get("title", "").strip()
    email = header.get("email", "").strip()
    phone = header.get("phone", "").strip()
    location = header.get("location", "").strip()
    links = header.get("links", [])

    # 1. Candidate Name (Heading 1)
    h1 = doc.add_paragraph()
    h1.alignment = WD_ALIGN_PARAGRAPH.CENTER
    h1.paragraph_format.space_before = Pt(policy.name_space_before_pt)
    h1.paragraph_format.space_after = Pt(policy.name_space_after_pt)
    run_name = h1.add_run(candidate_name)
    run_name.font.size = Pt(policy.name_font_pt)
    run_name.bold = True
    run_name.font.color.rgb = RGBColor(*policy.name_color_rgb)

    # 2. Professional Headline / Title
    if headline:
        p_title = doc.add_paragraph()
        p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_title.paragraph_format.space_before = Pt(policy.headline_space_before_pt)
        p_title.paragraph_format.space_after = Pt(policy.headline_space_after_pt)
        run_title = p_title.add_run(headline)
        run_title.font.size = Pt(policy.headline_font_pt)
        run_title.italic = True
        run_title.font.color.rgb = accent_rgb

    # 3. Contact Info
    contact_parts = []
    if email:
        contact_parts.append(email)
    if phone:
        contact_parts.append(phone)
    if location:
        contact_parts.append(location)
    for lk in links[:policy.contact_max_links]:
        contact_parts.append(lk)

    if contact_parts:
        p_contact = doc.add_paragraph()
        p_contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_contact.paragraph_format.space_before = Pt(policy.contact_space_before_pt)
        p_contact.paragraph_format.space_after = Pt(policy.contact_space_after_pt)
        run_contact = p_contact.add_run("  •  ".join(contact_parts))
        run_contact.font.size = Pt(policy.contact_font_pt)
        run_contact.font.color.rgb = RGBColor(*policy.contact_color_rgb)

    # 4. Sections
    sections = document.get("sections", [])
    for sec in sections:
        sec_title = sec.get("title", "").strip().upper()
        h2 = doc.add_paragraph()
        h2.paragraph_format.space_before = Pt(policy.section_space_before_pt)
        h2.paragraph_format.space_after = Pt(policy.section_space_after_pt)
        run_sec = h2.add_run(sec_title)
        run_sec.font.size = Pt(policy.section_font_pt)
        run_sec.bold = True
        run_sec.font.color.rgb = accent_rgb

        for blk in sec.get("blocks", []):
            role = blk.get("role", "").strip()
            company = blk.get("company", "").strip()
            period = blk.get("period", "").strip()
            location = blk.get("location", "").strip()

            has_header = bool(role or company or period)
            if has_header:
                p_blk = doc.add_paragraph()
                p_blk.paragraph_format.space_before = Pt(policy.block_space_before_pt)
                p_blk.paragraph_format.space_after = Pt(policy.block_space_after_pt)

                if role:
                    r_role = p_blk.add_run(role)
                    r_role.bold = True
                    r_role.font.size = Pt(policy.role_font_pt)
                    r_role.font.color.rgb = RGBColor(*policy.role_color_rgb)

                if company:
                    sep = " — " if role else ""
                    r_comp = p_blk.add_run(f"{sep}{company}")
                    r_comp.font.size = Pt(policy.company_font_pt)
                    r_comp.font.color.rgb = RGBColor(*policy.company_color_rgb)

                right_parts = [p for p in [period, location] if p]
                if right_parts:
                    r_meta = p_blk.add_run(f"  |  {' | '.join(right_parts)}")
                    r_meta.italic = True
                    r_meta.font.size = Pt(policy.meta_font_pt)
                    r_meta.font.color.rgb = RGBColor(*policy.meta_color_rgb)

            for line_item in blk.get("lines", []):
                bullet_raw = line_item.get("text", "").strip()
                if not bullet_raw:
                    continue

                p_bullet = doc.add_paragraph(style='List Bullet')
                p_bullet.paragraph_format.space_before = Pt(policy.bullet_space_before_pt)
                p_bullet.paragraph_format.space_after = Pt(policy.bullet_space_after_pt)
                r_bullet = p_bullet.add_run(bullet_raw)
                r_bullet.font.size = Pt(policy.bullet_font_pt)
                r_bullet.font.color.rgb = RGBColor(*policy.bullet_color_rgb)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
