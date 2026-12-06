"""Rekap harian (dikirim 23.00 WIB) dan ringkasan angka (juga dipakai dashboard)."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from .util import parse_date, parse_int, rupiah, tgl_panjang, tgl_pendek


def valid_rows(catatan: list[dict], status: str = "tercatat") -> list[dict]:
    out = []
    for r in catatan:
        if str(r.get("Status", "")).strip().lower() != status:
            continue
        d = parse_date(r.get("Tanggal"))
        n = parse_int(r.get("Nominal"))
        if d is None or n is None:
            continue
        out.append({**r, "_tgl": d, "_nom": n})
    return out


def problems(catatan: list[dict]) -> list[dict]:
    return [r for r in catatan if str(r.get("Status", "")).strip().lower() in ("perlu dicek", "belum lengkap")]


def build_rekap(catatan: list[dict], members: list[str], today: dt.date, antre: int = 0,
                link: str = "") -> str:
    rows = valid_rows(catatan)
    hari_ini = [r for r in rows if r["_tgl"] == today]
    sampai = [r for r in rows if r["_tgl"] <= today]

    lines = [f"📊 **Rekap {tgl_panjang(today)}**", ""]
    total_hari = sum(r["_nom"] for r in hari_ini)
    lines.append(f"Total kelompok hari ini: **{rupiah(total_hari)}**")
    if hari_ini:
        kat = defaultdict(int)
        for r in hari_ini:
            kat[r.get("Kategori") or "Lainnya"] += r["_nom"]
        top = max(kat.items(), key=lambda kv: kv[1])
        lines.append(f"Kategori terbanyak: {top[0]} ({rupiah(top[1])})")
        per = defaultdict(int)
        for r in hari_ini:
            per[r.get("Anggota")] += r["_nom"]
        lines.append("")
        lines.append("Per orang hari ini:")
        for name in sorted(per, key=lambda n: -per[n]):
            lines.append(f"• {name}: {rupiah(per[name])}")
        kosong = [m for m in members if m not in per]
        if kosong:
            lines.append(f"• Belum ada catatan: {', '.join(kosong)}")
    else:
        lines.append("Belum ada pengeluaran yang tercatat hari ini.")
    lines.append("")
    lines.append(f"Total sejak awal KKN s.d. {tgl_pendek(today)}: **{rupiah(sum(r['_nom'] for r in sampai))}**")

    prob = problems(catatan)
    if prob or antre:
        lines.append("")
        lines.append("⚠️ **Perlu dicek:**")
        for r in prob[:15]:
            d = parse_date(r.get("Tanggal"))
            isi = (r.get("Keterangan") or "").strip() or "-"
            alasan = (r.get("Alasan") or r.get("Status") or "").strip()
            link_msg = r.get("Link Pesan") or ""
            lines.append(f"• {r.get('Pengirim') or r.get('Anggota')} · {tgl_pendek(d) if d else '-'} · {isi}"
                         f" — {alasan}" + (f" ({link_msg})" if link_msg else ""))
        if len(prob) > 15:
            lines.append(f"• …dan {len(prob) - 15} lainnya (lihat Sheets)")
        if antre:
            lines.append(f"• {antre} pesan masih antre dibaca AI (akan dicoba lagi otomatis)")
    if link:
        lines.append("")
        lines.append(f"Dashboard: <{link}>")
    return "\n".join(lines)


def split_message(text: str, limit: int = 1900) -> list[str]:
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    return chunks
