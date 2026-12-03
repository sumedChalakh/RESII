#!/usr/bin/env python3
"""
scripts/generate_config_docs.py

Generates docs/CONFIGURATION.md directly by introspecting api.config.Settings
and its Pydantic submodels. Ensures documentation stays 100% synchronized with code.
"""

import os
import sys
from typing import Any, List, Tuple, get_args, get_origin
from pydantic import BaseModel

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.config import Settings  # noqa: E402

SECRET_TOKENS = ("SECRET", "KEY", "PASSWORD", "TOKEN")


def _format_type(annotation: Any) -> str:
    if annotation is None:
        return "Any"
    origin = get_origin(annotation)
    if origin is not None:
        args = [a for a in get_args(annotation) if a is not type(None)]
        inner = ", ".join(_format_type(a) for a in args)
        if type(None) in get_args(annotation):
            return f"Optional[{inner}]"
        name = getattr(origin, "__name__", str(origin))
        return f"{name}[{inner}]"
    return getattr(annotation, "__name__", str(annotation))


def _resolve_env_var(field_name: str, field_info: Any) -> str:
    extra = field_info.json_schema_extra or {}
    if isinstance(extra, dict) and "env_var" in extra:
        return extra["env_var"] or "(internal invariant)"
    return field_name


def _format_default(val: Any, field_name: str) -> str:
    if any(tok in field_name for tok in SECRET_TOKENS):
        return "`(secret / unset by default)`" if not val else "`(masked)`"
    if isinstance(val, str):
        if REPO_ROOT.replace("\\", "/") in val.replace("\\", "/"):
            val = val.replace("\\", "/").replace(REPO_ROOT.replace("\\", "/"), ".")
        return f"`{val}`"
    if isinstance(val, list):
        return f"`{', '.join(str(x) for x in val)}`"
    return f"`{val}`"


def collect_config_rows(settings_cls=Settings) -> List[Tuple[str, str, str, str, str, str]]:
    """
    Introspect Settings & submodels.
    Returns list of (group, field_path, env_var, type_str, default_str, prod_req).
    """
    prod_required = {"SECRET_KEY", "CREDENTIAL_ENCRYPTION_KEY", "COOKIE_SECURE", "APP_NAME", "BRAND_DOMAIN", "SUPPORT_EMAIL"}

    top_rows = []
    sub_rows = []
    for top_name, top_info in settings_cls.model_fields.items():
        ann = top_info.annotation
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            for fname, finfo in ann.model_fields.items():
                val = finfo.default_factory() if finfo.default_factory is not None else finfo.default
                env_var = _resolve_env_var(fname, finfo)
                req = "Yes (prod)" if fname in prod_required else "No"
                sub_rows.append((
                    top_name,
                    f"{top_name}.{fname}",
                    env_var,
                    _format_type(finfo.annotation),
                    _format_default(val, fname),
                    req,
                ))
        else:
            val = top_info.default_factory() if top_info.default_factory is not None else top_info.default
            env_var = _resolve_env_var(top_name, top_info)
            req = "Yes (prod)" if top_name in prod_required else "No"
            top_rows.append((
                "core",
                top_name,
                env_var,
                _format_type(top_info.annotation),
                _format_default(val, top_name),
                req,
            ))

    return sub_rows + top_rows


def generate_markdown() -> str:
    rows = collect_config_rows(Settings)
    lines = [
        "# Rezifi Configuration Reference",
        "",
        "> Auto-generated from `api/config.py` by `scripts/generate_config_docs.py`. Do not edit manually.",
        "",
        f"Total configuration fields: **{len(rows)}**",
        "",
    ]

    grouped: dict[str, list] = {}
    for row in rows:
        grouped.setdefault(row[0], []).append(row)

    for group, items in grouped.items():
        lines.append(f"## Group: `{group}`")
        lines.append("")
        lines.append("| Field Path | Env Variable | Type | Default | Required in Prod |")
        lines.append("| --- | --- | --- | --- | --- |")
        for _, fpath, env_var, typ, default_s, req in items:
            env_disp = f"`{env_var}`" if not env_var.startswith("(") else env_var
            lines.append(f"| `{fpath}` | {env_disp} | `{typ}` | {default_s} | {req} |")
        lines.append("")

    return "\n".join(lines)


def main():
    out_path = os.path.join(REPO_ROOT, "docs", "CONFIGURATION.md")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    content = generate_markdown()
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"Generated {out_path} ({len(collect_config_rows())} settings documented).")


if __name__ == "__main__":
    main()
