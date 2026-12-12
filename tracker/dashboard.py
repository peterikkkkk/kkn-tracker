"""Membuat site/data.json: angka ringkas untuk dashboard publik.

Hanya angka agregat + nama anggota. TIDAK ada foto, link pesan, isi chat, atau keterangan belanja.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

from .rekap import problems, valid_rows
from .util import KATEGORI, now_wib, parse_date


def build_data(catatan: list[dict], members: list[str], settings: dict, antre: int = 0) -> dict:
    rows = valid_rows(catatan)
    today = now_wib().date()
    selesai = parse_date(settings.get("tanggal_selesai_kkn"))
    mulai = parse_date(settings.get("tanggal_mulai_kkn"))
    if mulai is None:
        mulai = min((r["_tgl"] for r in rows), default=today)
    akhir = min(today, selesai) if selesai else today
    akhir = max(akhir, max((r["_tgl"] for r in rows), default=akhir))
    hari = max(1, (akhir - mulai).days + 1)

    total = sum(r["_nom"] for r in rows)
    per_orang = defaultdict(int)
    per_kat = defaultdict(int)
    per_hari = defaultdict(int)
    orang_kat = defaultdict(lambda: defaultdict(int))
    for r in rows:
        per_orang[r.get("Anggota")] += r["_nom"]
        orang_kat[r.get("Anggota")][r.get("Kategori") or "Lainnya"] += r["_nom"]
        per_kat[r.get("Kategori") or "Lainnya"] += r["_nom"]
        per_hari[r["_tgl"]] += r["_nom"]

    names = list(members) + [n for n in per_orang if n not in members]
    harian = []
    d = mulai
    while d <= akhir:
        harian.append({"tanggal": d.isoformat(), "total": per_hari.get(d, 0)})
        d += dt.timedelta(days=1)

    n_members = max(1, len(members))
    return {
        "diperbarui": now_wib().strftime("%Y-%m-%dT%H:%M"),
        "mulai": mulai.isoformat(),
        "selesai": selesai.isoformat() if selesai else None,
        "hari_berjalan": hari,
        "total_hari_kkn": ((selesai - mulai).days + 1) if selesai else None,
        "total": total,
        "jumlah_catatan": len({str(r.get("Message ID")) for r in rows}),
        "jumlah_anggota": n_members,
        "rata_pribadi_per_hari": round(total / n_members / hari),
        "rata_kelompok_per_hari": round(total / hari),
        "perlu_dicek": len(problems(catatan)),
        "antre": antre,
        "anggota": sorted(
            ({"nama": n, "total": per_orang.get(n, 0), "per_hari": round(per_orang.get(n, 0) / hari),
              "kategori_terbesar": _terbesar(orang_kat.get(n), per_orang.get(n, 0))}
             for n in names),
            key=lambda x: -x["total"],
        ),
        "kategori": sorted(
            ({"nama": k, "total": per_kat.get(k, 0)} for k in KATEGORI if per_kat.get(k, 0) > 0),
            key=lambda x: -x["total"],
        ),
        "harian": harian,
    }


def _terbesar(kat: dict | None, total: int) -> dict | None:
    """Kategori pengeluaran terbesar satu anggota (seri: urutan daftar kategori)."""
    if not kat or total <= 0:
        return None
    nama = max(kat, key=lambda k: (kat[k], -KATEGORI.index(k) if k in KATEGORI else -99))
    return {"nama": nama, "total": kat[nama], "persen": round(kat[nama] / total * 100)}


def write_data(data: dict, out: str) -> Path:
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return path
