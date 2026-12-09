"""Google Sheets = database. Tab: Catatan, Anggota, Pesan, Pengaturan."""
from __future__ import annotations

from dataclasses import dataclass

import gspread

from .util import KATEGORI, norm, parse_int, truthy

TAB_CATATAN = "Catatan"
TAB_ANGGOTA = "Anggota"
TAB_PESAN = "Pesan"
TAB_PENGATURAN = "Pengaturan"

COLS_CATATAN = [
    "ID", "Message ID", "Tanggal", "Anggota", "Kategori", "Nominal", "Total Transaksi", "Dibagi",
    "Keterangan", "Status", "Alasan", "Pengirim", "Sumber Tanggal", "Link Pesan", "Dicatat Pada",
]
COLS_PESAN = [
    "Message ID", "Waktu Kirim", "Pengirim", "Pengirim ID", "Isi", "Lampiran", "Balas Ke", "Target",
    "Status", "Percobaan", "Error Terakhir", "Balasan Bot ID", "Diperbarui", "Channel",
]
COLS_ANGGOTA = ["Nama", "Discord Username", "Discord User ID", "Admin"]
COLS_PENGATURAN = ["Kunci", "Nilai", "Keterangan"]

TABS = [
    (TAB_CATATAN, COLS_CATATAN),
    (TAB_ANGGOTA, COLS_ANGGOTA),
    (TAB_PESAN, COLS_PESAN),
    (TAB_PENGATURAN, COLS_PENGATURAN),
]

STATUS_CATATAN = ["tercatat", "perlu dicek", "belum lengkap", "dihapus"]

DEFAULT_ANGGOTA = ["Peter", "Brigitte", "Rafiq", "Cheri", "Fadhil", "Jofan", "Ervina", "Grace"]
ADMIN_DEFAULT = "Peter"


def default_pengaturan(today_iso: str) -> list[list[str]]:
    return [
        ["model_gemini", "gemini-3.5-flash, gemini-3.5-flash-lite, gemini-3.1-flash-lite, gemini-flash-lite-latest",
         "Urutan model Gemini, pisahkan dengan koma. Kalau model pertama kuotanya habis/error, dipakai berikutnya."],
        ["jeda_detik", "7", "Jeda antar permintaan ke Gemini (detik) supaya tidak lewat batas per menit."],
        ["maks_pesan_per_jalan", "40", "Maksimal pesan yang dibaca AI per putaran (sisanya putaran berikutnya)."],
        ["maks_percobaan", "12", "Setelah sekian kali gagal dibaca AI, pesan ditandai 'perlu dicek'."],
        ["batas_nominal_wajar", "1500000", "Nominal di atas ini ditanyakan dulu ke pengirim sebelum dicatat."],
        ["tanggal_mulai_kkn", "", "Format YYYY-MM-DD. Kosong = pakai tanggal catatan pertama."],
        ["tanggal_selesai_kkn", "2026-12-22", "Format YYYY-MM-DD."],
        ["mulai_baca_tanggal", today_iso,
         "Pesan Discord sebelum tanggal ini diabaikan (hanya dipakai saat tab Pesan masih kosong)."],
        ["link_dashboard", "https://peterikkkkk.github.io/kkn-tracker/", "Ditampilkan di rekap harian."],
    ]


@dataclass
class Member:
    nama: str
    username: str
    user_id: str
    admin: bool
    row: int


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


class Store:
    def __init__(self, sa_info: dict, sheet_id: str, log=print):
        gc = gspread.service_account_from_dict(sa_info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.sh = gc.open_by_key(sheet_id)
        self.log = log
        self._ws: dict[str, gspread.Worksheet] = {}
        self.settings: dict[str, str] = {}
        self.members: list[Member] = []
        self.pesan: dict[str, dict] = {}
        self.catatan: list[dict] = []

    def ws(self, name: str) -> gspread.Worksheet:
        if name not in self._ws:
            self._ws[name] = self.sh.worksheet(name)
        return self._ws[name]

    # ------------------------------------------------------------------ setup
    def setup(self, today_iso: str) -> list[str]:
        """Membuat tab & judul kolom yang belum ada. Aman dijalankan berkali-kali."""
        done = []
        existing = {w.title: w for w in self.sh.worksheets()}
        for locale in ("id_ID", "in_ID", None):
            props = {"timeZone": "Asia/Jakarta"}
            if locale:
                props["locale"] = locale
            try:
                self.sh.batch_update({"requests": [{"updateSpreadsheetProperties": {
                    "properties": props, "fields": ",".join(props)}}]})
                break
            except gspread.exceptions.APIError:
                continue
        reqs = []
        for name, cols in TABS:
            ws = existing.get(name)
            if ws is None:
                ws = self.sh.add_worksheet(name, rows=1000, cols=len(cols))
                done.append(f"tab {name} dibuat")
            self._ws[name] = ws
            if ws.col_count < len(cols):
                ws.add_cols(len(cols) - ws.col_count)
            header = ws.row_values(1)
            if not header:
                ws.update(range_name="A1", values=[cols], value_input_option="RAW")
                done.append(f"judul kolom {name} diisi")
            elif header == cols[: len(header)] and len(header) < len(cols):
                ws.update(range_name="A1", values=[cols], value_input_option="RAW")
                done.append(f"kolom baru di {name}: {', '.join(cols[len(header):])}")
            elif header[: len(cols)] != cols:
                self.log(f"  ! Judul kolom tab {name} berbeda dari yang diharapkan, tidak diubah.")
            reqs.append({"updateSheetProperties": {
                "properties": {"sheetId": ws.id, "gridProperties": {"frozenRowCount": 1}},
                "fields": "gridProperties.frozenRowCount"}})
            reqs.append({"repeatCell": {
                "range": {"sheetId": ws.id, "startRowIndex": 0, "endRowIndex": 1},
                "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
                "fields": "userEnteredFormat.textFormat.bold"}})

        def col_range(tab, col_name, cols):
            i = cols.index(col_name)
            return {"sheetId": self._ws[tab].id, "startRowIndex": 1,
                    "startColumnIndex": i, "endColumnIndex": i + 1}

        text_cols = [(TAB_CATATAN, "Message ID", COLS_CATATAN), (TAB_ANGGOTA, "Discord User ID", COLS_ANGGOTA)]
        text_cols += [(TAB_PESAN, c, COLS_PESAN) for c in ("Message ID", "Pengirim ID", "Balas Ke", "Target",
                                                          "Balasan Bot ID", "Channel")]
        for tab, col, cols in text_cols:
            reqs.append({"repeatCell": {"range": col_range(tab, col, cols),
                                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "TEXT"}}},
                                        "fields": "userEnteredFormat.numberFormat"}})
        for col in ("Nominal", "Total Transaksi"):
            reqs.append({"repeatCell": {"range": col_range(TAB_CATATAN, col, COLS_CATATAN),
                                        "cell": {"userEnteredFormat": {"numberFormat": {
                                            "type": "CURRENCY", "pattern": "\"Rp\" #,##0"}}},
                                        "fields": "userEnteredFormat.numberFormat"}})
        for col, values in (("Kategori", KATEGORI), ("Status", STATUS_CATATAN)):
            reqs.append({"setDataValidation": {
                "range": col_range(TAB_CATATAN, col, COLS_CATATAN),
                "rule": {"condition": {"type": "ONE_OF_LIST",
                                       "values": [{"userEnteredValue": v} for v in values]},
                         "strict": True, "showCustomUi": True}}})
        for i, (name, _) in enumerate(TABS):
            reqs.append({"updateSheetProperties": {"properties": {"sheetId": self._ws[name].id, "index": i},
                                                   "fields": "index"}})
        self.sh.batch_update({"requests": reqs})

        # Hapus tab bawaan yang kosong ("Sheet1"/"Lembar1")
        for title, ws in existing.items():
            if title not in dict(TABS) and not any(ws.get_all_values()):
                self.sh.del_worksheet(ws)
                done.append(f"tab kosong '{title}' dihapus")

        anggota = self.ws(TAB_ANGGOTA)
        if len(anggota.get_all_values()) <= 1:
            rows = [[n, "", "", "TRUE" if n == ADMIN_DEFAULT else "FALSE"] for n in DEFAULT_ANGGOTA]
            anggota.update(range_name="A2", values=rows, value_input_option="USER_ENTERED")
            done.append("8 anggota diisi")

        peng = self.ws(TAB_PENGATURAN)
        have = {r[0] for r in peng.get_all_values()[1:] if r}
        missing = [r for r in default_pengaturan(today_iso) if r[0] not in have]
        if missing:
            peng.append_rows(missing, value_input_option="RAW", table_range="A1")
            done.append(f"{len(missing)} pengaturan ditambahkan")
        return done

    # ------------------------------------------------------------------ load
    def load(self):
        rows = self.ws(TAB_PENGATURAN).get_all_values()
        self.settings = {r[0].strip(): (r[1].strip() if len(r) > 1 else "") for r in rows[1:] if r and r[0].strip()}

        self.members = []
        for i, r in enumerate(self.ws(TAB_ANGGOTA).get_all_values()[1:], start=2):
            r = r + [""] * (4 - len(r))
            if r[0].strip():
                self.members.append(Member(r[0].strip(), r[1].strip().lstrip("@"), r[2].strip(), truthy(r[3]), i))

        self.pesan = {}
        for i, r in enumerate(self.ws(TAB_PESAN).get_all_values()[1:], start=2):
            if r and r[0].strip():
                d = dict(zip(COLS_PESAN, r + [""] * (len(COLS_PESAN) - len(r))))
                d["_row"] = i
                self.pesan[d["Message ID"]] = d
        self.catatan = self.read_catatan()

    def read_catatan(self) -> list[dict]:
        rows = self.ws(TAB_CATATAN).get_all_values(value_render_option="UNFORMATTED_VALUE")
        out = []
        for i, r in enumerate(rows[1:], start=2):
            if not any(str(c).strip() for c in r):
                continue
            d = dict(zip(COLS_CATATAN, list(r) + [""] * (len(COLS_CATATAN) - len(r))))
            d["Message ID"] = str(d["Message ID"])
            d["_row"] = i
            out.append(d)
        return out

    def setting(self, key: str, default: str = "") -> str:
        v = self.settings.get(key, "")
        return v if v != "" else default

    def set_setting(self, key: str, value: str, keterangan: str = "") -> str:
        """Tulis satu pengaturan di tab Pengaturan (buat baris baru kalau belum ada). Mengembalikan nilai lama."""
        ws = self.ws(TAB_PENGATURAN)
        rows = ws.get_all_values()
        self.settings[key] = value
        for i, r in enumerate(rows, start=1):
            if r and r[0].strip() == key:
                ws.update(range_name=f"B{i}", values=[[value]], value_input_option="RAW")
                return r[1] if len(r) > 1 else ""
        ws.append_rows([[key, value, keterangan]], value_input_option="RAW", table_range="A1")
        return ""

    def setting_int(self, key: str, default: int) -> int:
        v = parse_int(self.settings.get(key))
        return v if v is not None else default

    # ------------------------------------------------------------------ anggota
    def set_member_id(self, member: Member, user_id: str):
        self.ws(TAB_ANGGOTA).update(range_name=f"C{member.row}", values=[[str(user_id)]], value_input_option="RAW")
        member.user_id = str(user_id)

    # ------------------------------------------------------------------ pesan
    def add_pesan(self, rows: list[dict]):
        if not rows:
            return
        values = [[r.get(c, "") for c in COLS_PESAN] for r in rows]
        resp = self.ws(TAB_PESAN).append_rows(values, value_input_option="RAW", table_range="A1")
        start = None
        try:
            rng = resp["updates"]["updatedRange"].split("!")[1].split(":")[0]
            start = int("".join(ch for ch in rng if ch.isdigit()))
        except (KeyError, IndexError, ValueError, TypeError):
            pass
        for i, r in enumerate(rows):
            d = {c: r.get(c, "") for c in COLS_PESAN}
            d["_row"] = (start + i) if start else None
            self.pesan[str(r["Message ID"])] = d
        if start is None:  # jaga-jaga: baca ulang nomor baris
            for i, row in enumerate(self.ws(TAB_PESAN).col_values(1)[1:], start=2):
                if row in self.pesan:
                    self.pesan[row]["_row"] = i

    def update_pesan(self, msg_id: str, **fields):
        d = self.pesan[str(msg_id)]
        for k, v in fields.items():
            key = k.replace("_", " ")
            if key not in COLS_PESAN:
                raise KeyError(key)
            d[key] = v
        row = d["_row"]
        last = _col_letter(len(COLS_PESAN))
        self.ws(TAB_PESAN).update(range_name=f"A{row}:{last}{row}",
                                  values=[[d.get(c, "") for c in COLS_PESAN]], value_input_option="RAW")

    # ------------------------------------------------------------------ catatan
    def replace_catatan(self, msg_id: str, rows: list[dict]):
        """Hapus semua baris Catatan milik pesan ini, lalu tulis yang baru (koreksi = menggantikan, tidak dobel)."""
        ws = self.ws(TAB_CATATAN)
        col = ws.col_values(COLS_CATATAN.index("Message ID") + 1)
        idx = [i for i, v in enumerate(col, start=1) if i > 1 and str(v).strip() == str(msg_id)]
        reqs = [{"deleteDimension": {"range": {"sheetId": ws.id, "dimension": "ROWS",
                                               "startIndex": r - 1, "endIndex": r}}}
                for r in sorted(idx, reverse=True)]
        if reqs:
            self.sh.batch_update({"requests": reqs})
        if rows:
            ws.append_rows([[r.get(c, "") for c in COLS_CATATAN] for r in rows],
                           value_input_option="RAW", table_range="A1")
        self.catatan = [c for c in self.catatan if c["Message ID"] != str(msg_id)] + [dict(r) for r in rows]

    def delete_channel_rows(self, channel_id: str) -> tuple[int, int]:
        """Hapus data uji: baris Pesan dari channel ini + baris Catatan yang link-nya ke channel ini."""
        channel_id = str(channel_id).strip()
        counts = []
        for tab, cols, test in (
            (TAB_PESAN, COLS_PESAN, lambda d: d.get("Channel", "").strip() == channel_id),
            (TAB_CATATAN, COLS_CATATAN, lambda d: f"/{channel_id}/" in str(d.get("Link Pesan", ""))),
        ):
            ws = self.ws(tab)
            rows = ws.get_all_values()
            idx = [i for i, r in enumerate(rows[1:], start=2) if test(dict(zip(cols, r)))]
            reqs = [{"deleteDimension": {"range": {"sheetId": ws.id, "dimension": "ROWS",
                                                   "startIndex": r - 1, "endIndex": r}}}
                    for r in sorted(idx, reverse=True)]
            if reqs:
                self.sh.batch_update({"requests": reqs})
            counts.append(len(idx))
        return counts[0], counts[1]

    def catatan_for(self, msg_id: str) -> list[dict]:
        return [c for c in self.catatan if c["Message ID"] == str(msg_id)]


def match_member(members: list[Member], name: str) -> Member | None:
    import difflib

    n = norm(name)
    if not n:
        return None
    for m in members:
        if n in (norm(m.nama), norm(m.username)):
            return m
    if len(n) >= 3:
        cands = [m for m in members if norm(m.nama).startswith(n) or n.startswith(norm(m.nama))]
        if len(cands) == 1:
            return cands[0]
    by_norm = {norm(m.nama): m for m in members}
    close = difflib.get_close_matches(n, list(by_norm), n=2, cutoff=0.8)
    if len(close) == 1:
        return by_norm[close[0]]
    return None
