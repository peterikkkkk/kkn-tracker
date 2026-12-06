"""Membaca kunci & pengaturan.

Di GitHub Actions semuanya datang dari GitHub Secrets (environment variable).
Di Mac (uji lokal) kunci diambil dari macOS Keychain (lihat `python -m tracker simpan-kunci`),
file service account dari folder `secrets/` (tidak pernah di-commit).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS_DIR = ROOT / "secrets"
KEYCHAIN_SERVICE = "kkn-tracker"


class ConfigError(Exception):
    pass


def _keychain(name: str) -> str | None:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", name, "-w"],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = out.stdout.strip()
    return value or None


def _local_env() -> dict:
    """secrets/lokal.env berisi nilai yang BUKAN rahasia (SHEET_ID, CHANNEL_ID) untuk uji di Mac."""
    path = SECRETS_DIR / "lokal.env"
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    return values


def get(name: str, required: bool = True) -> str | None:
    value = os.environ.get(name) or _local_env().get(name) or _keychain(name)
    if required and not value:
        raise ConfigError(f"{name} belum diatur.")
    return value


def service_account_info() -> dict:
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if raw:
        return json.loads(raw)
    path = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    candidates = [Path(path)] if path else sorted(SECRETS_DIR.glob("*.json"))
    for p in candidates:
        if p.exists():
            return json.loads(p.read_text())
    raise ConfigError("Kunci service account Google tidak ditemukan.")
