import os
import sys
import sqlite3
import re
from collections import defaultdict
import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from api.config import settings

def mask_email(email: str) -> str:
    if not email or "@" not in email:
        return "****"
    user_part, domain = email.split("@", 1)
    if len(user_part) <= 4:
        masked_user = user_part[:1] + "***"
    else:
        masked_user = user_part[:4] + "***"
    return f"{masked_user}@{domain}"

def mask_id(uid: str) -> str:
    if not uid:
        return "****"
    return uid[:6] + "***"

def classify_users(db_path="data/resii.db"):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = conn.cursor()

    cur.execute("""
        SELECT 
            u.id, u.email, u.name, u.role, u.created_at,
            (SELECT COUNT(*) FROM resumes r WHERE r.user_id = u.id) as res_count,
            (SELECT COUNT(*) FROM user_profiles p WHERE p.user_id = u.id) as prof_count,
            (SELECT COUNT(*) FROM sessions s WHERE s.user_id = u.id) as sess_count,
            (SELECT COUNT(*) FROM job_applications a WHERE a.user_id = u.id) as app_count,
            (SELECT COUNT(*) FROM managed_files m WHERE m.user_id = u.id) as file_count
        FROM users u
        ORDER BY u.created_at ASC;
    """)
    rows = cur.fetchall()
    conn.close()

    total_users = len(rows)
    print(f"Total Users Analyzed: {total_users}\n")

    # Grouping categories
    groups = defaultdict(list)

    # Let's inspect email patterns and timestamps
    for r in rows:
        uid, email, name, role, created_at, res_count, prof_count, sess_count, app_count, file_count = r
        activity_sum = res_count + prof_count + sess_count + app_count + file_count
        lower_email = email.lower()
        domain = lower_email.split("@")[1] if "@" in lower_email else "unknown"

        demo_email = settings.security.DEMO_USER_EMAIL.lower()
        demo_uid = settings.security.DEMO_USER_ID
        brand_dom = settings.branding.BRAND_DOMAIN.lower()

        # Categorize
        if lower_email == demo_email or uid == demo_uid:
            category = "Seed Demo Account"
        elif domain in ("example.com", "test.com", "example.org"):
            if "load_" in lower_email or "burst_" in lower_email or "stress_" in lower_email:
                category = "Synthetic: Load/Stress Test Accounts (@example.com/@test.com)"
            elif re.search(r"(test|uuid|mock|auth_|sess_|user_|usr_|ext_|pair_)", lower_email):
                category = "Synthetic: Automated Test Suite Accounts (@example.com/@test.com)"
            else:
                category = "Synthetic: Other Test Domain Accounts (@example.com)"
        elif domain in (brand_dom, "resii.com", "rezifi.com") and lower_email != demo_email:
            category = f"Internal Team / Domain Accounts (@{brand_dom})"
        elif any(domain.endswith(d) for d in ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me", "protonmail.com")):
            # Real public email domain
            if re.search(r"^(test|mock|fake|sample|[0-9a-f]{8}_)", lower_email):
                category = "Synthetic / Disposable Test on Public Domain"
            else:
                category = "Real / Production Candidate Users (Public Mail Providers)"
        else:
            # Custom domain
            category = "Real / Custom Domain Candidate Users"

        groups[category].append({
            "id": uid,
            "email": email,
            "name": name,
            "created_at": created_at,
            "resumes": res_count,
            "profiles": prof_count,
            "sessions": sess_count,
            "applications": app_count,
            "files": file_count,
            "activity_sum": activity_sum
        })

    # Summary report
    print(f"{'Category':<55} | {'Count':<6} | {'% Total':<8} | {'Active Users (res/app > 0)'}")
    print("-" * 95)
    for cat, members in sorted(groups.items(), key=lambda x: len(x[1]), reverse=True):
        count = len(members)
        pct = (count / total_users) * 100
        active = sum(1 for m in members if (m['resumes'] > 0 or m['applications'] > 0 or m['profiles'] > 0))
        print(f"{cat:<55} | {count:<6} | {pct:>6.1f}% | {active}")

    print("\n" + "=" * 95)
    print("REPRESENTATIVE SAMPLES (MASKED) PER CATEGORY")
    print("=" * 95)
    for cat, members in sorted(groups.items(), key=lambda x: len(x[1]), reverse=True):
        print(f"\n--- {cat} (Total: {len(members)}) ---")
        samples = members[:5]
        for s in samples:
            print(f"  ID: {mask_id(s['id'])} | Email: {mask_email(s['email']):<25} | Created: {s['created_at'][:19]} | Resumes: {s['resumes']} | Files: {s['files']} | Apps: {s['applications']}")

if __name__ == "__main__":
    classify_users()
