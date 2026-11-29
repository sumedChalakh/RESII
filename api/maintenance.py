"""
Data Hygiene & Maintenance Module for RESII.
Provides automated and CLI maintenance operations:
1. Purges expired/revoked sessions older than 7 days.
2. Purges expired or consumed extension pairing codes older than 24 hours.
3. Audits and cleans up orphan upload files in managed storage.
"""
import os
import time
import argparse
import logging
from typing import Dict, Any, List, Tuple, Optional
from sqlalchemy.orm import Session
from api.db import SessionLocal
from api.config import settings
from api.models import SessionModel, ExtensionPairingCodeModel, ManagedFileModel
from api.auth import purge_expired_sessions

logger = logging.getLogger("resii.maintenance")


def purge_sessions(db: Session, max_age_seconds: Optional[int] = None, dry_run: bool = True) -> int:
    """
    Purges revoked sessions and sessions inactive past retention duration.
    """
    retention = max_age_seconds if max_age_seconds is not None else settings.SESSION_PURGE_RETENTION_SECONDS
    cutoff = time.time() - retention
    query = db.query(SessionModel).filter(
        (SessionModel.revoked == True) | (SessionModel.last_active < cutoff)
    )
    count = query.count()
    if not dry_run and count > 0:
        deleted = query.delete(synchronize_session=False)
        db.commit()
        return deleted
    return count


def purge_pairing_codes(db: Session, max_age_seconds: Optional[int] = None, dry_run: bool = True) -> int:
    """
    Purges consumed or expired pairing codes older than retention duration.
    """
    retention = max_age_seconds if max_age_seconds is not None else settings.PAIRING_CODE_PURGE_RETENTION_SECONDS
    now = time.time()
    cutoff = now - retention
    query = db.query(ExtensionPairingCodeModel).filter(
        (ExtensionPairingCodeModel.consumed == True) | (ExtensionPairingCodeModel.expires_at < now),
        ExtensionPairingCodeModel.created_at < cutoff
    )
    count = query.count()
    if not dry_run and count > 0:
        deleted = query.delete(synchronize_session=False)
        db.commit()
        return deleted
    return count


def audit_orphan_uploads(
    db: Session,
    uploads_dir: Optional[str] = None,
    delete_orphans: Optional[bool] = None,
    dry_run: bool = True
) -> Dict[str, Any]:
    """
    Scans physical storage against ManagedFileModel records.
    Identifies untracked/orphan files on disk.
    Only deletes orphan files if delete_orphans is True AND dry_run is False.
    """
    should_delete = delete_orphans if delete_orphans is not None else settings.MAINTENANCE_AUTO_DELETE_ORPHANS
    target_dir = (uploads_dir or settings.STORAGE_DIR).replace("\\", "/")
    if not os.path.exists(target_dir):
        return {
            "total_disk_files": 0,
            "linked_files": 0,
            "orphan_files": [],
            "deleted_orphans": 0
        }

    # Query all active storage basenames from database
    mf_rows = db.query(ManagedFileModel.storage_path).all()
    tracked_basenames = {os.path.basename(r[0].replace("\\", "/")) for r in mf_rows}

    disk_files = []
    for root, dirs, files in os.walk(target_dir):
        for f in files:
            full_path = os.path.join(root, f).replace("\\", "/")
            disk_files.append((f, full_path, os.path.getsize(full_path)))

    orphan_files = []
    linked_count = 0
    for basename, full_path, size in disk_files:
        if basename in tracked_basenames:
            linked_count += 1
        else:
            orphan_files.append({"filename": basename, "path": full_path, "size_bytes": size})

    deleted_count = 0
    if should_delete and not dry_run:
        for orphan in orphan_files:
            try:
                if os.path.exists(orphan["path"]):
                    os.remove(orphan["path"])
                    deleted_count += 1
            except Exception as e:
                logger.warning(f"Could not remove orphan upload {orphan['path']}: {e}")

    return {
        "total_disk_files": len(disk_files),
        "linked_files": linked_count,
        "orphan_count": len(orphan_files),
        "orphan_files": orphan_files,
        "deleted_count": deleted_count
    }


def run_maintenance(
    db: Session,
    dry_run: bool = True,
    delete_orphans: Optional[bool] = None,
    uploads_dir: Optional[str] = None
) -> Dict[str, Any]:
    """
    Runs unified maintenance pipeline.
    Default mode is strictly DRY-RUN.
    """
    should_delete = delete_orphans if delete_orphans is not None else settings.MAINTENANCE_AUTO_DELETE_ORPHANS
    sessions_purged = purge_sessions(db, dry_run=dry_run)
    codes_purged = purge_pairing_codes(db, dry_run=dry_run)
    uploads_audit = audit_orphan_uploads(
        db,
        uploads_dir=uploads_dir,
        delete_orphans=should_delete,
        dry_run=dry_run
    )

    return {
        "dry_run": dry_run,
        "sessions_purged": sessions_purged,
        "pairing_codes_purged": codes_purged,
        "uploads": uploads_audit
    }


def main():
    parser = argparse.ArgumentParser(description="RESII Database & Storage Maintenance CLI")
    subparsers = parser.add_subparsers(dest="command")

    purge_parser = subparsers.add_parser("purge", help="Purge expired sessions, pairing codes, and audit uploads.")
    purge_parser.add_argument(
        "--dry-run",
        dest="dry_run",
        action="store_true",
        default=True,
        help="Simulate purge without writing changes (DEFAULT)."
    )
    purge_parser.add_argument(
        "--execute",
        dest="dry_run",
        action="store_false",
        help="Execute destructive purge operations."
    )
    purge_parser.add_argument(
        "--delete-orphans",
        dest="delete_orphans",
        action="store_true",
        default=False,
        help="Explicitly delete untracked/orphan files in storage directory (only with --execute)."
    )

    args = parser.parse_args()

    if args.command == "purge" or args.command is None:
        mode_str = "DRY RUN (No changes will be applied)" if args.dry_run else "LIVE EXECUTION"
        print(f"==================================================")
        print(f"RESII MAINTENANCE RUN: {mode_str}")
        print(f"==================================================")

        with SessionLocal() as db:
            result = run_maintenance(
                db,
                dry_run=args.dry_run,
                delete_orphans=args.delete_orphans
            )

        verb = "Would purge" if args.dry_run else "Successfully purged"
        print(f"- Stale / Revoked Sessions: {verb} {result['sessions_purged']} record(s)")
        print(f"- Expired Pairing Codes:   {verb} {result['pairing_codes_purged']} record(s)")
        print(f"- Storage Audit:")
        print(f"    Total files on disk:   {result['uploads']['total_disk_files']}")
        print(f"    Linked files:          {result['uploads']['linked_files']}")
        print(f"    Orphan files:          {result['uploads']['orphan_count']}")
        if result['uploads']['orphan_count'] > 0:
            for o in result['uploads']['orphan_files'][:5]:
                print(f"      * {o['filename']} ({o['size_bytes']} bytes)")
            if len(result['uploads']['orphan_files']) > 5:
                print(f"      ... and {len(result['uploads']['orphan_files']) - 5} more")

        if args.delete_orphans:
            action_verb = "Would delete" if args.dry_run else "Deleted"
            print(f"    {action_verb} {result['uploads']['deleted_count']} orphan file(s).")
        else:
            print("    (Orphan file deletion skipped; pass --delete-orphans to remove)")

        print("==================================================")


if __name__ == "__main__":
    main()
