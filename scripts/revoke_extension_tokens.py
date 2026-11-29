#!/usr/bin/env python3
"""
scripts/revoke_extension_tokens.py
One-time maintenance command that revokes ALL rows in extension_tokens and extension_pairing_codes.
Defaults to DRY-RUN mode. Pass --apply to execute the revocation.
"""

import sys
import argparse
from sqlalchemy import update
from api.db import SessionLocal
from api.models import ExtensionTokenModel, ExtensionPairingCodeModel


def revoke_all_extension_access(apply_changes: bool = False):
    print("=" * 60)
    print("REZIFI EXTENSION TOKENS & PAIRING CODES REVOCATION UTILITY")
    print("=" * 60)
    mode_str = "APPLY (CHANGES WILL BE COMMITTED)" if apply_changes else "DRY-RUN (NO CHANGES APPLIED)"
    print(f"Mode: {mode_str}\n")

    with SessionLocal() as db:
        # 1. Inspect extension_tokens
        tokens_total = db.query(ExtensionTokenModel).count()
        tokens_active = db.query(ExtensionTokenModel).filter(ExtensionTokenModel.revoked == False).count()
        print(f"[Extension Tokens]")
        print(f"  Total records   : {tokens_total}")
        print(f"  Active records  : {tokens_active} (to be marked revoked=True)")

        # 2. Inspect extension_pairing_codes
        codes_total = db.query(ExtensionPairingCodeModel).count()
        codes_active = db.query(ExtensionPairingCodeModel).filter(ExtensionPairingCodeModel.consumed == False).count()
        print(f"\n[Extension Pairing Codes]")
        print(f"  Total records   : {codes_total}")
        print(f"  Unconsumed codes: {codes_active} (to be marked consumed=True)")

        if not apply_changes:
            print("\n[DRY RUN COMPLETE] No records were modified.")
            print("To execute this revocation against the database, run:")
            print("  python scripts/revoke_extension_tokens.py --apply")
            return {
                "dry_run": True,
                "tokens_to_revoke": tokens_active,
                "codes_to_consume": codes_active
            }

        # Apply revocation
        print("\nApplying revocation...")
        tok_stmt = update(ExtensionTokenModel).where(ExtensionTokenModel.revoked == False).values(revoked=True)
        tok_res = db.execute(tok_stmt)

        code_stmt = update(ExtensionPairingCodeModel).where(ExtensionPairingCodeModel.consumed == False).values(consumed=True)
        code_res = db.execute(code_stmt)

        db.commit()
        print(f"SUCCESS: Revoked {tok_res.rowcount} extension tokens.")
        print(f"SUCCESS: Marked {code_res.rowcount} pairing codes as consumed.")
        return {
            "dry_run": False,
            "tokens_revoked": tok_res.rowcount,
            "codes_consumed": code_res.rowcount
        }


def main():
    parser = argparse.ArgumentParser(description="Revoke all extension tokens and pairing codes.")
    parser.add_argument("--apply", action="store_true", help="Execute the revocation (default is dry-run).")
    args = parser.parse_args()

    revoke_all_extension_access(apply_changes=args.apply)


if __name__ == "__main__":
    main()
