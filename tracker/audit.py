"""Audit data oleh admin: ekspor (dienkripsi di workflow) dan terapkan perbaikan.

Log GitHub Actions repo ini publik, jadi modul ini TIDAK PERNAH mencetak isi catatan,
hanya jumlah dan ID. Isi data hanya keluar lewat file yang dienkripsi dengan AUDIT_KEY.
"""
from __future__ import annotations

import json
from pathlib import Path

from .sheets import COLS_CATATAN, TAB_CATATAN
from .util import now_wib

FLAGGED = ("perlu dicek", "belum lengkap")


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


def ekspor(store, dc, channel_id: str, out_dir: str, log=print):
    out = Path(out_dir)
    (out / "img").mkdir(parents=True, exist_ok=True)
    store.load()
    data = {
        "diekspor": now_wib().isoformat(),
        "catatan": [{**_clean(c), "_row": c.get("_row")} for c in store.catatan],
        "pesan": [_clean(p) for p in store.pesan.values()],
        "anggota": [m.__dict__ for m in store.members],
        "pengaturan": store.settings,
    }
    # Pesan yang perlu dilihat langsung: catatan bermasalah atau berkategori Lainnya
    want = {str(c.get("Message ID")) for c in store.catatan
            if str(c.get("Status", "")).strip().lower() in FLAGGED or c.get("Kategori") == "Lainnya"}
    discord = {}
    n_img = 0
    for mid in sorted(want):
        p = store.pesan.get(mid, {})
        ch = p.get("Channel") or channel_id
        try:
            msg = dc.message(ch, mid)
        except Exception as e:  # noqa: BLE001
            log(f"  ! pesan {mid}: {e.__class__.__name__}")
            continue
        if not msg:
            discord[mid] = None
            continue
        files = []
        for i, a in enumerate(msg.get("attachments", [])):
            ct = (a.get("content_type") or "").split(";")[0]
            if not ct.startswith("image/") or (a.get("size") or 0) > 15_000_000:
                continue
            ext = ct.split("/")[1].replace("jpeg", "jpg")
            name = f"{mid}_{i}.{ext}"
            (out / "img" / name).write_bytes(dc.download(a["url"]))
            files.append(name)
            n_img += 1
        discord[mid] = {"content": msg.get("content"), "author": (msg.get("author") or {}).get("username"),
                        "timestamp": msg.get("timestamp"), "files": files}
    data["discord"] = discord
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str))
    log(f"Ekspor: {len(data['catatan'])} catatan, {len(data['pesan'])} pesan, {len(want)} pesan dilihat, "
        f"{n_img} gambar.")


def _same(a, b) -> bool:
    return str(a if a is not None else "").strip() == str(b if b is not None else "").strip()


def terapkan(store, edits: list[dict], log=print) -> dict:
    """edits:
      {"op": "set", "id": "<ID catatan>", "expect": {kolom: nilai_lama}, "set": {kolom: nilai_baru}}
      {"op": "replace", "message_id": "...", "expect_ids": ["..."], "rows": [baris lengkap], "pesan_status": "selesai"}
    Baris yang isinya sudah berbeda dari `expect` (mis. diedit manual sesudah ekspor) dilewati.
    """
    store.load()
    ws = store.ws(TAB_CATATAN)
    stamp = now_wib().strftime("%Y-%m-%d %H.%M")
    backup = f"Cadangan Catatan {stamp}"
    store.sh.duplicate_sheet(ws.id, insert_sheet_index=len(store.sh.worksheets()), new_sheet_name=backup)
    log(f"Cadangan dibuat: tab '{backup}'")

    by_id = {str(c.get("ID")): c for c in store.catatan}
    stats = {"diubah": 0, "diganti": 0, "dilewati": 0}
    cells = []
    for e in edits:
        if e.get("op") == "set":
            row = by_id.get(str(e["id"]))
            if row is None or not all(_same(row.get(k), v) for k, v in e.get("expect", {}).items()):
                log(f"  lewati {e['id']}: baris tidak ditemukan / sudah berubah")
                stats["dilewati"] += 1
                continue
            for col, val in e["set"].items():
                cells.append({"range": f"{_col(col)}{row['_row']}", "values": [[val]]})
            stats["diubah"] += 1
    if cells:
        ws.batch_update(cells, value_input_option="RAW")

    for e in edits:
        if e.get("op") != "replace":
            continue
        mid = str(e["message_id"])
        cur = sorted(str(c.get("ID")) for c in store.catatan if str(c.get("Message ID")) == mid)
        if cur != sorted(e.get("expect_ids", [])):
            log(f"  lewati pesan {mid}: catatannya sudah berubah")
            stats["dilewati"] += 1
            continue
        store.replace_catatan(mid, e["rows"])
        if e.get("pesan_status") and mid in store.pesan:
            store.update_pesan(mid, Status=e["pesan_status"], Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
        stats["diganti"] += 1
    log(f"Selesai: {stats}")
    return stats


def _col(name: str) -> str:
    i = COLS_CATATAN.index(name) + 1
    s = ""
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s
