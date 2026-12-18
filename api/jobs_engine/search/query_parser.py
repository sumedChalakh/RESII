"""
Safe Simplify-style job search query parser for FTS5 and SQL fallback retrieval.

Supports:
- Plain keyword terms (implicit AND): `AI Engineer`, `Python RAG`
- Quoted exact phrases: `"Machine Learning Engineer"`, `"Data Scientist" Python`
- Exclusion terms and phrases: `-Senior`, `-"Staff Engineer"`
- Explicit boolean operators: `AI OR ML`, `"AI Engineer" OR "ML Engineer"`, `Python AND FastAPI`
- Safe escaping/quoting against FTS5 syntax injection (`*`, `:`, `^`, `(`, `)`, `+`, `#`, etc.)
- Graceful fallback for unbalanced quotes, dangling operators, or punctuation-only queries
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# Characters that have special meaning in FTS5 or break raw token parsing.
# Inside double-quoted FTS5 string literals ("..."), only '"' itself needs escaping ('""'),
# while tokenizer separators (+, #, ., /, -, etc.) are normalized safely.
_SAFE_TOKEN_CHARS_RE = re.compile(r"[^\w]+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class QueryClause:
    """A single positive search clause or OR-alternatives group."""
    # Each element in `alternatives` is a (text, is_phrase) pair.
    alternatives: Tuple[Tuple[str, bool], ...] = field(default_factory=tuple)


@dataclass
class ParsedSearchQuery:
    """Structured representation of a parsed search query."""
    raw_query: str
    clauses: List[QueryClause] = field(default_factory=list)
    terms: List[str] = field(default_factory=list)
    phrases: List[str] = field(default_factory=list)
    excluded_terms: List[str] = field(default_factory=list)
    excluded_phrases: List[str] = field(default_factory=list)
    or_groups: List[List[str]] = field(default_factory=list)
    fts_expression: Optional[str] = None
    is_empty: bool = True
    is_pure_exclusion: bool = False
    fallback_used: bool = False
    warnings: List[str] = field(default_factory=list)

    @property
    def has_positive_criteria(self) -> bool:
        return bool(self.clauses)

    @property
    def all_positive_tokens(self) -> List[str]:
        return list(dict.fromkeys(self.phrases + self.terms))


def _sanitize_fts_text(text: str) -> str:
    """
    Normalizes raw user text into safe space-separated alphanumeric/underscore tokens
    suitable for quoting inside an FTS5 string literal.
    """
    if not text:
        return ""
    cleaned = _SAFE_TOKEN_CHARS_RE.sub(" ", text)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _fts_quote(text: str) -> str:
    """Quotes an already-sanitized string as an FTS5 string literal."""
    escaped = text.replace('"', '""')
    return f'"{escaped}"'


def _tokenize_raw_query(raw: str) -> Tuple[List[Tuple[str, str, bool]], bool, List[str]]:
    """
    Lexes raw query into `(kind, value, is_phrase)` tokens where `kind` is one of:
    - 'POS': positive term or phrase
    - 'NEG': excluded term or phrase
    - 'AND': explicit AND operator
    - 'OR': explicit OR operator
    """
    tokens: List[Tuple[str, str, bool]] = []
    warnings: List[str] = []
    fallback_used = False

    n = len(raw)
    i = 0

    while i < n:
        ch = raw[i]
        if ch.isspace():
            i += 1
            continue

        negated = False
        if ch == "-":
            # Check if '-' is a negation prefix (preceded by start or whitespace, and followed by non-space)
            if i + 1 < n and not raw[i + 1].isspace():
                negated = True
                i += 1
                ch = raw[i]
            else:
                # Dangling hyphen
                fallback_used = True
                warnings.append("ignored_dangling_hyphen")
                i += 1
                continue

        if ch == '"':
            end = raw.find('"', i + 1)
            if end == -1:
                # Unbalanced quote: treat rest of string cleanly and flag fallback
                phrase_raw = raw[i + 1 :]
                i = n
                fallback_used = True
                warnings.append("unbalanced_quote")
            else:
                phrase_raw = raw[i + 1 : end]
                i = end + 1

            sanitized = _sanitize_fts_text(phrase_raw)
            if sanitized:
                tokens.append(("NEG" if negated else "POS", sanitized, True))
            else:
                fallback_used = True
                warnings.append("ignored_empty_or_punctuation_phrase")
            continue

        # Read until whitespace or quote
        start = i
        while i < n and not raw[i].isspace() and raw[i] != '"':
            i += 1
        word = raw[start:i]

        if not negated and word == "OR":
            tokens.append(("OR", "OR", False))
            continue
        if not negated and word == "AND":
            tokens.append(("AND", "AND", False))
            continue

        sanitized = _sanitize_fts_text(word)
        if not sanitized:
            fallback_used = True
            warnings.append("ignored_punctuation_token")
            continue

        tokens.append(("NEG" if negated else "POS", sanitized, False))

    return tokens, fallback_used, warnings


def parse_search_query(raw_query: Optional[str]) -> ParsedSearchQuery:
    """
    Parses a user search query into a safe `ParsedSearchQuery` without ever
    passing unsanitized syntax directly into SQLite FTS5.
    """
    raw = (raw_query or "").strip()
    if not raw:
        return ParsedSearchQuery(raw_query="", is_empty=True)

    lexed, fallback_used, warnings = _tokenize_raw_query(raw)

    terms: List[str] = []
    phrases: List[str] = []
    excluded_terms: List[str] = []
    excluded_phrases: List[str] = []
    or_groups: List[List[str]] = []

    # Separate exclusions and process positive sequence with AND/OR binding.
    # OR binds tighter between adjacent positive operands: `Python AI OR ML` -> `Python AND (AI OR ML)`.
    clauses: List[QueryClause] = []
    pending_or = False

    for kind, val, is_phrase in lexed:
        if kind == "NEG":
            if is_phrase:
                if val not in excluded_phrases:
                    excluded_phrases.append(val)
            else:
                for sub in val.split():
                    if sub not in excluded_terms:
                        excluded_terms.append(sub)
            # If an OR operator preceded a negation (`AI OR -Senior`), drop the dangling OR.
            if pending_or:
                pending_or = False
                fallback_used = True
                warnings.append("ignored_dangling_or_before_exclusion")
            continue

        if kind == "OR":
            if not clauses or pending_or:
                fallback_used = True
                warnings.append("ignored_dangling_or")
            else:
                pending_or = True
            continue

        if kind == "AND":
            if not clauses or pending_or:
                fallback_used = True
                warnings.append("ignored_dangling_and")
            # Implicit AND already applies between consecutive clauses
            continue

        # kind == "POS"
        if is_phrase:
            if val not in phrases:
                phrases.append(val)
            operand = (val, True)
        else:
            # A token like `Node.js` sanitizes to `"node js"`; treat multi-word sanitized
            # single tokens as a phrase so `"node js"` stays bound together cleanly.
            sub_words = val.split()
            if len(sub_words) > 1:
                if val not in phrases:
                    phrases.append(val)
                operand = (val, True)
            else:
                if val not in terms:
                    terms.append(val)
                operand = (val, False)

        if pending_or and clauses:
            prev = clauses[-1]
            merged = prev.alternatives + (operand,)
            clauses[-1] = QueryClause(alternatives=merged)
            pending_or = False
        else:
            clauses.append(QueryClause(alternatives=(operand,)))

    if pending_or:
        fallback_used = True
        warnings.append("ignored_trailing_or")

    for c in clauses:
        if len(c.alternatives) > 1:
            or_groups.append([alt[0] for alt in c.alternatives])

    has_positive = len(clauses) > 0
    has_exclusions = bool(excluded_terms or excluded_phrases)

    if not has_positive and not has_exclusions:
        return ParsedSearchQuery(
            raw_query=raw,
            is_empty=True,
            fallback_used=fallback_used,
            warnings=warnings,
        )

    if not has_positive and has_exclusions:
        return ParsedSearchQuery(
            raw_query=raw,
            excluded_terms=excluded_terms,
            excluded_phrases=excluded_phrases,
            fts_expression=None,
            is_empty=False,
            is_pure_exclusion=True,
            fallback_used=fallback_used,
            warnings=warnings,
        )

    # Build safe FTS5 MATCH expression:
    # Each positive clause becomes either `"term"` or `("a" OR "b")`, joined by `AND`.
    pos_parts: List[str] = []
    for c in clauses:
        if len(c.alternatives) == 1:
            pos_parts.append(_fts_quote(c.alternatives[0][0]))
        else:
            alt_expr = " OR ".join(_fts_quote(text) for text, _ in c.alternatives)
            pos_parts.append(f"({alt_expr})")

    positive_expr = " AND ".join(pos_parts)
    if len(pos_parts) > 1 and has_exclusions:
        positive_expr = f"({positive_expr})"

    neg_items = excluded_phrases + excluded_terms
    if neg_items:
        if len(neg_items) == 1:
            fts_expr = f"{positive_expr} NOT {_fts_quote(neg_items[0])}"
        else:
            neg_group = " OR ".join(_fts_quote(item) for item in neg_items)
            fts_expr = f"{positive_expr} NOT ({neg_group})"
    else:
        fts_expr = positive_expr

    return ParsedSearchQuery(
        raw_query=raw,
        clauses=clauses,
        terms=terms,
        phrases=phrases,
        excluded_terms=excluded_terms,
        excluded_phrases=excluded_phrases,
        or_groups=or_groups,
        fts_expression=fts_expr,
        is_empty=False,
        is_pure_exclusion=False,
        fallback_used=fallback_used,
        warnings=warnings,
    )
