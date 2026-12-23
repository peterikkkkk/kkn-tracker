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
    from .rekap import build_rekap, split_message, tanggal_rekap
    from .util import now_wib

    store = open_store()
    store.load()
    terakhir = parse_date(store.setting("rekap_terakhir"))
    if args.tanggal:
        day = parse_date(args.tanggal)
        if day is None:
            print(f"❌ Tanggal tidak dikenali: {args.tanggal!r} (pakai YYYY-MM-DD)")
            sys.exit(2)
        days = [day]
        if not args.lihat and not args.paksa and terakhir and day <= terakhir:
            print(f"Rekap {day} sudah pernah dikirim (rekap_terakhir = {terakhir}). Tidak dikirim lagi; "
                  "pakai --paksa untuk mengirim ulang.")
            return
    else:
        days = tanggal_rekap(now_wib(), terakhir, parse_date(store.setting("tanggal_mulai_kkn")),
                             parse_date(store.setting("tanggal_selesai_kkn")))
        if not days:
            print(f"Tidak ada rekap yang perlu dikirim (rekap_terakhir = {terakhir}).")
            return
    antre = sum(1 for p in store.pesan.values() if p.get("Status") == "antre")
    dc = None if args.lihat else Discord(config.get("DISCORD_BOT_TOKEN"))
    for day in days:
        text = build_rekap(store.catatan, [m.nama for m in store.members], day, antre,
                           store.setting("link_dashboard"))
        if args.lihat:
            print(text + "\n")
            continue
        for chunk in split_message(text):
            dc.send(config.get("CHANNEL_ID"), chunk)
        if not args.uji and (terakhir is None or day > terakhir):
            store.set_setting("rekap_terakhir", day.isoformat(), "Tanggal rekap harian terakhir yang terkirim (otomatis)")
            terakhir = day
        print("Rekap terkirim:\n" + text + "\n")


def cmd_atur(args):
    store = open_store()
    store.load()
    lama = store.set_setting(args.kunci, args.nilai)
    print(f"Pengaturan {args.kunci} = {args.nilai!r} (sebelumnya {lama!r})")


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


def cmd_ekspor(args):
    from .audit import ekspor
    from .discord_api import Discord

    ekspor(open_store(), Discord(config.get("DISCORD_BOT_TOKEN")), config.get("CHANNEL_ID"), args.out)


def cmd_terapkan(args):
    import json

    from .audit import terapkan

    terapkan(open_store(), json.loads(open(args.file, encoding="utf-8").read()))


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
    r.add_argument("--paksa", action="store_true", help="kirim walaupun tanggal itu sudah pernah direkap")
    r.add_argument("--uji", action="store_true", help="kirim ke channel uji tanpa menandai rekap_terakhir")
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
    e = sub.add_parser("ekspor", help="(admin) ekspor data untuk audit; dienkripsi oleh workflow")
    e.add_argument("--out", default="audit-out")
    e.set_defaults(fn=cmd_ekspor)
    t = sub.add_parser("terapkan", help="(admin) terapkan file perbaikan JSON (membuat tab cadangan dulu)")
    t.add_argument("file")
    t.set_defaults(fn=cmd_terapkan)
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
