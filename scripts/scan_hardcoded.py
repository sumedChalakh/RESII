#!/usr/bin/env python3
"""
scripts/scan_hardcoded.py
AST and Regex-based scanner for hardcoded values across the Rezifi codebase.
Standard library only.

Scans:
- api/
- web/
- marketing/
- extension/
- infra/
- scripts/
- root configuration files

Excludes:
- node_modules, dist, .git, data, backups, fixtures, tests, docs, scratch, scan_hardcoded.py itself
"""

import os
import sys
import re
import ast
import json
import argparse
from typing import List, Dict, Any, Set, Tuple, Optional

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

EXCLUDE_DIRS = {
    "node_modules", "dist", ".git", "data", "backups", "fixtures",
    "tests", "docs", "scratch", ".pytest_cache", "__pycache__",
    ".next", "out", "build", ".venv", "venv"
}

# File extensions to scan
SCAN_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".json",
    ".yml", ".yaml", ".conf", ".sh", ".ps1", ".env", ".example"
}

# Named exact filenames without extensions to include
NAMED_FILES = {"Caddyfile", "Dockerfile"}

EXCLUDE_FILES = {
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock",
    "scan_hardcoded.py", "verify_item_a.py"
}

# Regex patterns for string/value inspection
URL_PATTERN = re.compile(r'https?://[^\s\'"\`<>]+', re.IGNORECASE)
HOST_IP_PATTERN = re.compile(r'\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0|::1)(?::\d+)?\b', re.IGNORECASE)
PORT_PATTERN = re.compile(r':(8100|5173|3000|8000|6379|5432|11434|80|443)\b')
EMAIL_PATTERN = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
DEMO_CRED_PATTERN = re.compile(r'\b(usr_demo_101|demo@resii\.com|demo123|RESII-DEMO-2026|resii_super_secret_development_session_key_2026)\b')
WIN_PATH_PATTERN = re.compile(r'\b[A-Za-z]:\\[^\s\'"]+')
AI_MODEL_PATTERN = re.compile(r'\b(openrouter/free|deepseek[^\s\'"`,;)]*|llama[^\s\'"`,;)]*|gpt-[^\s\'"`,;)]*|gemini-[^\s\'"`,;)]*)\b', re.IGNORECASE)
COOKIE_PATTERN = re.compile(r'\b(resii_session|resii_csrf)\b')

# Business lists
PROMO_CODES = {"launch50", "career2026", "resiifree"}
TIER_NAMES = {"free", "pro", "unlimited"}
CONNECTOR_SLUGS = {
    "greenhouse", "lever", "workday", "ashby", "icims", "smartrecruiters",
    "taleo", "bamboohr", "bamboo", "jobvite", "ziprecruiter", "dice",
    "monster", "glassdoor", "usajobs", "ripplehire", "darwinbox", "workable"
}
TEMPLATE_NAMES = {"classic", "modern", "minimal", "executive", "technical"}
ACTION_VERBS = {
    "spearheaded", "orchestrated", "architected", "engineered", "championed",
    "streamlined", "accelerated", "designed", "implemented", "overhauled"
}

# Known invariant headers, SQL types, and standard MIME types
TRUE_INVARIANTS = {
    "content-type", "authorization", "x-csrf-token", "x-resume-version",
    "x-page-count", "x-tightened", "server-timing", "accept", "user-agent",
    "application/json", "application/pdf", "application/octet-stream",
    "multipart/form-data", "text/plain", "text/html",
    "utf-8", "ascii", "sqlite", "postgresql", "hs256", "argon2id", "sha256",
    "get", "post", "put", "delete", "patch", "options", "head",
    "job_discovery_sync", "daily_maintenance", "deleted", "success"
}


def mask_secret(val: str) -> str:
    """Mask potential secret or sensitive string."""
    if len(val) <= 6:
        return "***"
    return val[:4] + "***"


def should_scan_file(rel_path: str) -> bool:
    """Check if file should be included in scanner."""
    basename = os.path.basename(rel_path)
    if basename in EXCLUDE_FILES:
        return False

    parts = rel_path.replace("\\", "/").split("/")
    # Exclude any path that traverses an excluded directory
    for p in parts:
        if p in EXCLUDE_DIRS:
            return False
        # Special check for tests inside any folder (e.g. api/tests)
        if p == "tests":
            return False

    if basename in NAMED_FILES:
        return True

    ext = os.path.splitext(rel_path)[1].lower()
    return ext in SCAN_EXTENSIONS


def classify_finding(category: str, value: Any, context: str, file_path: str) -> str:
    """
    Classify finding into its architectural bucket:
    - Authoritative config/policy/seed/template layers: CONFIG_SSOT, POLICY, SEED_DATA, MIGRATION, ENV_TEMPLATE
    - Test-only verification harnesses: TEST-ONLY / FALSE POSITIVE
    - Unmigrated inline literals in application code: CONFIG, DEMO/SEED, DB, CONSTANT
    """
    file_norm = file_path.replace("\\", "/")
    val_str = str(value)
    val_lower = val_str.lower()
    ctx_lower = context.lower()

    # 0. Authoritative centralized layers & non-production harnesses
    if file_norm == "api/config.py":
        return "CONFIG_SSOT"
    if file_norm.startswith("api/policy/"):
        return "POLICY"
    if file_norm.startswith("api/seed/") or file_norm == "api/db.py":
        return "SEED_DATA"
    if file_norm.startswith("api/migrations/"):
        return "MIGRATION"
    if file_norm.endswith(".env.example") or file_norm == "scripts/init_env.py":
        return "ENV_TEMPLATE"
    if file_norm.startswith("infra/") or file_norm in {"docker-compose.yml", "api/Dockerfile", "web/nginx.conf", "web/vite.config.ts", "extension/scripts/build.js"}:
        return "INFRA_CONFIG"
    if os.path.basename(file_norm).startswith(("test_", "verify_", "reproduce_", "inspect_hygiene")):
        return "TEST-ONLY / FALSE POSITIVE"

    # 1. Demo / Seed
    if any(k in val_lower for k in ["usr_demo_101", "demo@resii.com", "demo123", "resii-demo-2026"]):
        return "DEMO/SEED"
    if val_lower == "demo" and ("code" in ctx_lower or "pair" in ctx_lower):
        return "DEMO/SEED"
    if file_norm == "api/db.py" and ("seed_demo" in ctx_lower or "alex" in ctx_lower or "alexrivera" in val_lower):
        return "DEMO/SEED"

    # 2. Gamification / Season / XP (DB / Business Data)
    if any(k in ctx_lower for k in ["xp", "season", "milestone", "points", "gamification", "leaderboard"]):
        if val_str in {"50", "100", "150", "200", "400", "450", "500", "950", "1000"}:
            return "DB"
        if "season" in file_norm:
            return "DB"

    # 3. Billing, Plans, Tiers, Prices, Promo codes (DB / Business Data)
    if any(p in val_lower for p in PROMO_CODES):
        return "DB"
    if any(t in val_lower for t in TIER_NAMES) and any(c in ctx_lower for c in ["plan", "tier", "subscription", "price", "quota", "billing"]):
        return "DB"
    if val_str in {"19", "49", "19.0", "49.0"} and any(c in ctx_lower for c in ["price", "plan", "amount", "cost", "dollar", "$"]):
        return "DB"
    if any(c in ctx_lower for c in ["auto_applies_limit", "resumes_limit", "tailor_limit", "quota"]):
        return "DB"
    if "web/src" in file_norm and any(k in ctx_lower for k in ["pricing", "plan", "$19", "$49"]):
        return "DB"

    # 4. Templates & Connectors (DB / Business Data)
    if any(tpl in val_lower for tpl in TEMPLATE_NAMES) and ("template" in ctx_lower or "template" in file_norm):
        return "DB"
    if any(conn in val_lower for conn in CONNECTOR_SLUGS) and any(c in ctx_lower for c in ["connector", "ats", "platform", "board", "job"]):
        return "DB"

    # 5. Invariant constants (including SQLAlchemy DDL column definitions, math units & UI SVG namespace)
    if val_lower in TRUE_INVARIANTS or val_lower.strip("-_:") in TRUE_INVARIANTS:
        return "CONSTANT"
    if "api/constants.py" in file_norm:
        return "CONSTANT"
    if file_norm == "api/models.py" and any(col_kw in ctx_lower for col_kw in ["column(", "string(", "default=", "primary_key"]):
        return "CONSTANT"
    if "http://www.w3.org/2000/svg" in val_lower:
        return "CONSTANT"
    if category == "NUMERIC_LIMIT" and val_str in {"1024", "3600", "86400"}:
        return "CONSTANT"
    if category == "NUMERIC_LIMIT" and val_str == "100" and any(op in ctx_lower for op in ["* 100", "/ 100", "min(100", "100.0"]):
        return "CONSTANT"
    # HTTP status codes only when NOT in gamification/limit context
    if category == "NUMERIC_LIMIT" and val_str in {"200", "201", "204", "400", "401", "403", "404", "422", "500"}:
        if not any(k in ctx_lower for k in ["xp", "point", "score", "limit", "quota", "rate", "threshold"]):
            return "CONSTANT"
    if val_str in {"0", "1", "-1"}:
        return "CONSTANT"

    # 6. False positives / test-only mock adapters / third-party browser host manifests
    if any(k in file_norm for k in ["package-lock.json", "tsconfig", ".git"]):
        return "TEST-ONLY / FALSE POSITIVE"
    if file_norm == "api/ai/providers/mock.py":
        return "TEST-ONLY / FALSE POSITIVE"

    # 7. ATS scoring weights & verbs
    if any(v in val_lower for v in ACTION_VERBS):
        return "DB"
    if any(k in ctx_lower for k in ["ats", "scoring", "match_rate"]) and category == "NUMERIC_LIMIT":
        return "CONFIG"

    # 8. Environment Config
    if category in {"URL_OR_HOST", "PORT", "SECRET_OR_KEY", "FILE_PATH", "AI_MODEL"}:
        return "CONFIG"
    if any(k in ctx_lower for k in ["timeout", "ttl", "retention", "limit", "duration", "interval", "rate_limit", "max_age", "size"]):
        return "CONFIG"
    if "resii_session" in val_lower or "resii_csrf" in val_lower:
        return "CONFIG"

    return "CONFIG"


def scan_python_file(full_path: str, rel_path: str) -> List[Dict[str, Any]]:
    findings = []
    try:
        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
            lines = content.splitlines()
    except Exception:
        return findings

    try:
        tree = ast.parse(content, filename=rel_path)
    except SyntaxError:
        return scan_text_file(full_path, rel_path)

    # Collect all docstring AST node object IDs to ignore them
    docstring_ids: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                expr_val = node.body[0].value
                if isinstance(expr_val, ast.Constant) and isinstance(expr_val.value, str):
                    docstring_ids.add(id(expr_val))

    class LiteralVisitor(ast.NodeVisitor):
        def visit_Constant(self, node):
            # Ignore docstrings
            if id(node) in docstring_ids:
                return

            lineno = getattr(node, "lineno", 1)
            line_text = lines[lineno - 1] if 0 <= lineno - 1 < len(lines) else ""
            val = node.value

            # Ignore booleans
            if isinstance(val, bool):
                self.generic_visit(node)
                return

            # Check string constants
            if isinstance(val, str):
                s = val.strip()
                if not s:
                    self.generic_visit(node)
                    return

                # Check URLs
                if URL_PATTERN.search(s):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "URL_OR_HOST",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Check Host/IP
                elif HOST_IP_PATTERN.search(s):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "URL_OR_HOST",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Demo Credentials & Codes
                elif DEMO_CRED_PATTERN.search(s) or s in {"DEMO", "RESII-DEMO-2026"}:
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "EMAIL_OR_CREDENTIAL",
                        "value": s,
                        "context": line_text.strip()
                    })
                elif EMAIL_PATTERN.search(s):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "EMAIL_OR_CREDENTIAL",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Hardcoded file paths
                elif WIN_PATH_PATTERN.search(s) or (s.startswith("/data/") or s.startswith("./data/")):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "FILE_PATH",
                        "value": s,
                        "context": line_text.strip()
                    })
                # AI Models
                elif AI_MODEL_PATTERN.search(s):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "AI_MODEL",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Cookies
                elif COOKIE_PATTERN.search(s):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "COOKIE_OR_HEADER",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Promo codes
                elif s.lower() in PROMO_CODES:
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "BUSINESS_DATA",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Template names
                elif s.lower() in TEMPLATE_NAMES and ("template" in line_text.lower() or "template" in rel_path.lower()):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "BUSINESS_DATA",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Connector slugs
                elif s.lower() in CONNECTOR_SLUGS and any(c in line_text.lower() for c in ["connector", "ats", "platform", "board"]):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "BUSINESS_DATA",
                        "value": s,
                        "context": line_text.strip()
                    })
                # Plan tier names
                elif s.lower() in TIER_NAMES and any(c in line_text.lower() for c in ["plan", "tier", "subscription", "quota"]):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "BUSINESS_DATA",
                        "value": s,
                        "context": line_text.strip()
                    })

            # Check numeric constants
            elif isinstance(val, (int, float)):
                if val in (0, 1, -1):
                    self.generic_visit(node)
                    return

                ctx_lower = line_text.lower()
                suspect_contexts = [
                    "limit", "timeout", "ttl", "seconds", "hours", "days", "size",
                    "max", "min", "weight", "score", "price", "quota", "port", "rate",
                    "interval", "retry", "threshold", "points", "xp", "milestone"
                ]
                if any(w in ctx_lower for w in suspect_contexts) or val in (8100, 5173, 3000, 8000, 6379, 11434, 19, 49, 50, 100, 150, 400, 450, 500, 950, 86400, 604800):
                    findings.append({
                        "file": rel_path,
                        "line": lineno,
                        "category": "NUMERIC_LIMIT",
                        "value": val,
                        "context": line_text.strip()
                    })

            self.generic_visit(node)

    LiteralVisitor().visit(tree)
    return findings


def scan_text_file(full_path: str, rel_path: str) -> List[Dict[str, Any]]:
    findings = []
    try:
        with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except Exception:
        return findings

    for idx, raw_line in enumerate(lines):
        lineno = idx + 1
        line = raw_line.strip()
        # Skip pure comment lines
        if not line or line.startswith("//") or line.startswith("#") or line.startswith("/*") or line.startswith("*"):
            continue

        # URL
        for m in URL_PATTERN.finditer(line):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "URL_OR_HOST",
                "value": m.group(0),
                "context": line
            })
        # Host/IP
        for m in HOST_IP_PATTERN.finditer(line):
            val = m.group(0)
            if not any(f["line"] == lineno and val in f["value"] for f in findings):
                findings.append({
                    "file": rel_path,
                    "line": lineno,
                    "category": "URL_OR_HOST",
                    "value": val,
                    "context": line
                })
        # Demo Credentials
        for m in DEMO_CRED_PATTERN.finditer(line):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "EMAIL_OR_CREDENTIAL",
                "value": m.group(0),
                "context": line
            })
        # Windows Path
        for m in WIN_PATH_PATTERN.finditer(line):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "FILE_PATH",
                "value": m.group(0),
                "context": line
            })
        # Port
        for m in PORT_PATTERN.finditer(line):
            val = m.group(0)
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "PORT",
                "value": val,
                "context": line
            })
        # AI Models
        for m in AI_MODEL_PATTERN.finditer(line):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "AI_MODEL",
                "value": m.group(0),
                "context": line
            })
        # Cookies
        for m in COOKIE_PATTERN.finditer(line):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "COOKIE_OR_HEADER",
                "value": m.group(0),
                "context": line
            })
        # Web Plan Data & Prices
        ctx_lower = line.lower()
        if any(p in ctx_lower for p in ["$19", "$49", "19/mo", "49/mo"]):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "BUSINESS_DATA",
                "value": "$19 / $49",
                "context": line
            })
        if any(p in ctx_lower for p in PROMO_CODES):
            findings.append({
                "file": rel_path,
                "line": lineno,
                "category": "BUSINESS_DATA",
                "value": "PROMO_CODE",
                "context": line
            })

    return findings


def scan_repository(repo_root: str = REPO_ROOT) -> List[Dict[str, Any]]:
    all_findings = []
    for root, dirs, files in os.walk(repo_root):
        # Filter excluded dirs in place
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]

        for file in files:
            full_path = os.path.join(root, file)
            rel_path = os.path.relpath(full_path, repo_root).replace("\\", "/")

            if not should_scan_file(rel_path):
                continue

            if rel_path.endswith(".py"):
                file_findings = scan_python_file(full_path, rel_path)
            else:
                file_findings = scan_text_file(full_path, rel_path)

            for item in file_findings:
                # Classify item
                classification = classify_finding(
                    item["category"],
                    str(item["value"]),
                    item["context"],
                    item["file"]
                )
                item["classification"] = classification

                # Mask sensitive secrets if present
                if item["category"] in {"SECRET_OR_KEY", "EMAIL_OR_CREDENTIAL"}:
                    item["value_display"] = mask_secret(str(item["value"]))
                else:
                    item["value_display"] = str(item["value"])

                # Determine area
                parts = item["file"].split("/")
                item["area"] = parts[0] if len(parts) > 1 else "root"
                all_findings.append(item)

    return all_findings


def main():
    parser = argparse.ArgumentParser(description="Scan codebase for hardcoded values.")
    parser.add_argument("--output", default="docs/hardcoded_inventory.json", help="Path to output JSON inventory.")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if unallowed hardcoded values are found.")
    parser.add_argument("--allowlist", default="docs/hardcoded_allowlist.json", help="Path to allowlist JSON.")
    args = parser.parse_args()

    print("==================================================")
    print("REZIFI CODEBASE HARDCODED VALUES SCANNER (AST-IMPROVED)")
    print("==================================================")

    findings = scan_repository(REPO_ROOT)

    # Area and bucket aggregations
    by_bucket: Dict[str, int] = {}
    by_area: Dict[str, int] = {}

    for f in findings:
        b = f["classification"]
        a = f["area"]
        by_bucket[b] = by_bucket.get(b, 0) + 1
        by_area[a] = by_area.get(a, 0) + 1

    print(f"Total findings scanned: {len(findings)}\n")
    print("Counts by Classification Bucket:")
    for b, count in sorted(by_bucket.items()):
        print(f"  - {b:25}: {count:5}")

    print("\nCounts by Area:")
    for a, count in sorted(by_area.items()):
        print(f"  - {a:25}: {count:5}")

    # Top 15 Highest-Risk Findings (Secrets, Auth, URLs, Billing, Credentials)
    risk_weights = {
        "SECRET_OR_KEY": 100,
        "EMAIL_OR_CREDENTIAL": 90,
        "URL_OR_HOST": 80,
        "PORT": 70,
        "FILE_PATH": 60,
        "COOKIE_OR_HEADER": 50,
        "NUMERIC_LIMIT": 40,
        "AI_MODEL": 30,
        "BUSINESS_DATA": 20
    }
    sorted_findings = sorted(
        findings,
        key=lambda x: (
            1 if x["classification"] in {"CONSTANT", "TEST-ONLY / FALSE POSITIVE"} else 0,
            -risk_weights.get(x["category"], 10)
        )
    )

    print("\n--------------------------------------------------")
    print("Top 15 Highest-Risk Findings:")
    print("--------------------------------------------------")
    top_15 = sorted_findings[:15]
    for idx, item in enumerate(top_15, 1):
        print(f"{idx:2}. [{item['classification']}] {item['file']}:{item['line']} | {item['category']} | {item['value_display']}")
        print(f"    Context: {item['context'][:80]}")

    # Inspect known suspects with targeted checks
    suspect_counts: Dict[str, List[Dict[str, Any]]] = {
        "demo_credentials (usr_demo_101 / demo@resii.com / demo123)": [],
        "api_ports_and_hosts (127.0.0.1:8100 / localhost / :8100 / :5173 / :3000)": [],
        "stripe_prices_and_quotas ($19 / $49 / Free / Pro / Unlimited)": [],
        "promo_codes (LAUNCH50 / CAREER2026 / RESIIFREE)": [],
        "xp_and_level_constants (50 / 100 / 150 / 400 / 450 / 500 / 950)": [],
        "template_names (classic / modern / minimal / executive / technical)": [],
        "connector_slugs (greenhouse / lever / workday / ashby / ...)": [],
        "web_plan_data (web/src plan pricing and features)": [],
        "session_ttl_and_rate_limits (7 days / 24h / limits)": [],
        "upload_limits_and_mimes (10MB / file types)": [],
        "ai_model_identifiers (openrouter/free / deepseek / gemini)": [],
        "cookie_names (resii_session / resii_csrf)": [],
        "ats_scoring_weights_and_verbs (weights / action verbs)": [],
        "hardcoded_drive_paths (E:\\, C:\\)": []
    }

    for f in findings:
        v = str(f["value"]).lower()
        ctx = f["context"].lower()
        rel_f = f["file"].lower()

        if any(k in v for k in ["usr_demo_101", "demo@resii.com", "demo123", "resii-demo-2026"]):
            suspect_counts["demo_credentials (usr_demo_101 / demo@resii.com / demo123)"].append(f)
        if any(k in v for k in ["8100", "5173", "3000", "localhost", "127.0.0.1", "0.0.0.0"]):
            suspect_counts["api_ports_and_hosts (127.0.0.1:8100 / localhost / :8100 / :5173 / :3000)"].append(f)
        if (any(k in v for k in ["19", "49", "$19", "$49", "free", "pro", "unlimited"]) and any(c in ctx for c in ["plan", "price", "quota", "tier", "stripe", "billing"])) or ("$19" in ctx or "$49" in ctx):
            suspect_counts["stripe_prices_and_quotas ($19 / $49 / Free / Pro / Unlimited)"].append(f)
        if any(p in v for p in PROMO_CODES) or any(p in ctx for p in PROMO_CODES):
            suspect_counts["promo_codes (LAUNCH50 / CAREER2026 / RESIIFREE)"].append(f)
        if any(k in v for k in ["50", "100", "150", "400", "450", "500", "950"]) and any(c in ctx for c in ["xp", "level", "badge", "season", "milestone"]):
            suspect_counts["xp_and_level_constants (50 / 100 / 150 / 400 / 450 / 500 / 950)"].append(f)
        if any(k in v for k in TEMPLATE_NAMES) and ("template" in ctx or "template" in rel_f):
            suspect_counts["template_names (classic / modern / minimal / executive / technical)"].append(f)
        if any(k in v for k in CONNECTOR_SLUGS) and any(c in ctx for c in ["connector", "ats", "platform", "board"]):
            suspect_counts["connector_slugs (greenhouse / lever / workday / ashby / ...)"].append(f)
        if "web/src" in rel_f and any(k in ctx for k in ["plan", "tier", "$19", "$49", "pricing"]):
            suspect_counts["web_plan_data (web/src plan pricing and features)"].append(f)
        if any(k in v for k in ["604800", "86400", "3600"]) or any(c in ctx for c in ["timeout", "idle", "rate_limit"]):
            suspect_counts["session_ttl_and_rate_limits (7 days / 24h / limits)"].append(f)
        if any(k in v for k in ["10485760", "10 * 1024 * 1024", "application/pdf", "docx"]) and ("upload" in ctx or "file" in ctx):
            suspect_counts["upload_limits_and_mimes (10MB / file types)"].append(f)
        if f["category"] == "AI_MODEL":
            suspect_counts["ai_model_identifiers (openrouter/free / deepseek / gemini)"].append(f)
        if any(k in v for k in ["resii_session", "resii_csrf"]):
            suspect_counts["cookie_names (resii_session / resii_csrf)"].append(f)
        if (any(k in v for k in ["20", "25", "15"]) and ("weight" in ctx or "score" in ctx or "ats" in ctx)) or any(k in v for k in ACTION_VERBS):
            suspect_counts["ats_scoring_weights_and_verbs (weights / action verbs)"].append(f)
        if any(k in v for k in [":\\", "e:\\sumed_data"]):
            suspect_counts["hardcoded_drive_paths (E:\\, C:\\)"].append(f)

    print("\n--------------------------------------------------")
    print("Known Suspects Targeted Audit Summary:")
    print("--------------------------------------------------")
    for group, items in suspect_counts.items():
        print(f"  * {group:65}: {len(items):3} occurrences")

    # Ensure output directory exists and write JSON
    out_dir = os.path.dirname(os.path.join(REPO_ROOT, args.output))
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(REPO_ROOT, args.output), "w", encoding="utf-8") as f:
        json.dump(findings, f, indent=2)

    print(f"\nSaved full inventory to: {args.output}")

    # Strict mode checking
    if args.strict:
        allowlist_path = os.path.join(REPO_ROOT, args.allowlist)
        allowed_set: Set[str] = set()
        if os.path.isfile(allowlist_path):
            with open(allowlist_path, "r", encoding="utf-8") as af:
                allowed_data = json.load(af)
                for entry in allowed_data:
                    allowed_set.add(f"{entry.get('file')}:{entry.get('line')}:{entry.get('value')}")

        unallowed = []
        for f in findings:
            if f["classification"] in {"CONFIG", "DEMO/SEED"}:
                key = f"{f['file']}:{f['line']}:{f['value']}"
                if key not in allowed_set:
                    unallowed.append(f)

        if unallowed:
            print(f"\n[FAIL] Strict check failed: Found {len(unallowed)} unallowed hardcoded values in production code!")
            for u in unallowed[:10]:
                print(f"  * {u['file']}:{u['line']} -> {u['value_display']} ({u['classification']})")
            if len(unallowed) > 10:
                print(f"  ... and {len(unallowed) - 10} more.")
            sys.exit(1)
        else:
            print("\n[PASS] Strict check passed: All hardcoded findings are cataloged in allowlist.")


if __name__ == "__main__":
    main()
