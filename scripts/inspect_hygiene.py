import os
import sqlite3
import time

def inspect_hygiene(db_path="data/resii.db", uploads_dir="data/uploads"):
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = conn.cursor()

    now = time.time()
    session_max_age = 60 * 60 * 24 * 7  # 7 days
    session_idle_timeout = 60 * 60 * 24  # 24 hours

    print("=== [1] SESSIONS HYGIENE ===")
    cur.execute("SELECT COUNT(*) FROM sessions;")
    total_sess = cur.fetchone()[0]

    cur.execute("SELECT COUNT(*) FROM sessions WHERE revoked = 1;")
    revoked_sess = cur.fetchone()[0]

    cur.execute(f"""
        SELECT COUNT(*) FROM sessions 
        WHERE revoked = 0 
          AND ({now} - created_at > {session_max_age} OR {now} - last_active > {session_idle_timeout});
    """)
    expired_sess = cur.fetchone()[0]

    cur.execute(f"""
        SELECT COUNT(*) FROM sessions 
        WHERE revoked = 0 
          AND {now} - created_at <= {session_max_age} 
          AND {now} - last_active <= {session_idle_timeout};
    """)
    active_sess = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM sessions s 
        WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = s.user_id);
    """)
    orphan_sess = cur.fetchone()[0]

    print(f"Total Sessions:   {total_sess}")
    print(f"Active Sessions:  {active_sess}")
    print(f"Expired Sessions: {expired_sess}")
    print(f"Revoked Sessions: {revoked_sess}")
    print(f"Orphan Sessions:  {orphan_sess} (user missing)")

    print("\n=== [2] RESUMES & MANAGED FILES HYGIENE ===")
    cur.execute("SELECT COUNT(*) FROM resumes;")
    total_res = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM resumes r
        WHERE EXISTS (SELECT 1 FROM managed_files m WHERE m.resume_id = r.id);
    """)
    res_with_file = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM resumes r
        WHERE NOT EXISTS (SELECT 1 FROM managed_files m WHERE m.resume_id = r.id);
    """)
    res_without_file = cur.fetchone()[0]

    print(f"Total Resumes:                    {total_res}")
    print(f"Resumes with ManagedFile row:     {res_with_file}")
    print(f"Resumes without ManagedFile row:  {res_without_file}")

    print("\n=== [3] MANAGED FILES & DISK STORAGE ===")
    cur.execute("SELECT COUNT(*) FROM managed_files;")
    total_mf = cur.fetchone()[0]

    cur.execute("""
        SELECT COUNT(*) FROM managed_files m
        WHERE m.resume_id IS NOT NULL 
          AND NOT EXISTS (SELECT 1 FROM resumes r WHERE r.id = m.resume_id);
    """)
    mf_orphan_resume = cur.fetchone()[0]

    cur.execute("SELECT id, user_id, resume_id, original_filename, storage_path FROM managed_files;")
    mf_rows = cur.fetchall()
    conn.close()

    # Check disk uploads
    disk_files = []
    if os.path.exists(uploads_dir):
        for root, dirs, files in os.walk(uploads_dir):
            for f in files:
                rel_path = os.path.relpath(os.path.join(root, f), uploads_dir).replace("\\", "/")
                full_path = os.path.join(root, f).replace("\\", "/")
                disk_files.append((rel_path, full_path, os.path.getsize(full_path)))

    mf_storage_paths = set(r[4].replace("\\", "/") for r in mf_rows)

    # Check how many disk files have a managed_files row
    matched_disk = 0
    orphan_disk_files = []
    for rel_path, full_path, size in disk_files:
        # Check if full_path or rel_path or basename matches any storage_path
        matched = False
        for sp in mf_storage_paths:
            if sp == full_path or sp.endswith(rel_path) or os.path.basename(sp) == os.path.basename(rel_path):
                matched = True
                break
        if matched:
            matched_disk += 1
        else:
            orphan_disk_files.append((rel_path, size))

    missing_from_disk = 0
    for r in mf_rows:
        sp = r[4]
        if not os.path.exists(sp):
            missing_from_disk += 1

    print(f"Managed Files DB Rows:            {total_mf}")
    print(f"Managed Files with Dead resume_id:{mf_orphan_resume}")
    print(f"Managed Files Missing from Disk:  {missing_from_disk}")
    print(f"Physical Files on Disk:           {len(disk_files)}")
    print(f"Disk Files Linked to DB Row:      {matched_disk}")
    print(f"Orphan Disk Files (untracked):    {len(orphan_disk_files)}")
    if orphan_disk_files:
        print("\nFirst 5 Orphan Disk Files:")
        for of, sz in orphan_disk_files[:5]:
            print(f"  {of} ({sz} bytes)")

if __name__ == "__main__":
    inspect_hygiene()
