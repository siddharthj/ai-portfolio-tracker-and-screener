"""Load config/settings.yaml with config/local.yaml (personal, git-ignored) merged on top."""
from __future__ import annotations
from pathlib import Path
import yaml


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for k, v in (extra or {}).items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load(root: str = ".") -> dict:
    s = yaml.safe_load(open(Path(root) / "config/settings.yaml"))
    local = Path(root) / "config/local.yaml"
    return _merge(s, yaml.safe_load(local.read_text()) or {}) if local.exists() else s
