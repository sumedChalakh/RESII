"""RESII Job Search Engine — Query Parsing, Intent, Fuzzy Fallback, Ranking, and FTS5 Backend."""

from api.jobs_engine.search.backend import (
    FTS5_BM25_WEIGHTS,
    CandidateProjection,
    SearchBackend,
    SearchFilters,
    SearchResult,
    SqlFallbackBackend,
    SqliteFts5Backend,
    get_search_backend,
    rebuild_search_index,
)
from api.jobs_engine.search.fuzzy import FuzzyFallbackResult, correct_search_query, run_fuzzy_fallback
from api.jobs_engine.search.intent import QueryIntent, interpret_query_intent
from api.jobs_engine.search.query_parser import ParsedSearchQuery, QueryClause, parse_search_query
from api.jobs_engine.search.ranker import (
    DEFAULT_RANKING_WEIGHTS,
    CandidateContext,
    RankedCandidate,
    RankingWeights,
    clear_candidate_context_cache,
    get_cached_candidate_context,
    rank_candidates,
)

__all__ = [
    "CandidateContext",
    "CandidateProjection",
    "DEFAULT_RANKING_WEIGHTS",
    "FTS5_BM25_WEIGHTS",
    "FuzzyFallbackResult",
    "ParsedSearchQuery",
    "QueryClause",
    "QueryIntent",
    "RankedCandidate",
    "RankingWeights",
    "SearchBackend",
    "SearchFilters",
    "SearchResult",
    "SqlFallbackBackend",
    "SqliteFts5Backend",
    "clear_candidate_context_cache",
    "correct_search_query",
    "get_cached_candidate_context",
    "get_search_backend",
    "interpret_query_intent",
    "parse_search_query",
    "rank_candidates",
    "rebuild_search_index",
    "run_fuzzy_fallback",
]
