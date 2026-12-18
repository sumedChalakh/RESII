import re
import html
from html.parser import HTMLParser
from typing import List, Optional, Tuple, Dict, Any

from api.jobs_engine.taxonomy import (
    CANONICAL_SKILL_LIST,
    classify_job_functions,
    classify_job_industries,
    extract_posting_metadata,
    extract_skills_from_text,
    normalize_location_fields,
    normalize_skill_list,
)

# Canonical Technical Skills Lexicon (derived from centralized taxonomy)
TECH_SKILLS_LEXICON = list(CANONICAL_SKILL_LIST)


class _TextExtractingParser(HTMLParser):
    """
    Robust, injection-safe HTML-to-plain-text extractor using Python's stdlib HTMLParser.
    Eliminates catastrophic regex backtracking and cleans nested markup safely.
    """
    BLOCK_TAGS = {"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.pieces: List[str] = []

    def handle_data(self, data: str):
        if data:
            self.pieces.append(data)

    def handle_starttag(self, tag: str, attrs):
        if tag.lower() in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def handle_endtag(self, tag: str):
        if tag.lower() in self.BLOCK_TAGS:
            self.pieces.append("\n")

    def get_text(self) -> str:
        raw = "".join(self.pieces)
        decoded = html.unescape(raw)
        lines = [line.strip() for line in decoded.splitlines()]
        clean = "\n".join(l for l in lines if l)
        return clean.strip()

def strip_html(html_str: Optional[str]) -> str:
    """Removes HTML tags and unescapes HTML entities safely using stdlib HTMLParser."""
    if not html_str:
        return ""
    try:
        parser = _TextExtractingParser()
        parser.feed(html_str)
        parser.close()
        text = parser.get_text()
        if text:
            return text
    except Exception:
        pass
    # Safe fallback if parser encounters malformed edge cases
    text = re.sub(r'<[^>]+>', ' ', html_str)
    text = html.unescape(text)
    return " ".join(text.split()).strip()


def extract_skills(text: str) -> List[str]:
    """Extracts normalized technical skills found explicitly in text using boundary-safe matching."""
    return extract_skills_from_text(text)


def infer_workplace_type(title: str, location: str, text: str) -> str:
    """Infers workplace type: remote, hybrid, or on_site."""
    combined = f"{title} {location} {text[:500]}".lower()
    if re.search(r"\b(remote|anywhere|work from home|wfh)\b", combined):
        return "remote"
    if re.search(r"\b(hybrid|flexible)\b", combined):
        return "hybrid"
    return "on_site"


def infer_experience_level(title: str, text: str) -> str:
    """
    Infers experience level using strict word-boundary rules and title-first precedence
    to avoid false positives (e.g. 'internal' or 'international' matching 'intern').
    """
    title_l = (title or "").lower()
    body_l = (text or "")[:600].lower()

    # 1. Title-level signals (highest confidence)
    if re.search(r"\b(intern|internship|internships|co-op|coop)\b", title_l):
        return "internship"
    if re.search(r"\b(director|vp|vice president|head of)\b", title_l):
        return "director"
    if re.search(r"\b(principal|architect|staff)\b", title_l):
        return "lead"
    if re.search(r"\b(senior|sr\.?|lead)\b", title_l):
        return "senior"
    if re.search(r"\b(fresher|graduate|entry[\s-]level|new grad)\b", title_l):
        return "fresher"
    if re.search(r"\b(0-2|1-2|1-3|0 to 2|1 to 2)\b", f"{title_l} {body_l}"):
        return "0-2 yrs"
    if re.search(r"\b(junior|jr\.?)\b", title_l):
        return "entry_level"
    if re.search(r"\bassociate\b", title_l):
        return "associate"

    # 2. Body-level fallback signals (strict boundaries)
    if re.search(r"\b(internship|co-op|summer intern|winter intern)\b", body_l):
        return "internship"
    if re.search(r"\b(principal|architect|staff)\b", body_l):
        return "lead"
    if re.search(r"\b(senior|5\+|6\+|7\+|8\+)\b", body_l):
        return "senior"
    if re.search(r"\b(fresher|graduate|entry[\s-]level|new grad)\b", body_l):
        return "fresher"
    if re.search(r"\b(junior|associate)\b", body_l):
        return "entry_level"
    return "mid"


def infer_employment_type(title: str, text: str) -> str:
    """Infers employment type: internship, co_op, apprenticeship, contract, part_time, full_time."""
    title_l = (title or "").lower()
    body_l = (text or "")[:500].lower()
    combined = f"{title_l} {body_l}"

    if re.search(r"\b(co-op|coop)\b", title_l):
        return "co_op"
    if re.search(r"\b(apprentice|apprenticeship)\b", title_l):
        return "apprenticeship"
    if re.search(r"\b(intern|internship|internships)\b", title_l) or re.search(r"\b(internship|summer intern)\b", body_l):
        return "internship"
    if re.search(r"\b(contract|freelance|contractor)\b", combined):
        return "contract"
    if re.search(r"\b(part-time|part time)\b", combined):
        return "part_time"
    return "full_time"


def parse_salary(
    raw_min: Optional[Any],
    raw_max: Optional[Any],
    currency: Optional[str] = None,
    text: Optional[str] = None
) -> Tuple[Optional[float], Optional[float], Optional[str], Optional[str]]:
    """Standardizes salary figures and formatted display string."""
    s_min = None
    s_max = None
    curr = currency or "INR"

    if raw_min is not None:
        try:
            s_min = float(raw_min)
        except (ValueError, TypeError):
            pass

    if raw_max is not None:
        try:
            s_max = float(raw_max)
        except (ValueError, TypeError):
            pass

    # If salary was not provided in structured fields, try parsing from text
    if s_min is None and s_max is None and text:
        # Match e.g. ₹15,00,000 - ₹25,00,000 or $120,000 - $180,000
        inr_match = re.search(r'(?:₹|INR|Rs\.?)\s*([\d,]+(?:\.\d+)?)\s*(?:-|to)\s*(?:₹|INR|Rs\.?)?\s*([\d,]+(?:\.\d+)?)', text)
        usd_match = re.search(r'\$\s*([\d,]+)\s*(?:-|to)\s*\$?\s*([\d,]+)', text)
        if inr_match:
            try:
                curr = "INR"
                s_min = float(inr_match.group(1).replace(",", ""))
                s_max = float(inr_match.group(2).replace(",", ""))
            except ValueError:
                pass
        elif usd_match:
            try:
                curr = "USD"
                s_min = float(usd_match.group(1).replace(",", ""))
                s_max = float(usd_match.group(2).replace(",", ""))
            except ValueError:
                pass

    formatted = None
    if s_min is not None and s_max is not None:
        if curr == "INR":
            # Format in Indian Lakhs if >= 100,000
            if s_min >= 100000:
                formatted = f"₹{s_min/100000:.1f}L – ₹{s_max/100000:.1f}L/yr"
            else:
                formatted = f"₹{s_min:,.0f} – ₹{s_max:,.0f}"
        elif curr == "USD":
            formatted = f"${s_min/1000:.0f}k – ${s_max/1000:.0f}k/yr"
        else:
            formatted = f"{curr} {s_min:,.0f} – {s_max:,.0f}"
    elif s_min is not None:
        formatted = f"From {curr} {s_min:,.0f}"
    elif s_max is not None:
        formatted = f"Up to {curr} {s_max:,.0f}"

    return s_min, s_max, curr, formatted


def enrich_normalized_job(norm: Dict[str, Any]) -> Dict[str, Any]:
    """
    Uniformly enriches a connector's normalized job dict with Phase 3 taxonomy fields:
    - normalized `country`, `state`, `city`
    - `functions`, `industries`, `normalized_skills`
    - optional `internship_duration`, `is_paid`, `degree_requirements`,
      `graduation_batch`, `visa_sponsorship` (None/[] when unknown)
    """
    title = norm.get("job_title") or ""
    desc = norm.get("description") or ""
    dept = norm.get("department")
    company_name = norm.get("company_name")

    country, state, city = normalize_location_fields(
        norm.get("location"),
        raw_country=norm.get("country"),
        existing_city=norm.get("city"),
    )
    norm["country"] = country
    norm["state"] = state
    if city:
        norm["city"] = city

    req_norm = normalize_skill_list(norm.get("required_skills"))
    pref_norm = normalize_skill_list(norm.get("preferred_skills"))
    extracted = extract_skills_from_text(f"{title} {desc[:2000]}")
    combined_skills = normalize_skill_list(req_norm + pref_norm + extracted)

    norm["normalized_skills"] = combined_skills

    functions = classify_job_functions(
        title=title,
        department=dept,
        skills=combined_skills,
        description=desc,
    )
    industries = classify_job_industries(
        title=title,
        company_name=company_name,
        department=dept,
        description=desc,
        functions=functions,
    )
    norm["functions"] = functions
    norm["industries"] = industries

    meta = extract_posting_metadata(title, desc)
    if meta["is_paid"] is None and (norm.get("salary_min") is not None or norm.get("salary_max") is not None):
        meta["is_paid"] = True
    norm["internship_duration"] = meta["internship_duration"]
    norm["is_paid"] = meta["is_paid"]
    norm["degree_requirements"] = meta["degree_requirements"]
    norm["graduation_batch"] = meta["graduation_batch"]
    norm["visa_sponsorship"] = meta["visa_sponsorship"]
    return norm
