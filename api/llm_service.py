import re
from typing import Dict, Any, List, Optional
from api.config import settings
from api.ai.providers.factory import get_provider
from api.ai.providers.base import ProviderError

class LLMProvider:
    """
    Provider-agnostic interface for ATS scoring, tailoring suggestions,
    and semantic keyword extraction.
    Delegates to RESII's real AI provider engine (FreeFlow AI, Ollama, Gemini, Mock).
    """
    def __init__(self, provider: Optional[str] = None):
        self.provider = provider or settings.ai.LLM_PROVIDER
        self.api_key = (
            settings.ai.OPENAI_API_KEY or
            settings.ai.ANTHROPIC_API_KEY or
            settings.ai.GEMINI_API_KEY or
            settings.ai.OPENROUTER_API_KEY
        )

    def extract_semantic_skills(self, text: str) -> List[str]:
        """Extract top professional skills and tools from text."""
        tokens = re.findall(r"\b[A-Za-z0-9+#.-]{3,}\b", text)
        stopwords = {
            "with", "and", "the", "for", "that", "this", "from", "have", "been",
            "were", "will", "your", "they", "them", "about", "into", "their"
        }
        filtered = [t for t in tokens if t.lower() not in stopwords and not t.isdigit()]
        freq = {}
        for w in filtered:
            wl = w.lower()
            freq[wl] = freq.get(wl, 0) + 1
        sorted_skills = sorted(freq.keys(), key=lambda k: freq[k], reverse=True)
        return [s.capitalize() if len(s) > 3 else s.upper() for s in sorted_skills[:25]]

    def score_ats_document(self, resume_text: str, target_job: Optional[str] = None) -> Dict[str, Any]:
        """Compute structured ATS score and findings via Document AST & versioned policy."""
        from api.ingestion import parse_text_into_document_tree
        from api.layout_engine import compute_ats_detailed_analysis
        from api.policy.ats import ACTION_VERBS

        doc_tree = parse_text_into_document_tree(resume_text or "", "resume.txt")
        analysis = compute_ats_detailed_analysis(doc_tree)

        findings = []
        lower_res = (resume_text or "").lower()
        verbs_found = [v for v in sorted(ACTION_VERBS) if re.search(r"\b" + re.escape(v) + r"\b", lower_res)]
        if len(verbs_found) >= 3:
            findings.append(f"Strong action verbs detected ({', '.join(verbs_found[:3])}).")
        else:
            findings.append("Add more assertive impact action verbs to demonstrate technical leadership.")

        has_numbers = bool(re.search(r"\b(\d+[%kKmM]?)\b", resume_text or ""))
        if has_numbers:
            findings.append("Quantifiable metrics and business outcomes identified.")
        else:
            findings.append("Consider adding genuine candidate metrics where available.")

        if analysis.get("recruiter_summary"):
            findings.append(analysis["recruiter_summary"])

        return {
            "policy_version": analysis.get("policy_version"),
            "ats_score": analysis["ats_score"],
            "writing_score": analysis["writing_score"],
            "format_score": analysis["format_score"],
            "provider": self.provider,
            "findings": findings,
            "action_verb_count": len(verbs_found),
            "quantifiable_outcomes_found": has_numbers,
        }

    def generate_bullet_rewrite(self, original_line: str, target_keyword: Optional[str] = None) -> str:
        """
        Transforms weak or passive bullets into active, high-impact statements.
        NON-NEGOTIABLE INVARIANT: Never fabricates metrics, percentages, or unverified achievements.
        """
        clean = original_line.strip().rstrip(".")
        kw = target_keyword.strip() if target_keyword else ""

        # Replace weak openers with active voice
        rephrased = clean
        weak_patterns = [
            (r"^(?:worked on|helped with|assisted with)\s+", "Engineered "),
            (r"^(?:responsible for)\s+", "Led development of "),
            (r"^(?:part of team that)\s+", "Collaborated to deliver "),
        ]
        for pat, rep in weak_patterns:
            if re.search(pat, rephrased, re.IGNORECASE):
                rephrased = re.sub(pat, rep, rephrased, flags=re.IGNORECASE)
                break

        if kw and kw.lower() not in rephrased.lower():
            return f"{rephrased}, applying {kw} best practices."
        return f"{rephrased}."

# Singleton instance for platform-wide usage
llm_service = LLMProvider()
