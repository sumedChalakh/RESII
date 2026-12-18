"""
Lightweight typo-tolerant fallback retrieval for RESII job search.

Activates ONLY when exact FTS5 retrieval yields insufficient results (`< min_results`).
Combines:
1. Controlled typo & abbreviation correction against indexed/canonical vocabulary
2. SQLite FTS5 `trigram` matching strictly over `(job_title, company_name, skills_text)`
   (explicitly avoiding full `description` prose to prevent noisy false positives)
"""

from __future__ import annotations

import difflib
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from api.jobs_engine.search.backend import CandidateProjection, SearchFilters, SqliteFts5Backend
from api.jobs_engine.search.query_parser import ParsedSearchQuery, parse_search_query
from api.jobs_engine.taxonomy import FUNCTION_CATALOG, INDUSTRY_CATALOG, SKILL_ALIAS_TO_CANONICAL

_KNOWN_TYPOS: Dict[str, str] = {
    "machne": "machine",
    "mchine": "machine",
    "lerning": "learning",
    "learing": "learning",
    "pythn": "python",
    "pyton": "python",
    "genarative": "generative",
    "generatve": "generative",
    "enginere": "engineer",
    "enginer": "engineer",
    "engneer": "engineer",
    "devloper": "developer",
    "developr": "developer",
    "develper": "developer",
    "scintist": "scientist",
    "scienst": "scientist",
    "analst": "analyst",
    "anaylst": "analyst",
    "kubernets": "kubernetes",
    "kuberntes": "kubernetes",
    "dockr": "docker",
    "postgress": "postgres",
    "postgresql": "postgresql",
    "typescrpt": "typescript",
    "javascrpt": "javascript",
    "langchan": "langchain",
    "langraph": "langgraph",
    "pytorch": "pytorch",
    "tensorflw": "tensorflow",
    "internshp": "internship",
    "intrn": "intern",
    "banglore": "bangalore",
    "bengluru": "bengaluru",
}

_BASE_VOCAB: Set[str] = {
    "ai", "ml", "nlp", "llm", "llms", "rag", "genai", "generative", "machine", "learning",
    "deep", "reinforcement", "computer", "vision", "data", "science", "scientist",
    "engineer", "engineering", "developer", "architect", "analyst", "analytics",
    "research", "researcher", "applied", "intern", "internship", "fresher", "entry",
    "junior", "associate", "senior", "staff", "principal", "lead", "director", "manager",
    "backend", "frontend", "fullstack", "software", "platform", "infrastructure",
    "devops", "cloud", "security", "cybersecurity", "product", "mobile", "android", "ios",
    "remote", "hybrid", "onsite", "india", "bengaluru", "bangalore", "mumbai", "pune",
    "hyderabad", "delhi", "chennai", "noida", "gurugram", "nagpur",
}
for _alias, _canon in SKILL_ALIAS_TO_CANONICAL.items():
    for _tok in re.findall(r"[a-z0-9]+", f"{_alias} {_canon}".lower()):
        if len(_tok) >= 2:
            _BASE_VOCAB.add(_tok)
for _lbl in list(FUNCTION_CATALOG.values()) + list(INDUSTRY_CATALOG.values()):
    for _tok in re.findall(r"[a-z0-9]+", _lbl.lower()):
        if len(_tok) >= 2:
            _BASE_VOCAB.add(_tok)

# TTL cache of DB vocabulary per bind URL so we don't scan titles on every request
_DB_VOCAB_CACHE: Dict[str, Tuple[float, Set[str]]] = {}
_VOCAB_TTL_SECONDS = 300.0


def _get_vocabulary(db: Session) -> Set[str]:
    key = str(db.bind.url) if db.bind else "default"
    now = time.monotonic()
    cached = _DB_VOCAB_CACHE.get(key)
    if cached and (now - cached[0]) < _VOCAB_TTL_SECONDS:
        return cached[1]

    vocab = set(_BASE_VOCAB)
    try:
        rows = db.execute(
            text(
                "SELECT job_title, company_name FROM job_listings "
                "WHERE is_active = TRUE LIMIT 2000"
            )
        ).fetchall()
        for title, comp in rows:
            for tok in re.findall(r"[a-z0-9]+", f"{title or ''} {comp or ''}".lower()):
                if len(tok) >= 3:
                    vocab.add(tok)
    except Exception:
        pass

    _DB_VOCAB_CACHE[key] = (now, vocab)
    return vocab


def _correct_single_token(token: str, vocab: Set[str]) -> Tuple[str, bool]:
    tl = token.lower()
    if tl in _KNOWN_TYPOS:
        return _KNOWN_TYPOS[tl], True
    if tl in vocab or len(tl) < 4:
        return token, False

    # Prefer candidates with same starting character when length >= 5, else full vocab
    candidates = [w for w in vocab if abs(len(w) - len(tl)) <= 2]
    matches = difflib.get_close_matches(tl, candidates, n=3, cutoff=0.75)
    if not matches:
        return token, False

    # Prefer a match sharing the first character if close
    for m in matches:
        if m[0] == tl[0]:
            return m, True
    return matches[0], True


def correct_search_query(raw_query: str, db: Session) -> Tuple[str, bool]:
    """
    Produces a typo-corrected query string preserving exclusions (`-term`) and `OR`/`AND`
    operators cleanly. Returns `(corrected_query, changed)`.
    """
    vocab = _get_vocabulary(db)
    parts = re.findall(r'-?"[^"]*"|\S+', raw_query.strip())
    out: List[str] = []
    changed = False

    for part in parts:
        if part in ("OR", "AND") or part.startswith("-"):
            out.append(part)
            continue
        if part.startswith('"') and part.endswith('"') and len(part) >= 2:
            inner_words = part[1:-1].split()
            new_words = []
            for w in inner_words:
                cw, ch = _correct_single_token(w, vocab)
                if ch:
                    changed = True
                new_words.append(cw)
            out.append('"' + " ".join(new_words) + '"')
            continue

        # Only correct plain alphanumeric words
        if re.fullmatch(r"[A-Za-z0-9]+", part):
            cw, ch = _correct_single_token(part, vocab)
            if ch:
                changed = True
            out.append(cw)
        else:
            out.append(part)

    return " ".join(out), changed


def _build_trigram_expr(parsed: ParsedSearchQuery) -> Optional[str]:
    """Builds a safe FTS5 trigram query from positive tokens (>= 3 chars)."""
    tokens: List[str] = []
    for phrase in parsed.phrases:
        for w in phrase.split():
            if len(w) >= 3:
                tokens.append(w)
    for term in parsed.terms:
        if len(term) >= 3:
            tokens.append(term)

    if not tokens:
        return None

    # Use 3-4 char prefix/core chunks for trigram matching when word >= 5 chars
    clauses: List[str] = []
    for tok in tokens[:4]:
        safe = tok.replace('"', "")
        if len(safe) >= 5:
            clauses.append(f'("{safe[:4]}" OR "{safe[-4:]}")')
        else:
            clauses.append(f'"{safe}"')
    return " OR ".join(clauses)


@dataclass
class FuzzyFallbackResult:
    candidates: List[CandidateProjection] = field(default_factory=list)
    corrected_text: Optional[str] = None
    fuzzy_used: bool = False
    trigram_used: bool = False


def run_fuzzy_fallback(
    db: Session,
    backend: SqliteFts5Backend,
    parsed_query: ParsedSearchQuery,
    filters: Optional[SearchFilters] = None,
    existing_candidates: Optional[List[CandidateProjection]] = None,
    min_results: int = 3,
) -> FuzzyFallbackResult:
    """
    Runs lightweight typo correction + optional trigram fallback when exact retrieval
    yields fewer than `min_results` matches.
    """
    current = list(existing_candidates or [])
    if len(current) >= min_results or parsed_query.is_empty or parsed_query.is_pure_exclusion:
        return FuzzyFallbackResult(candidates=current, fuzzy_used=False)

    seen_ids = {c.id for c in current}
    corrected_text: Optional[str] = None
    fuzzy_used = False
    trigram_used = False

    # 1. Token typo correction -> re-run exact FTS5 over corrected query
    corr_str, changed = correct_search_query(parsed_query.raw_query, db)
    if changed and corr_str.lower() != parsed_query.raw_query.lower():
        corr_parsed = parse_search_query(corr_str)
        corr_cands, _ = backend.fetch_candidates(db, corr_parsed, filters=filters)
        if corr_cands:
            corrected_text = corr_str
            fuzzy_used = True
            for c in corr_cands:
                if c.id not in seen_ids:
                    seen_ids.add(c.id)
                    current.append(c)

    # 2. If still below threshold, query trigram table (title/company/skills only)
    if len(current) < min_results and hasattr(backend, "search_trigram"):
        tri_expr = _build_trigram_expr(parse_search_query(corrected_text) if corrected_text else parsed_query)
        if tri_expr:
            tri_cands = backend.search_trigram(db, tri_expr, filters=filters, limit=100)
            if tri_cands:
                # Filter out excluded terms on title/company for safety
                ex_lowers = [e.lower() for e in (parsed_query.excluded_phrases + parsed_query.excluded_terms)]
                for c in tri_cands:
                    if c.id in seen_ids:
                        continue
                    hc = f"{c.job_title} {c.company_name}".lower()
                    if any(ex in hc for ex in ex_lowers):
                        continue
                    seen_ids.add(c.id)
                    current.append(c)
                    trigram_used = True
                    fuzzy_used = True

    return FuzzyFallbackResult(
        candidates=current,
        corrected_text=corrected_text,
        fuzzy_used=fuzzy_used,
        trigram_used=trigram_used,
    )
