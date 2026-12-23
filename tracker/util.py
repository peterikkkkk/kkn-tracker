"""Fungsi kecil yang dipakai di mana-mana: tanggal WIB, format rupiah, pencocokan nama."""
from __future__ import annotations

import datetime as dt
import re
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")

KATEGORI = [
    "Makan & Minum",
    "Jajan & Kopi",
    "Belanja Kebutuhan",
    "Transportasi",
    "Laundry",
    "Kesehatan",
    "Pulsa & Internet",
    "Oleh-oleh",
    "Hiburan",
    "Perawatan Diri",
    "Nikotin",
    "Lainnya",
]

BULAN = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
BULAN_PANJANG = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
]
HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]

DISCORD_EPOCH_MS = 1420070400000


def now_wib() -> dt.datetime:
    return dt.datetime.now(WIB)


def today_wib() -> dt.date:
    return now_wib().date()


def rupiah(n) -> str:
    return "Rp " + f"{int(round(n)):,}".replace(",", ".")


def tgl_pendek(d: dt.date) -> str:
    return f"{d.day} {BULAN[d.month - 1]}"


def tgl_panjang(d: dt.date) -> str:
    return f"{HARI[d.weekday()]}, {d.day} {BULAN_PANJANG[d.month - 1]} {d.year}"


def snowflake_time(snowflake) -> dt.datetime:
    ms = (int(snowflake) >> 22) + DISCORD_EPOCH_MS
    return dt.datetime.fromtimestamp(ms / 1000, tz=WIB)


def snowflake_from_date(d: dt.date) -> int:
    start = dt.datetime(d.year, d.month, d.day, tzinfo=WIB)
    ms = int(start.timestamp() * 1000)
    return max(0, (ms - DISCORD_EPOCH_MS) << 22)


def parse_date(value) -> dt.date | None:
    """Terima tanggal dari Sheets/AI: '2026-12-06', '06/12/2026', serial number Sheets, dll."""
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)):
        # Serial number Google Sheets (hari sejak 30 Des 1899)
        if 20000 < value < 80000:
            return dt.date(1899, 12, 30) + dt.timedelta(days=int(value))
        return None
    s = str(value).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})", s)
        if not m:
            return None
        d, mo, y = map(int, m.groups())  # format Indonesia: hari/bulan/tahun
        if y < 100:
            y += 2000
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def parse_int(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(round(value))
    digits = re.sub(r"[^\d-]", "", str(value).split(",")[0])
    try:
        return int(digits) if digits not in ("", "-") else None
    except ValueError:
        return None


def norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def truthy(value) -> bool:
    return str(value).strip().lower() in ("true", "ya", "yes", "1", "y", "admin", "benar")
