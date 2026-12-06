"""Perintah:

  python -m tracker setup          Siapkan tab & kolom di Google Sheets (aman diulang)
  python -m tracker cek            Cek koneksi Discord, Sheets, Gemini
  python -m tracker proses         Satu putaran: baca pesan baru, catat, balas
  python -m tracker rekap          Kirim rekap harian ke Discord  (--lihat = hanya tampilkan)
  python -m tracker uji FOLDER     Uji baca struk/chat dengan Gemini tanpa menyentuh Discord/Sheets
  python -m tracker simpan-kunci   (Mac) simpan API key ke Keychain lewat jendela isian
"""
from __future__ import annotations

import argparse
import sys

from . import config
from .util import parse_date, today_wib


def make_gemini(store):
    from .gemini import Gemini
    from .sheets import default_pengaturan

    default = dict((r[0], r[1]) for r in default_pengaturan(""))["model_gemini"]
    models = [m.strip() for m in store.setting("model_gemini", default).split(",")]
    # Model bawaan selalu ikut jadi cadangan terakhir (kalau model di Sheets sudah tidak tersedia)
    models += [m.strip() for m in default.split(",") if m.strip() not in models]
    return Gemini(config.get("GEMINI_API_KEY"), models, float(store.setting_int("jeda_detik", 7)))


def open_store():
    from .sheets import Store

    return Store(config.service_account_info(), config.get("SHEET_ID"))


def cmd_setup(_):
    store = open_store()
    done = store.setup(today_wib().isoformat())
    print("Setup selesai: " + (", ".join(done) if done else "semua sudah siap, tidak ada yang diubah."))


def cmd_cek(_):
    from .discord_api import Discord

    ok = True
    try:
        store = open_store()
        store.load()
        print(f"✅ Google Sheets: '{store.sh.title}' ({len(store.members)} anggota, {len(store.catatan)} catatan)")
        for c in store.catatan[-10:]:
            print(f"   catatan: Tanggal={c.get('Tanggal')!r} -> {parse_date(c.get('Tanggal'))} · "
                  f"Status={c.get('Status')!r} · Nominal={c.get('Nominal')!r}")
    except Exception as e:  # noqa: BLE001
        ok = False
        store = None
        print(f"❌ Google Sheets: {e.__class__.__name__}: {e}")
    try:
        dc = Discord(config.get("DISCORD_BOT_TOKEN"))
        ch = dc.channel(config.get("CHANNEL_ID"))
        print(f"✅ Discord: channel #{ch.get('name')}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"❌ Discord: {e.__class__.__name__}: {e}")
    try:
        g = make_gemini(store) if store else None
        if g is not None:
            print(f"✅ Gemini: model yang dipakai: {', '.join(g.models) or '(tidak ada!)'}")
            ok = ok and bool(g.models)
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"❌ Gemini: {e.__class__.__name__}: {e}")
    sys.exit(0 if ok else 1)


def cmd_proses(_):
    from .discord_api import Discord
    from .processor import Processor

    store = open_store()
    from .sheets import COLS_PESAN

    titles = {w.title for w in store.sh.worksheets()}
    if not {"Catatan", "Anggota", "Pesan", "Pengaturan"} <= titles or store.ws("Pesan").row_values(1) != COLS_PESAN:
        store.setup(today_wib().isoformat())
    store.load()
    dc = Discord(config.get("DISCORD_BOT_TOKEN"))
    Processor(store, dc, make_gemini, config.get("CHANNEL_ID")).run()


def cmd_rekap(args):
    from .discord_api import Discord
    from .rekap import build_rekap, split_message

    store = open_store()
    store.load()
    day = parse_date(args.tanggal) if args.tanggal else today_wib()
    antre = sum(1 for p in store.pesan.values() if p.get("Status") == "antre")
    text = build_rekap(store.catatan, [m.nama for m in store.members], day, antre,
                       store.setting("link_dashboard"))
    if args.lihat:
        print(text)
        return
    dc = Discord(config.get("DISCORD_BOT_TOKEN"))
    for chunk in split_message(text):
        dc.send(config.get("CHANNEL_ID"), chunk)
    print("Rekap terkirim:\n" + text)


def cmd_atur(args):
    from .sheets import TAB_PENGATURAN

    store = open_store()
    ws = store.ws(TAB_PENGATURAN)
    rows = ws.get_all_values()
    for i, r in enumerate(rows, start=1):
        if r and r[0].strip() == args.kunci:
            ws.update(range_name=f"B{i}", values=[[args.nilai]], value_input_option="RAW")
            print(f"Pengaturan {args.kunci} = {args.nilai!r} (sebelumnya {r[1] if len(r) > 1 else ''!r})")
            return
    ws.append_rows([[args.kunci, args.nilai, ""]], value_input_option="RAW", table_range="A1")
    print(f"Pengaturan baru {args.kunci} = {args.nilai!r}")


def cmd_dashboard(args):
    from .dashboard import build_data, write_data

    store = open_store()
    store.load()
    antre = sum(1 for p in store.pesan.values() if p.get("Status") == "antre")
    data = build_data(store.catatan, [m.nama for m in store.members], store.settings, antre)
    path = write_data(data, args.out)
    print(f"Data dashboard ditulis ke {path}: total {data['total']}, {data['jumlah_catatan']} catatan, "
          f"{data['hari_berjalan']} hari.")


def cmd_hapus_uji(args):
    store = open_store()
    n_pesan, n_catatan = store.delete_channel_rows(args.channel)
    print(f"Data uji channel {args.channel} dihapus: {n_pesan} baris Pesan, {n_catatan} baris Catatan.")


def cmd_uji(args):
    from .uji import run_uji

    run_uji(args.folder)


def cmd_simpan_kunci(args):
    from .uji import simpan_kunci

    simpan_kunci(args.nama)


def main(argv=None):
    p = argparse.ArgumentParser(prog="tracker", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("setup").set_defaults(fn=cmd_setup)
    sub.add_parser("cek").set_defaults(fn=cmd_cek)
    sub.add_parser("proses").set_defaults(fn=cmd_proses)
    r = sub.add_parser("rekap")
    r.add_argument("--tanggal", help="YYYY-MM-DD (default: hari ini WIB)")
    r.add_argument("--lihat", action="store_true", help="hanya tampilkan, jangan kirim")
    r.set_defaults(fn=cmd_rekap)
    a = sub.add_parser("atur")
    a.add_argument("kunci")
    a.add_argument("nilai")
    a.set_defaults(fn=cmd_atur)
    db = sub.add_parser("dashboard")
    db.add_argument("--out", default="site/data.json")
    db.set_defaults(fn=cmd_dashboard)
    h = sub.add_parser("hapus-uji")
    h.add_argument("channel")
    h.set_defaults(fn=cmd_hapus_uji)
    u = sub.add_parser("uji")
    u.add_argument("folder")
    u.set_defaults(fn=cmd_uji)
    k = sub.add_parser("simpan-kunci")
    k.add_argument("nama", nargs="?", default="GEMINI_API_KEY")
    k.set_defaults(fn=cmd_simpan_kunci)
    args = p.parse_args(argv)
    try:
        args.fn(args)
    except config.ConfigError as e:
        print(f"❌ {e}")
        sys.exit(2)


if __name__ == "__main__":
    main()
