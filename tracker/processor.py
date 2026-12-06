"""Satu putaran pemrosesan (dijalankan GitHub Actions tiap jam).

1. Ambil pesan baru dari channel Discord → simpan ke tab Pesan (status 'antre') → reaction ⏳.
2. Untuk tiap pesan 'antre' (termasuk yang gagal di putaran sebelumnya): baca dengan Gemini,
   tulis ke tab Catatan, balas di Discord, ganti ⏳ jadi ✅ / ❓ / 🚫.
3. Reply ke pesan lama = koreksi/jawaban → catatan lama DIGANTI (tidak dobel).
Kalau Gemini gagal / kuota habis: pesan tetap 'antre' (percobaan +1) dan dicoba lagi nanti.
"""
from __future__ import annotations

import base64
import re

from .ai import SCHEMA, system_prompt, user_prompt
from .discord_api import Discord, DiscordError
from .evaluate import Context, Outcome, evaluate, placeholder, summarize_rows
from .gemini import Gemini, GeminiUnavailable
from .sheets import Member, Store
from .util import now_wib, parse_date, snowflake_from_date, snowflake_time

MONEY_HINT = re.compile(r"\d|ribu|rb\b|rebu|juta|jt\b|ceban|goceng|gocap|cepek|seceng|noceng|rp|bayar|beli|harga",
                        re.IGNORECASE)
IGNORE_PREFIX = ("//", "!")
FILE_TYPES = ("image/", "application/pdf")
REACTIONS = ("⏳", "✅", "❓", "🚫")
OPEN_STATUSES = ("antre",)


UNREGISTERED = "Akun Discord pengirim belum terdaftar di tab Anggota"

class Processor:
    def __init__(self, store: Store, discord: Discord, gemini_factory, channel_id: str, log=print):
        self.store = store
        self.dc = discord
        self.gemini_factory = gemini_factory
        self._gemini: Gemini | None = None
        self.channel_id = str(channel_id)
        self.log = log
        self.guild_id = None
        self.stats = {"baru": 0, "dicatat": 0, "ditanya": 0, "diabaikan": 0, "gagal": 0, "koreksi": 0}

    @property
    def gemini(self) -> Gemini:
        if self._gemini is None:
            self._gemini = self.gemini_factory(self.store)
        return self._gemini

    # ------------------------------------------------------------ helpers
    def link(self, msg_id: str) -> str:
        return f"https://discord.com/channels/{self.guild_id or '@me'}/{self.channel_id}/{msg_id}"

    def member_by_author(self, author: dict) -> Member | None:
        """Cocokkan akun Discord ke anggota. Username di tab Anggota yang menentukan:
        ID yang tersimpan hanya dipakai kalau username-nya masih cocok (atau username tidak diketahui)."""
        uid = str(author.get("id", ""))
        uname = (author.get("username") or "").lower()
        for m in self.store.members:
            if m.user_id and m.user_id == uid and (not uname or not m.username or m.username.lower() == uname):
                return m
        if not uname:
            return None
        for m in self.store.members:
            if m.username and m.username.lower() == uname:
                for other in self.store.members:  # ID lama yang salah tempel dilepas
                    if other is not m and other.user_id == uid:
                        self.store.set_member_id(other, "")
                if m.user_id != uid:
                    self.store.set_member_id(m, uid)
                    self.log(f"  Anggota {m.nama} terhubung ke akun Discord @{uname}")
                return m
        return None

    def sync_members(self):
        """Kalau admin mengganti username di tab Anggota, catatan lama ikut dibetulkan otomatis."""
        authors = {p.get("Pengirim ID") for p in self.store.pesan.values()
                   if p.get("Pengirim ID") and p.get("Channel", "") in ("", self.channel_id)}
        for uid in sorted(authors):
            try:
                user = self.dc.user(uid)
            except DiscordError as e:
                self.log(f"  ! cek akun {uid} gagal: {e}")
                continue
            if not user:
                continue
            m = self.member_by_author(user)
            for mid, p in self.store.pesan.items():
                if p.get("Pengirim ID") != uid or p.get("Channel", "") not in ("", self.channel_id):
                    continue
                if p.get("Status") in ("antre", "koreksi", "ditolak", "diabaikan", "dibatalkan"):
                    continue
                rows = self.store.catatan_for(mid)
                if not rows:
                    continue
                if m is None:
                    continue
                if any(r.get("Alasan") == UNREGISTERED for r in rows):
                    self.store.update_pesan(mid, Status="antre", Percobaan=0, Error_Terakhir="",
                                            Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
                    p["Status"] = "antre"
                    self.log(f"  Pesan {mid}: pengirim sekarang terdaftar ({m.nama}), dibaca ulang")
                    continue
                old = {r.get("Pengirim") for r in rows} - {m.nama, ""}
                if not old:
                    continue
                fixed = []
                for r in rows:
                    r = {k: v for k, v in r.items() if not k.startswith("_")}
                    if r.get("Anggota") in old:
                        r["Anggota"] = m.nama
                    r["Pengirim"] = m.nama
                    fixed.append(r)
                self.store.replace_catatan(mid, fixed)
                self.stats["dipindah"] = self.stats.get("dipindah", 0) + 1
                self.log(f"  Pesan {mid}: catatan dipindah dari {', '.join(sorted(old))} ke {m.nama}")

    def is_admin(self, user_id: str) -> bool:
        return any(m.admin and m.user_id == str(user_id) for m in self.store.members)

    def set_reaction(self, msg_id: str, emoji: str | None):
        for e in REACTIONS:
            if e != emoji:
                try:
                    self.dc.unreact(self.channel_id, msg_id, e)
                except DiscordError:
                    pass
        if emoji:
            try:
                self.dc.react(self.channel_id, msg_id, emoji)
            except DiscordError as e:
                self.log(f"  ! reaction gagal: {e}")

    def reply(self, msg_id: str, text: str | None) -> str:
        if not text:
            return ""
        try:
            return self.dc.send(self.channel_id, text, reply_to=msg_id)
        except DiscordError as e:
            self.log(f"  ! balasan gagal: {e}")
            return ""

    # ------------------------------------------------------------ langkah 1
    def fetch_new(self):
        known = [int(k) for k, p in self.store.pesan.items()
                 if k.isdigit() and p.get("Channel", "") in ("", self.channel_id)]
        if known:
            after = max(known)
        else:
            start = parse_date(self.store.setting("mulai_baca_tanggal")) or now_wib().date()
            after = snowflake_from_date(start)
        msgs = self.dc.messages_after(self.channel_id, after)
        new_rows, to_react = [], []
        for m in msgs:
            if m.get("author", {}).get("bot") or m.get("type") not in (0, 19):
                continue
            content = m.get("content") or ""
            files = [a for a in m.get("attachments", []) if (a.get("content_type") or "").startswith(FILE_TYPES)]
            ref = (m.get("message_reference") or {}).get("message_id") or ""
            is_reply_to_known = ref and (ref in self.store.pesan or self._bot_reply_owner(ref))
            status = "antre"
            if content.strip().startswith(IGNORE_PREFIX):
                status = "diabaikan"
            elif not files and not is_reply_to_known and not MONEY_HINT.search(content):
                status = "diabaikan"  # obrolan biasa ("oke", "siap") tidak perlu AI
            author = m.get("author", {})
            new_rows.append({
                "Message ID": m["id"],
                "Waktu Kirim": snowflake_time(m["id"]).strftime("%Y-%m-%d %H:%M"),
                "Pengirim": author.get("global_name") or author.get("username") or "",
                "Pengirim ID": str(author.get("id", "")),
                "Isi": content[:500],
                "Lampiran": len(files),
                "Balas Ke": ref,
                "Status": status,
                "Percobaan": 0,
                "Diperbarui": now_wib().strftime("%Y-%m-%d %H:%M"),
                "Channel": self.channel_id,
            })
            if status == "antre":
                to_react.append(m["id"])
        self.store.add_pesan(new_rows)
        for mid in to_react:
            self.set_reaction(mid, "⏳")
        self.stats["baru"] = len(to_react)
        self.log(f"Pesan baru: {len(new_rows)} (diproses AI: {len(to_react)})")

    def _bot_reply_owner(self, bot_msg_id: str) -> str | None:
        for mid, p in self.store.pesan.items():
            if bot_msg_id and p.get("Balasan Bot ID") == bot_msg_id:
                return mid
        return None

    # ------------------------------------------------------------ langkah 2
    def process_queue(self):
        queue = sorted((p for p in self.store.pesan.values()
                        if p.get("Status") in OPEN_STATUSES and p.get("Channel", "") in ("", self.channel_id)),
                       key=lambda p: int(p["Message ID"]))
        limit = self.store.setting_int("maks_pesan_per_jalan", 40)
        max_try = self.store.setting_int("maks_percobaan", 12)
        for p in queue[:limit]:
            mid = p["Message ID"]
            try:
                self.process_one(p)
            except GeminiUnavailable as e:
                tries = int(p.get("Percobaan") or 0) + 1
                self.log(f"  Pesan {mid}: AI gagal (percobaan {tries}): {e}")
                if tries >= max_try:
                    self._give_up(p, tries, str(e))
                else:
                    self.store.update_pesan(mid, Percobaan=tries, Error_Terakhir=str(e)[:300],
                                            Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
                self.stats["gagal"] += 1
                if e.quota:
                    self.log("Semua model Gemini kena kuota. Sisa antrean dicoba di putaran berikutnya.")
                    break
            except DiscordError as e:
                self.log(f"  Pesan {mid}: Discord error: {e}")
                self.store.update_pesan(mid, Error_Terakhir=str(e)[:300])
        left = sum(1 for p in self.store.pesan.values() if p.get("Status") in OPEN_STATUSES)
        self.log(f"Selesai. {self.stats} · masih antre: {left}")

    def _give_up(self, p: dict, tries: int, err: str):
        mid = p["Message ID"]
        sender = self._sender_member(p) or Member(p.get("Pengirim") or "?", "", p.get("Pengirim ID", ""), False, 0)
        ctx = self._ctx(mid, sender, False)
        row = placeholder(ctx, f"AI gagal membaca setelah {tries}x percobaan", keterangan=(p.get("Isi") or "")[:60])
        self.store.replace_catatan(mid, [row])
        bot_id = self.reply(mid, "❓ Maaf, pesan ini belum berhasil dibaca otomatis. Admin akan mengecek manual ya.")
        self.set_reaction(mid, "❓")
        self.store.update_pesan(mid, Status="perlu dicek", Percobaan=tries, Error_Terakhir=err[:300],
                                Balasan_Bot_ID=bot_id, Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))

    def _sender_member(self, p: dict) -> Member | None:
        return self.member_by_author({"id": p.get("Pengirim ID"), "username": ""})

    def _ctx(self, msg_id: str, sender: Member, correction: bool) -> Context:
        return Context(
            msg_id=str(msg_id), sender=sender, sent_date=snowflake_time(msg_id).date(),
            members=self.store.members, link=self.link(msg_id),
            batas_wajar=self.store.setting_int("batas_nominal_wajar", 1_500_000),
            mulai=parse_date(self.store.setting("tanggal_mulai_kkn")),
            selesai=parse_date(self.store.setting("tanggal_selesai_kkn")),
            correction=correction, now_iso=now_wib().strftime("%Y-%m-%d %H:%M"),
        )

    def _read_ai(self, msg: dict, sender_name: str, correction: dict | None = None) -> dict:
        parts = []
        files = [a for a in msg.get("attachments", []) if (a.get("content_type") or "").startswith(FILE_TYPES)]
        for a in files[:10]:  # Discord maks 10 lampiran per pesan
            if (a.get("size") or 0) > 15_000_000:
                continue
            data = self.dc.download(a["url"])
            parts.append({"inline_data": {"mime_type": a["content_type"].split(";")[0],
                                          "data": base64.b64encode(data).decode()}})
        members = [m.nama for m in self.store.members]
        sent_at = snowflake_time(msg["id"])
        parts.insert(0, {"text": user_prompt(sender_name, msg.get("content") or "", len(parts), correction)})
        result, model = self.gemini.generate(system_prompt(members, sent_at), parts, SCHEMA)
        self.log(f"    dibaca oleh {model}: {result.get('jenis')} · {len(result.get('item') or [])} item")
        return result

    def process_one(self, p: dict):
        mid = p["Message ID"]
        msg = self.dc.message(self.channel_id, mid)
        if msg is None:
            self.store.update_pesan(mid, Status="diabaikan", Error_Terakhir="pesan sudah dihapus di Discord",
                                    Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
            return
        ref = (msg.get("message_reference") or {}).get("message_id") or p.get("Balas Ke") or ""
        target = self._resolve_target(ref) if ref else None
        if target and target != mid:
            return self.process_correction(p, msg, target)

        sender = self.member_by_author(msg.get("author", {}))
        if sender is None:
            ghost = Member(p.get("Pengirim") or "?", "", p.get("Pengirim ID", ""), False, 0)
            ctx = self._ctx(mid, ghost, False)
            row = placeholder(ctx, UNREGISTERED,
                              anggota=p.get("Pengirim"), keterangan=(p.get("Isi") or "")[:60])
            self.store.replace_catatan(mid, [row])
            out = Outcome("perlu dicek", [row],
                          "❓ Akun Discord kamu belum terdaftar sebagai anggota. Admin akan mengecek ya.", "❓")
            return self._finish(mid, out)

        result = self._read_ai(msg, sender.nama)
        out = evaluate(result, self._ctx(mid, sender, False))
        if out.change_rows:
            self.store.replace_catatan(mid, out.rows)
        self._finish(mid, out)

    def _resolve_target(self, ref: str) -> str | None:
        """Cari pesan asli yang dikoreksi (boleh reply ke pesan aslinya atau ke balasan bot)."""
        seen = set()
        cur = ref
        while cur and cur not in seen:
            seen.add(cur)
            p = self.store.pesan.get(cur)
            if p is None:
                owner = self._bot_reply_owner(cur)
                if owner is None:
                    return None
                p = self.store.pesan[owner]
                cur = owner
            if p.get("Status") == "koreksi" and p.get("Target"):
                cur = p["Target"]
                continue
            if p.get("Status") == "diabaikan":
                return None
            return cur
        return None

    def process_correction(self, p: dict, msg: dict, target_id: str):
        mid = p["Message ID"]
        tp = self.store.pesan[target_id]
        author_id = str(msg.get("author", {}).get("id", ""))
        self.member_by_author(msg.get("author", {}))  # supaya ID admin terhubung
        if author_id != tp.get("Pengirim ID") and not self.is_admin(author_id):
            bot_id = self.reply(mid, "⛔ Hanya pengirim pesan itu atau admin yang bisa mengoreksi catatannya.")
            self.set_reaction(mid, None)
            self.store.update_pesan(mid, Status="ditolak", Target=target_id, Balasan_Bot_ID=bot_id,
                                    Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
            return
        original = self.dc.message(self.channel_id, target_id) or {
            "id": target_id, "content": tp.get("Isi", ""), "attachments": []}
        sender = self.member_by_author({"id": tp.get("Pengirim ID"), "username": ""}) or \
            Member(tp.get("Pengirim") or "?", "", tp.get("Pengirim ID", ""), False, 0)
        corrector = self.member_by_author(msg.get("author", {}))
        correction = {
            "lama": summarize_rows(self.store.catatan_for(target_id)),
            "dari": corrector.nama if corrector else (p.get("Pengirim") or "?"),
            "teks": msg.get("content") or "",
        }
        result = self._read_ai(original, sender.nama, correction)
        out = evaluate(result, self._ctx(target_id, sender, True))
        now = now_wib().strftime("%Y-%m-%d %H:%M")
        if not out.change_rows:
            self.set_reaction(mid, None)
            self.store.update_pesan(mid, Status="koreksi", Target=target_id, Diperbarui=now)
            return
        self.store.replace_catatan(target_id, out.rows)
        bot_id = self.reply(mid, out.reply)
        self.set_reaction(target_id, out.reaction)
        self.set_reaction(mid, None)
        self.store.update_pesan(target_id, Status=out.pesan_status, Diperbarui=now)
        self.store.update_pesan(mid, Status="koreksi", Target=target_id, Balasan_Bot_ID=bot_id, Diperbarui=now)
        self.stats["koreksi"] += 1

    def _finish(self, mid: str, out: Outcome):
        bot_id = self.reply(mid, out.reply)
        self.set_reaction(mid, out.reaction)
        self.store.update_pesan(mid, Status=out.pesan_status, Balasan_Bot_ID=bot_id, Error_Terakhir="",
                                Diperbarui=now_wib().strftime("%Y-%m-%d %H:%M"))
        key = {"selesai": "dicatat", "perlu dicek": "ditanya", "belum lengkap": "ditanya"}.get(out.pesan_status,
                                                                                               "diabaikan")
        self.stats[key] += 1

    # ------------------------------------------------------------ jalankan
    def run(self):
        ch = self.dc.channel(self.channel_id)
        self.guild_id = ch.get("guild_id")
        self.sync_members()
        self.fetch_new()
        self.process_queue()
