"""Mode uji lokal: baca contoh struk/chat dengan Gemini, tampilkan hasil + balasan bot.
Tidak menyentuh Discord maupun Google Sheets.

Isi folder uji:
  - foto/PDF struk (jpg, png, webp, pdf): masing-masing dianggap 1 pesan bergambar.
    Kalau ada file .txt dengan nama sama (mis. struk1.jpg + struk1.txt), isinya dipakai sebagai caption.
  - chat.txt (atau .txt lain tanpa pasangan gambar): tiap baris = 1 pesan chat.
"""
from __future__ import annotations

import base64
import json
import mimetypes
import subprocess
from pathlib import Path

from . import config
from .ai import SCHEMA, system_prompt, user_prompt
from .evaluate import Context, evaluate
from .gemini import Gemini, GeminiUnavailable
from .sheets import ADMIN_DEFAULT, DEFAULT_ANGGOTA, Member, default_pengaturan
from .util import now_wib

IMG_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}


def _cases(folder: Path):
    files = sorted(folder.iterdir())
    images = [f for f in files if f.suffix.lower() in IMG_EXT]
    captions = {f.stem for f in images}
    for img in images:
        cap = img.with_suffix(".txt")
        yield img.name, (cap.read_text().strip() if cap.exists() else ""), img
    for f in files:
        if f.suffix.lower() == ".txt" and f.stem not in captions:
            for line in f.read_text().splitlines():
                if line.strip() and not line.startswith("#"):
                    yield f"{f.name}: {line.strip()[:40]}", line.strip(), None


def run_uji(folder: str):
    path = Path(folder).expanduser()
    if not path.is_dir():
        print(f"Folder {path} tidak ditemukan.")
        return
    models = dict((r[0], r[1]) for r in default_pengaturan(""))["model_gemini"].split(",")
    g = Gemini(config.get("GEMINI_API_KEY"), models, 7)
    print(f"Model: {', '.join(g.models)}\n")
    members = [Member(n, "", str(i), n == ADMIN_DEFAULT, i) for i, n in enumerate(DEFAULT_ANGGOTA)]
    sender = members[0]
    sent_at = now_wib()
    for label, text, img in _cases(path):
        parts = [{"text": user_prompt(sender.nama, text, 1 if img else 0)}]
        if img:
            mime = mimetypes.guess_type(img.name)[0] or "image/jpeg"
            parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(img.read_bytes()).decode()}})
        print("=" * 70)
        print(f"📄 {label}" + (f"\n   caption: {text}" if img and text else ""))
        try:
            result, model = g.generate(system_prompt([m.nama for m in members], sent_at), parts, SCHEMA)
        except GeminiUnavailable as e:
            print(f"   ❌ Gemini gagal: {e}")
            continue
        ctx = Context(msg_id="uji", sender=sender, sent_date=sent_at.date(), members=members, link="",
                      now_iso=sent_at.strftime("%Y-%m-%d %H:%M"))
        out = evaluate(result, ctx)
        print(f"   AI ({model}): {json.dumps(result, ensure_ascii=False)}")
        print(f"   Status: {out.pesan_status}  Reaction: {out.reaction or '-'}")
        print("   Balasan bot:")
        for line in (out.reply or "(tidak membalas)").splitlines():
            print(f"     {line}")
        for r in out.rows:
            print(f"   → baris: {r['Anggota']} | {r['Kategori']} | {r['Nominal']} | {r['Tanggal']} | {r['Status']}")
    print("=" * 70)


def simpan_kunci(nama: str):
    """Buka jendela isian macOS (tersembunyi), simpan ke Keychain. Kunci tidak pernah tampil di layar/chat."""
    script = (f'display dialog "Tempel {nama} di sini (tidak akan ditampilkan):" '
              'default answer "" with hidden answer buttons {"Batal", "Simpan"} default button "Simpan" '
              'with title "KKN Tracker"\ntext returned of result')
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    value = r.stdout.strip()
    if r.returncode != 0 or not value:
        print("Dibatalkan, tidak ada yang disimpan.")
        return
    subprocess.run(["security", "add-generic-password", "-U", "-s", config.KEYCHAIN_SERVICE, "-a", nama,
                    "-w", value], check=True, capture_output=True)
    print(f"✅ {nama} tersimpan di Keychain Mac (panjang {len(value)} karakter).")
