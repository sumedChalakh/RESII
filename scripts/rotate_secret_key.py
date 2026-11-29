#!/usr/bin/env python3
"""
scripts/rotate_secret_key.py
Migration utility for rotating CREDENTIAL_ENCRYPTION_KEY.
Re-encrypts all stored encrypted API credentials in SQLite with zero downtime.
Defaults to DRY-RUN mode. Pass --apply to persist changes.
"""

import sys
import argparse
from typing import Optional
from api.db import SessionLocal
from api.models import AIProviderSettingModel
from api.crypto import decrypt_credential, encrypt_credential, mask_credential, DecryptionError
from api.config import settings


def rotate_credential_keys(old_key: str, new_key: str, apply_changes: bool = False):
    print("=" * 60)
    print("REZIFI CREDENTIAL ENCRYPTION KEY ROTATION UTILITY")
    print("=" * 60)
    mode_str = "APPLY (CHANGES WILL BE COMMITTED)" if apply_changes else "DRY-RUN (NO CHANGES APPLIED)"
    print(f"Mode: {mode_str}\n")

    if not old_key or len(old_key) < 16:
        raise ValueError("old-key must be provided and have minimum length 16.")
    if not new_key or len(new_key) < 16:
        raise ValueError("new-key must be provided and have minimum length 16.")
    if old_key == new_key:
        print("[NOOP] Old key and new key are identical. Nothing to rotate.")
        return {"rotated_count": 0, "dry_run": not apply_changes}

    with SessionLocal() as db:
        records = db.query(AIProviderSettingModel).all()
        print(f"Found {len(records)} AI provider setting records to inspect.\n")

        rotated_count = 0
        failed_count = 0

        for r in records:
            updated = False
            # 1. Primary key
            if r.api_key_encrypted and r.api_key_encrypted.startswith("v1:"):
                try:
                    plaintext = decrypt_credential(r.api_key_encrypted, key_override=old_key)
                    if plaintext:
                        new_cipher = encrypt_credential(plaintext, key_override=new_key)
                        masked = mask_credential(plaintext)
                        print(f"  [User {r.user_id}] Re-encrypting primary API key ({masked})")
                        if apply_changes:
                            r.api_key_encrypted = new_cipher
                        updated = True
                except DecryptionError as e:
                    print(f"  [ERROR] User {r.user_id} primary key failed to decrypt with old_key: {e}")
                    failed_count += 1

            # 2. Backup key
            if r.api_key_backup_encrypted and r.api_key_backup_encrypted.startswith("v1:"):
                try:
                    plaintext_bk = decrypt_credential(r.api_key_backup_encrypted, key_override=old_key)
                    if plaintext_bk:
                        new_cipher_bk = encrypt_credential(plaintext_bk, key_override=new_key)
                        masked_bk = mask_credential(plaintext_bk)
                        print(f"  [User {r.user_id}] Re-encrypting backup API key ({masked_bk})")
                        if apply_changes:
                            r.api_key_backup_encrypted = new_cipher_bk
                        updated = True
                except DecryptionError as e:
                    print(f"  [ERROR] User {r.user_id} backup key failed to decrypt with old_key: {e}")
                    failed_count += 1

            if updated:
                rotated_count += 1

        if not apply_changes:
            print(f"\n[DRY RUN COMPLETE] {rotated_count} records can be rotated successfully.")
            if failed_count > 0:
                print(f"[WARNING] {failed_count} credentials failed to decrypt with old_key.")
            print("Run with --apply to commit re-encryption to database.")
            return {"rotated_count": rotated_count, "dry_run": True, "failed_count": failed_count}

        db.commit()
        print(f"\n[SUCCESS] Successfully re-encrypted {rotated_count} credentials in database.")
        return {"rotated_count": rotated_count, "dry_run": False, "failed_count": failed_count}


def main():
    parser = argparse.ArgumentParser(description="Rotate CREDENTIAL_ENCRYPTION_KEY across stored credentials.")
    parser.add_argument("--old-key", default=getattr(settings, "CREDENTIAL_ENCRYPTION_KEY", None), help="Current encryption key.")
    parser.add_argument("--new-key", required=True, help="New encryption key to migrate to.")
    parser.add_argument("--apply", action="store_true", help="Execute and commit the re-encryption (default dry-run).")
    args = parser.parse_args()

    rotate_credential_keys(old_key=args.old_key, new_key=args.new_key, apply_changes=args.apply)


if __name__ == "__main__":
    main()
