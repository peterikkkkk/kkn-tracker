"""Mengubah hasil bacaan AI menjadi baris Catatan + teks balasan bot.

Bagian ini sengaja TANPA internet supaya bisa diuji offline (lihat tests/).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from .sheets import Member, match_member
from .util import KATEGORI, parse_date, rupiah, tgl_pendek

FOOTER_TANYA = "_Jawab dengan **Reply** ke pesan ini ya._"


@dataclass
class Context:
    msg_id: str
    sender: Member
    sent_date: dt.date
    members: list[Member]
    link: str
    batas_wajar: int = 1_500_000
    mulai: dt.date | None = None
    selesai: dt.date | None = None
    correction: bool = False
    now_iso: str = ""


@dataclass
class Outcome:
    pesan_status: str               # selesai / perlu dicek / belum lengkap / diabaikan / ditolak / dibatalkan
    rows: list[dict] = field(default_factory=list)
    reply: str | None = None
    reaction: str | None = None     # ✅ ❓ 🚫 atau None
    change_rows: bool = True        # False = catatan lama dibiarkan apa adanya


def _row(ctx: Context, i: int, **kw) -> dict:
    base = {
        "ID": f"{ctx.msg_id}-{i}",
        "Message ID": str(ctx.msg_id),
        "Pengirim": ctx.sender.nama,
        "Link Pesan": ctx.link,
        "Dicatat Pada": ctx.now_iso,
        "Alasan": "",
    }
    base.update(kw)
    return base


def placeholder(ctx: Context, alasan: str, anggota: str | None = None, keterangan: str = "") -> dict:
    return _row(ctx, 1, Tanggal=ctx.sent_date.isoformat(), Anggota=anggota or ctx.sender.nama,
                Kategori="Lainnya", Nominal="", **{"Total Transaksi": ""}, Dibagi="",
                Keterangan=keterangan, Status="perlu dicek", Alasan=alasan, **{"Sumber Tanggal": "pesan"})


def evaluate(ai: dict, ctx: Context) -> Outcome:
    jenis = (ai.get("jenis") or "").strip()
    items = ai.get("item") or []

    if jenis == "proker":
        return Outcome("ditolak", [], "🚫 Pengeluaran proker tidak dicatat di sini ya.", "🚫")
    if jenis == "online":
        return Outcome("ditolak", [], "🚫 Belanja online (Shopee dll.) tidak dicatat di sini ya.", "🚫")
    if jenis == "batal" and ctx.correction:
        return Outcome("dibatalkan", [], "🗑️ Catatan dibatalkan.", None)
    if jenis in ("bukan_pengeluaran", "batal") or (jenis == "pengeluaran" and not items):
        return Outcome("diabaikan", [], None, None, change_rows=False)
    if jenis == "ragu":
        q = (ai.get("pertanyaan") or "").strip() or "Aku kurang yakin membacanya. Nominal dan keterangannya berapa?"
        alasan = (ai.get("alasan") or q).strip()
        ket = (items[0].get("keterangan") if items else "") or ""
        row = placeholder(ctx, alasan, keterangan=ket)
        if items and (items[0].get("total") or 0) > 0:
            row["Total Transaksi"] = int(items[0]["total"])
        return Outcome("perlu dicek", [row], f"❓ {q}\n{FOOTER_TANYA}", "❓")

    rows: list[dict] = []
    lines: list[str] = []
    statuses: list[str] = []
    n_row = 0
    for item in items:
        res = _evaluate_item(item, ctx)
        for r in res["rows"]:
            n_row += 1
            r["ID"] = f"{ctx.msg_id}-{n_row}"
            rows.append(r)
        lines.extend(res["lines"])
        statuses.append(res["status"])

    if "perlu dicek" in statuses:
        status = "perlu dicek"
    elif "belum lengkap" in statuses:
        status = "belum lengkap"
    else:
        status = "selesai"
    reply = "\n".join(lines)
    if status != "selesai":
        reply += "\n" + FOOTER_TANYA
    if ctx.correction:
        reply = "✏️ Diperbarui:\n" + reply
    return Outcome(status, rows, reply, "✅" if status == "selesai" else "❓")


def _evaluate_item(item: dict, ctx: Context) -> dict:
    ket = (item.get("keterangan") or "").strip() or "Pengeluaran"
    kategori = item.get("kategori") if item.get("kategori") in KATEGORI else "Lainnya"
    total = int(item.get("total") or 0)

    payer = ctx.sender
    untuk = (item.get("untuk") or "").strip()
    problem = None
    if untuk:
        m = match_member(ctx.members, untuk)
        if m:
            payer = m
        else:
            problem = ("perlu dicek", f"\"{untuk}\" tidak ada di daftar anggota. Ini untuk siapa?")

    # Tanggal: chat > struk > tanggal pesan
    d = parse_date(item.get("tanggal")) if item.get("tanggal") else None
    sumber = item.get("sumber_tanggal") or "pesan"
    if d is None:
        d, sumber = ctx.sent_date, "pesan"
    if not problem and d > ctx.sent_date:
        d, sumber = ctx.sent_date, "pesan"
    if not problem and ((ctx.mulai and d < ctx.mulai) or (ctx.selesai and d > ctx.selesai)):
        problem = ("perlu dicek", f"Tanggalnya {tgl_pendek(d)} {d.year}, di luar masa KKN. Benar tanggal segitu?")

    if not problem and total <= 0:
        problem = ("perlu dicek", f"Nominal \"{ket}\" berapa?")
    if not problem and not item.get("yakin", True):
        problem = ("perlu dicek", (item.get("catatan_ragu") or "").strip()
                   or f"Aku kurang yakin nominal \"{ket}\" {rupiah(total)}. Benar?")
    if not problem and not ctx.correction and total > ctx.batas_wajar:
        problem = ("perlu dicek", f"Nominal {rupiah(total)} untuk \"{ket}\" cukup besar. Benar segitu? "
                                  "Balas \"benar\" kalau sudah sesuai.")

    # Patungan
    n = 1
    shares: list[Member] = [payer]
    outsiders: list[str] = []
    if not problem and item.get("patungan"):
        names = [p.strip() for p in (item.get("peserta") or []) if p and p.strip()]
        for p in names:
            m = match_member(ctx.members, p)
            if m is payer:
                continue
            if m and m not in shares:
                shares.append(m)
            elif not m and p.lower() not in [o.lower() for o in outsiders]:
                outsiders.append(p)
        disebut = len(shares) + len(outsiders)
        jumlah = item.get("jumlah_orang")
        if not names:
            problem = ("belum lengkap", f"Patungan {rupiah(total)} ({ket}). Bagi ke siapa saja?")
        elif jumlah and int(jumlah) != disebut:
            problem = ("belum lengkap", f"Katanya dibagi {jumlah}, tapi yang disebut {disebut} orang "
                                        f"(termasuk {payer.nama}). Siapa saja tepatnya?")
        else:
            n = disebut

    base = dict(Tanggal=d.isoformat(), Kategori=kategori, Keterangan=ket, **{"Sumber Tanggal": sumber})
    if problem:
        status, question = problem
        row = _row(ctx, 0, Anggota=payer.nama, Nominal="", **{"Total Transaksi": total or ""},
                   Dibagi=item.get("jumlah_orang") or "", Status=status, Alasan=question, **base)
        return {"rows": [row], "lines": [f"❓ {question}"], "status": status}

    share = int(round(total / n))
    rows = []
    for m in shares:
        nominal = total - share * (n - 1) if m is payer else share
        rows.append(_row(ctx, 0, Anggota=m.nama, Nominal=nominal, **{"Total Transaksi": total},
                         Dibagi=n, Status="tercatat", **base))
    line = f"✅ Tercatat: {payer.nama} · {kategori} · {rupiah(total)} · {tgl_pendek(d)}"
    if n > 1:
        line += f" · dibagi {n}"
        line += f"\n   ↳ {rupiah(share)}/orang: " + ", ".join(m.nama for m in shares)
        if outsiders:
            line += f" (bagian {', '.join(outsiders)} tidak dicatat, bukan anggota)"
    return {"rows": rows, "lines": [line], "status": "tercatat"}


def summarize_rows(rows: list[dict]) -> str:
    """Ringkasan catatan lama untuk konteks koreksi ke AI."""
    if not rows:
        return ""
    out = []
    for r in rows:
        out.append(
            f"- {r.get('Anggota')} | {r.get('Kategori')} | {r.get('Keterangan')} | total {r.get('Total Transaksi')}"
            f" | bagian {r.get('Nominal')} | dibagi {r.get('Dibagi') or 1} | tanggal {r.get('Tanggal')}"
            f" | status {r.get('Status')}" + (f" ({r.get('Alasan')})" if r.get("Alasan") else "")
        )
    return "\n".join(out)
