"""
Versioned Resume Rendering & Document Layout Policy (PDF & DOCX).

Centralizes standard paper geometry, typography sizes, spacing, margins, and
fallback visual tokens; per-template accents and fonts are stored in the DB
`template_catalog` table and resolved through `api/repositories/business_data.py`.
"""

from dataclasses import dataclass
from typing import Tuple

POLICY_VERSION: str = "2026.1"


@dataclass(frozen=True)
class PDFLayoutPolicy:
    policy_version: str = POLICY_VERSION
    default_template_id: str = "authentic_original"
    page_width_pt: float = 595.28   # A4 width in pt
    page_height_pt: float = 841.89  # A4 height in pt
    margin_left_pt: float = 28.0
    margin_right_pt: float = 28.0
    top_y_pt: float = 16.0
    bottom_margin_pt: float = 15.0

    name_size_pt: float = 18.0
    name_spacing_pt: float = 3.0
    headline_size_pt: float = 9.0
    headline_spacing_pt: float = 2.5
    contact_size_pt: float = 9.0
    contact_spacing_pt: float = 8.0
    section_ensure_space_pt: float = 18.0
    section_title_size_pt: float = 10.2
    section_title_spacing_pt: float = 2.0
    divider_width_pt: float = 0.7
    divider_spacing_pt: float = 4.5
    block_ensure_space_pt: float = 12.0
    block_header_size_pt: float = 9.0
    block_header_spacing_pt: float = 2.5
    bullet_indent_pt: float = 10.0
    bullet_wrap_padding_pt: float = 2.0
    body_font_size_pt: float = 8.5
    body_line_ensure_space_pt: float = 11.5
    body_line_baseline_scale: float = 0.8
    body_baseline_ref_pt: float = 9.0
    body_line_advance_pt: float = 7.8
    block_after_spacing_pt: float = 1.0
    section_after_spacing_pt: float = 1.5

    fallback_accent_rgb: Tuple[float, float, float] = (31 / 255.0, 77 / 255.0, 121 / 255.0)
    fallback_font_reg: str = "tiro"
    fallback_font_bold: str = "tibo"
    fallback_font_italic: str = "tiit"
    creator_label: str = "RESII Real Resume Document Engine"
    producer_label: str = "PyMuPDF"


DEFAULT_PDF_LAYOUT_POLICY = PDFLayoutPolicy()


@dataclass(frozen=True)
class DOCXLayoutPolicy:
    policy_version: str = POLICY_VERSION
    default_template_id: str = "classic_spruce"
    default_margin_mm: int = 18
    fallback_accent_rgb: Tuple[int, int, int] = (15, 76, 58)

    name_font_pt: float = 20.0
    name_space_before_pt: float = 0.0
    name_space_after_pt: float = 2.0
    name_color_rgb: Tuple[int, int, int] = (25, 25, 25)

    headline_font_pt: float = 11.0
    headline_space_before_pt: float = 0.0
    headline_space_after_pt: float = 4.0

    contact_font_pt: float = 9.5
    contact_space_before_pt: float = 0.0
    contact_space_after_pt: float = 10.0
    contact_color_rgb: Tuple[int, int, int] = (90, 90, 90)
    contact_max_links: int = 2

    section_font_pt: float = 11.5
    section_space_before_pt: float = 10.0
    section_space_after_pt: float = 3.0

    block_space_before_pt: float = 4.0
    block_space_after_pt: float = 2.0
    role_font_pt: float = 10.0
    role_color_rgb: Tuple[int, int, int] = (25, 25, 25)
    company_font_pt: float = 10.0
    company_color_rgb: Tuple[int, int, int] = (50, 50, 50)
    meta_font_pt: float = 9.0
    meta_color_rgb: Tuple[int, int, int] = (100, 100, 100)

    bullet_font_pt: float = 9.5
    bullet_space_before_pt: float = 1.0
    bullet_space_after_pt: float = 1.0
    bullet_color_rgb: Tuple[int, int, int] = (40, 40, 40)


DEFAULT_DOCX_LAYOUT_POLICY = DOCXLayoutPolicy()
