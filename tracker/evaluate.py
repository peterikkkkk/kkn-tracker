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
        res = _patungan_heads(item, payer, ctx.members)
        if isinstance(res, str):
            problem = ("belum lengkap", f"Patungan {rupiah(total)} ({ket}). {res}")
        elif not res[0]:
            problem = ("belum lengkap", f"Patungan {rupiah(total)} ({ket}). Anggota siapa saja yang ikut?")
        else:
            shares, outsiders = res
            n = len(shares) + len(outsiders)

    base = dict(Tanggal=d.isoformat(), Kategori=kategori, Keterangan=ket, **{"Sumber Tanggal": sumber})
    if problem:
        status, question = problem
        row = _row(ctx, 0, Anggota=payer.nama, Nominal="", **{"Total Transaksi": total or ""},
                   Dibagi=item.get("jumlah_orang") or "", Status=status, Alasan=question, **base)
        return {"rows": [row], "lines": [f"❓ {question}"], "status": status}

    share = int(round(total / n))
    anchor = payer if payer in shares else shares[0]  # sisa pembulatan masuk ke satu orang saja
    rows = []
    for m in shares:
        nominal = total - share * (n - 1) if (m is anchor and not outsiders) else share
        rows.append(_row(ctx, 0, Anggota=m.nama, Nominal=nominal, **{"Total Transaksi": total},
                         Dibagi=n, Status="tercatat", **base))
    line = f"✅ Tercatat: {payer.nama} · {kategori} · {rupiah(total)} · {tgl_pendek(d)}"
    if n > 1 or payer not in shares:
        line += f" · dibagi {n}"
        line += f"\n   ↳ {rupiah(share)}/orang: " + ", ".join(m.nama for m in shares)
        notes = []
        if payer not in shares:
            notes.append(f"{payer.nama} tidak ikut dihitung")
        if outsiders:
            notes.append(f"bagian {', '.join(outsiders)} tidak dicatat, bukan anggota")
        if notes:
            line += f" ({'; '.join(notes)})"
    return {"rows": rows, "lines": [line], "status": "tercatat"}


def _patungan_heads(item: dict, payer: Member, members: list[Member]):
    """Tentukan siapa saja yang ikut patungan.

    Aturan (dari Peter):
    - "semua" / "bagi 8" tanpa nama (8 = jumlah anggota) → semua anggota.
    - "ber 7 kecuali brigitte" → semua anggota kecuali yang disebut.
    - Nama disebut dan jumlahnya = angka pembagi ("bertiga jofan, rafiq, fadhil") → pengirim TIDAK ikut.
    - Nama disebut dan angka pembagi = nama + 1, atau tanpa angka → pengirim ikut dihitung.
    Mengembalikan (anggota_yang_dicatat, orang_luar) atau string pertanyaan kalau belum jelas.
    """
    names = [p.strip() for p in (item.get("peserta") or []) if p and p.strip()]
    jumlah = int(item.get("jumlah_orang") or 0) or None

    named: list[Member] = []
    outsiders: list[str] = []
    for p in names:
        m = match_member(members, p)
        if m and m not in named:
            named.append(m)
        elif not m and p.lower() not in [o.lower() for o in outsiders]:
            outsiders.append(p)

    excl: list[Member] = []
    for k in item.get("kecuali") or []:
        m = match_member(members, k)
        if m is None:
            return f"\"{k}\" tidak ada di daftar anggota. Siapa saja yang ikut?"
        if m not in excl:
            excl.append(m)

    if item.get("semua_anggota") or excl or (jumlah == len(members) and not names):
        group = [m for m in members if m not in excl]
        group += [m for m in named if m not in group]
        heads = len(group) + len(outsiders)
        if jumlah and jumlah != heads:
            kecuali = f" kecuali {', '.join(m.nama for m in excl)}" if excl else ""
            return (f"Katanya dibagi {jumlah}, tapi semua anggota{kecuali} = {heads} orang. "
                    "Siapa saja tepatnya?")
        return group, outsiders

    if not names:
        return "Bagi ke siapa saja?"
    k = len(named) + len(outsiders)
    if payer in named or jumlah == k:
        return named, outsiders                       # pengirim tidak ikut (atau sudah disebut sendiri)
    if jumlah is None or jumlah == k + 1:
        return [payer] + named, outsiders             # pengirim ikut dihitung
    return (f"Katanya dibagi {jumlah}, tapi yang disebut {k} orang "
            f"(atau {k + 1} kalau {payer.nama} ikut). Siapa saja tepatnya?")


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
