"""
True invariants for RESII that never vary by environment or business decision.
Includes HTTP header names, lock identifiers, core system status values,
and security invariants (SSRF blocklists, allowed schemes/ports).
"""

import ipaddress

# HTTP Header Invariants
HEADER_CSRF_TOKEN: str = "x-csrf-token"
HEADER_RESUME_VERSION: str = "X-Resume-Version"
HEADER_PAGE_COUNT: str = "X-Page-Count"
HEADER_TIGHTENED: str = "X-Tightened"
HEADER_SERVER_TIMING: str = "Server-Timing"

# Distributed Concurrency Lease Lock Identifiers
LOCK_JOB_DISCOVERY_SYNC: str = "job_discovery_sync"
LOCK_DAILY_MAINTENANCE: str = "daily_maintenance"

# Core Operation Status Strings
STATUS_DELETED: str = "deleted"
STATUS_SUCCESS: str = "success"

# Standard Messages / Details
DETAIL_RESUME_NOT_FOUND: str = "Resume not found."
DETAIL_AUTHENTICATION_REQUIRED: str = "Authentication required."
DETAIL_CSRF_INVALID: str = "CSRF token missing or invalid."
MESSAGE_RESUME_DELETED: str = "Resume deleted successfully."

# =============================================================================
# SSRF Protection Invariants (Amendment 1: Never shrink or relax)
# =============================================================================
ALLOWED_PORTS = {80, 443}
ALLOWED_SCHEMES = {"http", "https"}
MAX_REDIRECTS = 5

SSRF_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "metadata.google.internal",
})

SSRF_BLOCKED_HOSTNAME_SUFFIXES = (
    ".local",
    ".internal",
    ".arpa",
    ".localhost",
)

BLOCKED_IP_NETWORKS = (
    # IPv4 Blocked & Reserved Networks
    ipaddress.ip_network("0.0.0.0/8"),          # Current network (RFC 1122)
    ipaddress.ip_network("10.0.0.0/8"),         # Private RFC 1918
    ipaddress.ip_network("100.64.0.0/10"),      # Shared address space / CGNAT (RFC 6598)
    ipaddress.ip_network("127.0.0.0/8"),        # Loopback (RFC 1122)
    ipaddress.ip_network("169.254.0.0/16"),     # Link-local / Cloud metadata (RFC 3927)
    ipaddress.ip_network("172.16.0.0/12"),      # Private RFC 1918
    ipaddress.ip_network("192.0.0.0/24"),       # IETF Protocol Assignments (RFC 6890)
    ipaddress.ip_network("192.0.2.0/24"),       # Documentation TEST-NET-1 (RFC 5737)
    ipaddress.ip_network("192.88.99.0/24"),     # 6to4 Relay Anycast (RFC 7526)
    ipaddress.ip_network("192.168.0.0/16"),     # Private RFC 1918
    ipaddress.ip_network("198.18.0.0/15"),      # Network Device Benchmark (RFC 2544)
    ipaddress.ip_network("198.51.100.0/24"),    # Documentation TEST-NET-2 (RFC 5737)
    ipaddress.ip_network("203.0.113.0/24"),     # Documentation TEST-NET-3 (RFC 5737)
    ipaddress.ip_network("224.0.0.0/4"),        # Multicast (RFC 5771)
    ipaddress.ip_network("240.0.0.0/4"),        # Reserved for future use (RFC 1112)
    ipaddress.ip_network("255.255.255.255/32"), # Broadcast

    # IPv6 Blocked & Reserved Networks
    ipaddress.ip_network("::/128"),             # Unspecified
    ipaddress.ip_network("::1/128"),            # Loopback
    ipaddress.ip_network("::ffff:0:0/96"),      # IPv4-mapped IPv6
    ipaddress.ip_network("64:ff9b::/96"),       # IPv4-IPv6 translation
    ipaddress.ip_network("100::/64"),           # Discard-only prefix
    ipaddress.ip_network("2001::/23"),          # IETF Protocol Assignments
    ipaddress.ip_network("2001:db8::/32"),      # Documentation
    ipaddress.ip_network("2002::/16"),          # 6to4
    ipaddress.ip_network("fc00::/7"),           # Unique local (ULA)
    ipaddress.ip_network("fe80::/10"),          # Link-local
    ipaddress.ip_network("ff00::/8"),           # Multicast
)

# =============================================================================
# Job Source Display & Attribution Protocol Invariants
# =============================================================================
SOURCE_DISPLAY_NAMES = {
    "adzuna": "Adzuna",
    "remotive": "Remotive",
    "jobicy": "Jobicy",
    "arbeitnow": "Arbeitnow",
    "linkedin": "LinkedIn",
    "greenhouse": "Greenhouse",
    "lever": "Lever",
    "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters",
    "workable": "Workable",
}

# Sources whose ToS require linking back to the source root domain rather than only deep links
ROOT_LINK_SOURCE_SLUGS = frozenset({"adzuna", "arbeitnow"})

# =============================================================================
# Account Lifecycle, Auth Tokens, AI Consent & PII Minimization Invariants
# =============================================================================
TOKEN_PURPOSE_PASSWORD_RESET: str = "password_reset"
TOKEN_PURPOSE_EMAIL_VERIFICATION: str = "email_verification"

CODE_AI_CONSENT_REQUIRED: str = "ai_consent_required"
CODE_EMAIL_NOT_VERIFIED: str = "email_not_verified"

PII_PLACEHOLDER_NAME: str = "[CANDIDATE]"
PII_PLACEHOLDER_EMAIL: str = "[EMAIL_REDACTED]"
PII_PLACEHOLDER_PHONE: str = "[PHONE_REDACTED]"
PII_PLACEHOLDER_LINK: str = "[LINK_REDACTED]"
PII_PLACEHOLDER_ADDRESS: str = "[ADDRESS_REDACTED]"

# AI tasks where candidate display name is permitted after contact/location PII removal
TASKS_REQUIRING_CANDIDATE_NAME = frozenset({"cover_letter"})
TASKS_FULL_PII_STRIP = frozenset({"job_analysis", "resume_match", "tailor_plan", "bullet_rewrite"})

# Technical time / serialization / streaming invariants
SECONDS_PER_MINUTE: int = 60
EXPORT_JSON_INDENT: int = 2
EXPORT_SPOOL_MEMORY_BYTES: int = 4 * 1024 * 1024
PROMPT_CLAIM_PREVIEW_LIMIT: int = 10

# Extension Auth & CSRF Invariants
EXTENSION_AUTH_TOKEN_PREFIX: str = "rezifi_ext_"
EXTENSION_PAIRING_CODE_PREFIX: str = "RESII-"
MIN_PAIRING_CODE_LENGTH: int = 8
EXPONENTIAL_BACKOFF_BASE: int = 2
# Explicit list of extension routes that authenticate via Bearer token or single-use pairing code
# (Cookie-authenticated web routes such as /pairing-code, /quick-pair, /devices MUST remain CSRF-protected)
EXTENSION_CSRF_EXEMPT_PATHS = frozenset({
    "/api/v3/extension/pair",
    "/api/v3/extension/disconnect",
    "/api/v3/extension/rotate-token",
    "/api/v3/extension/token/refresh",
    "/api/v3/extension/tailor",
    "/api/v3/extension/match",
    "/api/v3/extension/generate-answers",
    "/api/v3/extension/facts",
    "/api/v3/extension/track-application",
})

# Extension Q&A prompt context bounds (technical serialization invariants)
EXTENSION_QA_SKILLS_LIMIT: int = 25
EXTENSION_QA_EXPERIENCE_LIMIT: int = 6
EXTENSION_QA_EDUCATION_LIMIT: int = 3
EXTENSION_QA_PROJECTS_LIMIT: int = 5
EXTENSION_QA_ANSWER_MAX_CHARS: int = 1200
