"""Memanggil Gemini (tier gratis) dengan jeda dan model cadangan.

- Ada jeda antar permintaan supaya tidak lewat batas per menit.
- Kalau satu model kena kuota (429) / error, otomatis pindah ke model berikutnya.
- Kalau semua model gagal, pesan TIDAK dibuang: ia tetap 'antre' dan dicoba lagi di putaran berikutnya.
"""
from __future__ import annotations

import json
import re
import time

import requests

BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiUnavailable(Exception):
    def __init__(self, message: str, quota: bool = False):
        super().__init__(message)
        self.quota = quota


def _retry_delay(resp: requests.Response) -> float | None:
    try:
        for d in resp.json().get("error", {}).get("details", []):
            if d.get("@type", "").endswith("RetryInfo"):
                m = re.match(r"([\d.]+)s", d.get("retryDelay", ""))
                if m:
                    return float(m.group(1))
    except ValueError:
        pass
    return None


class Gemini:
    def __init__(self, api_key: str, models: list[str], delay_s: float = 7.0, log=print):
        self.s = requests.Session()
        self.s.headers.update({"x-goog-api-key": api_key})
        self.wanted = [m.strip() for m in models if m.strip()]
        self.delay = delay_s
        self.log = log
        self._last = 0.0
        self.exhausted: set[str] = set()
        self.models = self._resolve()

    def _resolve(self) -> list[str]:
        """Pakai model dari Pengaturan yang benar-benar tersedia; kalau tidak ada, pilih model 'flash' apa saja."""
        try:
            r = self.s.get(f"{BASE}/models", params={"pageSize": 1000}, timeout=30)
            r.raise_for_status()
            names = {
                m["name"].split("/")[-1]
                for m in r.json().get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])
            }
        except (requests.RequestException, ValueError, KeyError) as e:
            self.log(f"  (daftar model Gemini tidak bisa dibaca: {e}; pakai daftar dari Pengaturan)")
            return self.wanted
        chosen = [m for m in self.wanted if m in names]
        missing = [m for m in self.wanted if m not in names]
        if missing:
            self.log(f"  (model tidak tersedia, dilewati: {', '.join(missing)})")
        if not chosen:
            skip = ("image", "tts", "audio", "live", "embedding", "thinking", "exp", "preview")
            chosen = sorted(
                (n for n in names if "flash" in n and not any(k in n for k in skip)),
                reverse=True,
            )[:3]
            self.log(f"  (pakai model cadangan otomatis: {', '.join(chosen)})")
        return chosen

    def _wait(self):
        gap = time.time() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.time()

    def generate(self, system: str, parts: list[dict], schema: dict) -> tuple[dict, str]:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": schema,
                "temperature": 0.1,
            },
        }
        errors = []
        for model in self.models:
            if model in self.exhausted:
                continue
            for attempt in range(2):
                self._wait()
                try:
                    r = self.s.post(f"{BASE}/models/{model}:generateContent", json=body, timeout=120)
                except requests.RequestException as e:
                    errors.append(f"{model}: koneksi ({e.__class__.__name__})")
                    break
                if r.status_code == 429:
                    delay = _retry_delay(r)
                    if attempt == 0 and delay is not None and delay <= 60:
                        time.sleep(delay + 1)  # batas per menit: tunggu sebentar lalu coba lagi
                        continue
                    self.exhausted.add(model)
                    errors.append(f"{model}: kuota habis")
                    break
                if r.status_code == 404:
                    self.exhausted.add(model)
                    errors.append(f"{model}: model tidak ditemukan")
                    break
                if r.status_code >= 400:
                    errors.append(f"{model}: HTTP {r.status_code}")
                    if r.status_code >= 500 and attempt == 0:
                        time.sleep(5)
                        continue
                    break
                try:
                    data = r.json()
                    cands = data.get("candidates") or []
                    if not cands:
                        reason = data.get("promptFeedback", {}).get("blockReason", "kosong")
                        errors.append(f"{model}: jawaban kosong ({reason})")
                        break
                    text = "".join(
                        p.get("text", "")
                        for p in cands[0].get("content", {}).get("parts", [])
                        if not p.get("thought")
                    )
                    return json.loads(text), model
                except (ValueError, KeyError) as e:
                    errors.append(f"{model}: jawaban tidak valid ({e.__class__.__name__})")
                    break
        quota = bool(self.models) and all(m in self.exhausted for m in self.models)
        raise GeminiUnavailable("; ".join(errors)[:400] or "tidak ada model Gemini", quota=quota)
