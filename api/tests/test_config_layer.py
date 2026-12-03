import os
import tempfile
import pytest
from api.config import Settings, validate_production_config, KNOWN_DEFAULT_SECRETS
from scripts.init_env import generate_env_file
from scripts.rotate_secret_key import rotate_credential_keys, derive_legacy_key
from api.db import SessionLocal
from api.models import AIProviderSettingModel, UserModel
from api.crypto import encrypt_credential, decrypt_credential
from api.security import hash_password


def test_init_env_generates_valid_keys():
    """Verify scripts/init_env.py generates strong keys and proper structure."""
    with tempfile.TemporaryDirectory() as tmpdir:
        env_file = os.path.join(tmpdir, ".env")
        assert generate_env_file(force=True, output_path=env_file) is True
        assert os.path.isfile(env_file)

        with open(env_file, "r", encoding="utf-8") as f:
            content = f.read()

        assert "SECRET_KEY=" in content
        assert "CREDENTIAL_ENCRYPTION_KEY=" in content
        assert "DEMO_USER_PASSWORD=" in content
        assert "APP_NAME=Rezifi" in content
        assert "RATE_LIMIT_LOGIN=5/60s" in content


def test_validate_production_config_guards():
    """Verify strict fail-fast validation in production mode."""
    # 1. Weak/default SECRET_KEY fails
    s1 = Settings(
        security={"ENVIRONMENT": "production", "SECRET_KEY": "weak_secret", "COOKIE_SECURE": True, "CREDENTIAL_ENCRYPTION_KEY": "a"*32, "DEMO_MODE_ENABLED": False},
        branding={"APP_NAME": "Rezifi", "BRAND_DOMAIN": "rezifi.com", "SUPPORT_EMAIL": "support@rezifi.com"}
    )
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s1)
    assert "SECRET_KEY" in str(exc.value)

    # 2. Insecure cookie fails
    s2 = Settings(
        security={"ENVIRONMENT": "production", "SECRET_KEY": "a"*32, "COOKIE_SECURE": False, "CREDENTIAL_ENCRYPTION_KEY": "b"*32, "DEMO_MODE_ENABLED": False},
        branding={"APP_NAME": "Rezifi", "BRAND_DOMAIN": "rezifi.com", "SUPPORT_EMAIL": "support@rezifi.com"}
    )
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s2)
    assert "COOKIE_SECURE" in str(exc.value)

    # 3. Missing/weak encryption key fails
    s3 = Settings(
        security={"ENVIRONMENT": "production", "SECRET_KEY": "a"*32, "COOKIE_SECURE": True, "CREDENTIAL_ENCRYPTION_KEY": "short", "DEMO_MODE_ENABLED": False},
        branding={"APP_NAME": "Rezifi", "BRAND_DOMAIN": "rezifi.com", "SUPPORT_EMAIL": "support@rezifi.com"}
    )
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s3)
    assert "CREDENTIAL_ENCRYPTION_KEY" in str(exc.value)

    # 4. Demo mode enabled in production fails
    s4 = Settings(
        security={"ENVIRONMENT": "production", "SECRET_KEY": "a"*32, "COOKIE_SECURE": True, "CREDENTIAL_ENCRYPTION_KEY": "b"*32, "DEMO_MODE_ENABLED": True},
        branding={"APP_NAME": "Rezifi", "BRAND_DOMAIN": "rezifi.com", "SUPPORT_EMAIL": "support@rezifi.com"}
    )
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s4)
    assert "RESII_DEMO_MODE" in str(exc.value)

    # 5. Localhost brand domain in production fails
    s5 = Settings(
        security={"ENVIRONMENT": "production", "SECRET_KEY": "a"*32, "COOKIE_SECURE": True, "CREDENTIAL_ENCRYPTION_KEY": "b"*32, "DEMO_MODE_ENABLED": False},
        branding={"APP_NAME": "Rezifi", "BRAND_DOMAIN": "localhost", "SUPPORT_EMAIL": "support@rezifi.com"}
    )
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s5)
    assert "BRAND_DOMAIN" in str(exc.value)

    # 6. Development mode ALSO refuses to start if SECRET_KEY or CREDENTIAL_ENCRYPTION_KEY is missing
    s6 = Settings(security={"ENVIRONMENT": "development", "SECRET_KEY": "", "CREDENTIAL_ENCRYPTION_KEY": "b"*32})
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s6)
    assert "SECRET_KEY" in str(exc.value)

    s7 = Settings(security={"ENVIRONMENT": "development", "SECRET_KEY": "a"*32, "CREDENTIAL_ENCRYPTION_KEY": ""})
    with pytest.raises(RuntimeError) as exc:
        validate_production_config(s7)
    assert "CREDENTIAL_ENCRYPTION_KEY" in str(exc.value)


def test_rotate_secret_key_re_encrypts_credentials():
    """Verify scripts/rotate_secret_key.py successfully migrates stored API keys."""
    old_key = "old_secret_encryption_key_at_least_32_chars!"
    new_key = "new_secret_encryption_key_at_least_32_chars!"
    test_raw_secret = "sk-live-1234567890abcdefghijklmnopqrstuvwxyz"

    target_uid = ""
    with SessionLocal() as db:
        user = db.query(UserModel).first()
        if not user:
            user = UserModel(id="usr_rot_test", email="rot_test@example.com", password_hash=hash_password("pw"))
            db.add(user)
            db.commit()
        target_uid = str(user.id)

        initial_cipher = encrypt_credential(test_raw_secret, key_override=old_key)
        setting = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == target_uid).first()
        if not setting:
            setting = AIProviderSettingModel(
                user_id=target_uid,
                provider="openrouter",
                model="openrouter/free",
                api_key_encrypted=initial_cipher
            )
            db.add(setting)
        else:
            setting.api_key_encrypted = initial_cipher
        db.commit()

    # Dry run
    dry_res = rotate_credential_keys(old_key=old_key, new_key=new_key, apply_changes=False)
    assert dry_res["dry_run"] is True
    assert dry_res["rotated_count"] >= 1

    # Verify not changed yet
    with SessionLocal() as db:
        s = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == target_uid).first()
        assert decrypt_credential(s.api_key_encrypted, key_override=old_key) == test_raw_secret

    # Apply
    apply_res = rotate_credential_keys(old_key=old_key, new_key=new_key, apply_changes=True)
    assert apply_res["dry_run"] is False
    assert apply_res["rotated_count"] >= 1

    # Verify decrypted with new_key
    with SessionLocal() as db:
        s = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == target_uid).first()
        assert decrypt_credential(s.api_key_encrypted, key_override=new_key) == test_raw_secret


def test_rotate_legacy_secret_derived_credentials():
    """Verify legacy SECRET_KEY-derived credentials migrate cleanly via --old-secret."""
    legacy_secret = "resii_super_secret_development_session_key_2026"
    new_key = "explicit_new_credential_encryption_key_32_bytes!"
    raw_secret = "sk-legacy-derived-secret-0123456789abcdef"

    derived_old = derive_legacy_key(legacy_secret)
    legacy_cipher = encrypt_credential(raw_secret, key_override=derived_old)

    uid = "usr_legacy_cred_mig"
    with SessionLocal() as db:
        if not db.query(UserModel).filter(UserModel.id == uid).first():
            db.add(UserModel(id=uid, email="legacy_mig@example.com", name="Legacy Mig", password_hash=hash_password("pw"), created_at="2026-01-01T00:00:00Z"))
            db.commit()
        s = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == uid).first()
        if not s:
            s = AIProviderSettingModel(user_id=uid, provider="openrouter", model="openrouter/free", api_key_encrypted=legacy_cipher)
            db.add(s)
        else:
            s.api_key_encrypted = legacy_cipher
        db.commit()

    res = rotate_credential_keys(old_secret=legacy_secret, new_key=new_key, apply_changes=True)
    assert res["rotated_count"] >= 1

    with SessionLocal() as db:
        s_after = db.query(AIProviderSettingModel).filter(AIProviderSettingModel.user_id == uid).first()
        assert decrypt_credential(s_after.api_key_encrypted, key_override=new_key) == raw_secret


def test_env_example_and_configuration_docs_cover_all_settings():
    """Introspect Settings dynamically and verify .env.example + docs/CONFIGURATION.md cover every field."""
    import re
    from pydantic import BaseModel
    from api.config import Settings
    from scripts.generate_config_docs import generate_markdown

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(root, ".env.example"), "r", encoding="utf-8") as f:
        env_text = f.read()

    # Extract all non-comment VAR= keys in .env.example (allowing empty values)
    documented_keys = set(re.findall(r"^([A-Z0-9_]+)\s*=", env_text, flags=re.MULTILINE))

    expected_env_vars = set()
    for top_name, top_info in Settings.model_fields.items():
        ann = top_info.annotation
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            for fname, finfo in ann.model_fields.items():
                extra = finfo.json_schema_extra or {}
                if isinstance(extra, dict) and "env_var" in extra:
                    ev = extra["env_var"]
                    if ev:
                        expected_env_vars.add(ev)
                else:
                    expected_env_vars.add(fname)
        else:
            extra = top_info.json_schema_extra or {}
            if isinstance(extra, dict) and "env_var" in extra:
                ev = extra["env_var"]
                if ev:
                    expected_env_vars.add(ev)
            else:
                expected_env_vars.add(top_name)

    missing = expected_env_vars - documented_keys
    assert not missing, f"Settings env vars missing from .env.example: {sorted(missing)}"

    # Verify docs/CONFIGURATION.md documents every Settings field path
    from scripts.generate_config_docs import collect_config_rows
    cfg_doc_path = os.path.join(root, "docs", "CONFIGURATION.md")
    assert os.path.isfile(cfg_doc_path), "docs/CONFIGURATION.md was not generated"
    with open(cfg_doc_path, "r", encoding="utf-8") as f:
        cfg_doc_text = f.read()
    for _, field_path, env_var, _, _, _ in collect_config_rows():
        assert f"`{field_path}`" in cfg_doc_text, f"{field_path} missing from docs/CONFIGURATION.md"
        if not env_var.startswith("("):
            assert f"`{env_var}`" in cfg_doc_text, f"{env_var} missing from docs/CONFIGURATION.md"
