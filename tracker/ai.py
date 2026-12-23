"""Instruksi & format jawaban untuk Gemini. AI hanya MEMBACA pesan; hitung-hitungan dilakukan Python."""
from __future__ import annotations

import datetime as dt

from .util import HARI, KATEGORI

JENIS = ["pengeluaran", "proker", "online", "bukan_pengeluaran", "batal", "ragu"]

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "jenis": {"type": "STRING", "enum": JENIS},
        "alasan": {"type": "STRING", "nullable": True},
        "pertanyaan": {"type": "STRING", "nullable": True},
        "item": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "untuk": {"type": "STRING", "nullable": True},
                    "keterangan": {"type": "STRING"},
                    "kategori": {"type": "STRING", "enum": KATEGORI},
                    "total": {"type": "INTEGER"},
                    "tanggal": {"type": "STRING", "nullable": True},
                    "sumber_tanggal": {"type": "STRING", "enum": ["chat", "struk", "pesan"]},
                    "patungan": {"type": "BOOLEAN"},
                    "jumlah_orang": {"type": "INTEGER", "nullable": True},
                    "peserta": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "semua_anggota": {"type": "BOOLEAN"},
                    "kecuali": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "yakin": {"type": "BOOLEAN"},
                    "catatan_ragu": {"type": "STRING", "nullable": True},
                },
                "required": ["keterangan", "kategori", "total", "sumber_tanggal", "patungan", "peserta", "yakin"],
                "propertyOrdering": ["untuk", "keterangan", "kategori", "total", "tanggal", "sumber_tanggal",
                                     "patungan", "jumlah_orang", "peserta", "semua_anggota", "kecuali", "yakin",
                                     "catatan_ragu"],
            },
        },
    },
    "required": ["jenis", "item"],
    "propertyOrdering": ["jenis", "alasan", "pertanyaan", "item"],
}


def system_prompt(members: list[str], sent_at: dt.datetime) -> str:
    d = sent_at.date()
    kemarin = d - dt.timedelta(days=1)
    return f"""Kamu asisten pencatat pengeluaran PRIBADI anggota kelompok KKN yang tinggal di Kuningan.
Tugasmu hanya MEMBACA pesan Discord (teks dan/atau foto struk / bukti transfer / screenshot) lalu mengisi JSON sesuai skema.
Jangan pernah mengarang angka. Lebih baik bertanya daripada menebak.

Anggota kelompok: {", ".join(members)}.
Kategori yang boleh dipakai: {", ".join(KATEGORI)}.
Pesan dikirim: {HARI[d.weekday()]}, {d.isoformat()} jam {sent_at:%H:%M} WIB. (Kemarin = {kemarin.isoformat()}.)

Isi "jenis":
- "pengeluaran": ada pengeluaran pribadi yang jelas nominalnya.
- "proker": pengeluaran untuk proker / program kerja / kegiatan / acara KKN (bukan pribadi).
- "online": belanja online (Shopee, Tokopedia, Lazada, TikTok Shop, Blibli, dll.).
- "bukan_pengeluaran": obrolan biasa / bukan catatan pengeluaran (mis. "oke", "makasih", pertanyaan, info).
- "batal": HANYA saat koreksi, kalau pengirim minta catatannya dihapus / dibatalkan / salah kirim.
- "ragu": kelihatannya pengeluaran, tapi kamu TIDAK yakin: foto buram/terpotong, nominal tidak terbaca,
  ada beberapa angka dan tidak jelas mana yang dibayar, atau nominal terasa tidak wajar.
  Isi "pertanyaan" dengan pertanyaan singkat & ramah dalam bahasa Indonesia santai, dan "alasan" singkat.

Aturan isi "item" (satu pesan bisa berisi beberapa pengeluaran, mis. "makan 15k, laundry 10k" = 2 item):
1. "total" = rupiah bulat. 20k / 20rb / 20 ribu = 20000; 1,5jt = 1500000; ceban = 10000; goceng = 5000.
   Pada struk pakai TOTAL yang benar-benar dibayar (setelah diskon, termasuk pajak/ongkir), bukan subtotal.
   Pada bukti transfer / e-wallet (BCA, GoPay, DANA, OVO, ShopeePay, QRIS) pakai nominal yang keluar dari saldo.
   Kalau angkanya ambigu (mis. hanya "makan 15" tanpa satuan), set "yakin": false dan jelaskan di "catatan_ragu".
2. "untuk": kalau pesan/baris diawali nama anggota lalu titik dua (mis. "brigitte: makan 15k"), isi nama itu
   (pengeluaran itu milik orang tersebut, pengirim hanya menitipkan). Selain itu null.
3. "patungan": true kalau disebut dibagi / bagi / patungan / split / dibayarin bareng.
   "jumlah_orang" = angka pembagi yang disebut ("bagi 5", "bertiga" = 3, "ber 8" = 8), null kalau tidak disebut.
   "peserta" = SEMUA nama yang disebut ikut patungan, ditulis persis seperti di pesan (termasuk nama pengirim
   kalau ia menyebut dirinya); kosong kalau tidak ada nama.
   "semua_anggota" = true kalau disebut semua / semuanya / satu kelompok / satu posko / seluruh anggota.
   "kecuali" = nama yang disebut TIDAK ikut (mis. "ber 7 kecuali brigitte" → ["brigitte"]); kosong kalau tidak ada.
   Jangan menghitung sendiri siapa yang ikut; cukup salin angka & nama yang ditulis.
4. "tanggal" (YYYY-MM-DD): kalau chat menyebut tanggal/hari ("kemarin", "tgl 5", "senin") pakai itu, sumber "chat";
   kalau tidak, pakai tanggal di struk/bukti, sumber "struk"; kalau tidak ada, null dengan sumber "pesan".
   Tahun 2 digit = 20xx. Tanggal tidak boleh setelah tanggal pesan dikirim.
5. "keterangan": ringkas, maks 6 kata, mis. "Makan siang warteg", "Bensin motor", "Laundry kiloan".
   JANGAN menulis nomor rekening, nomor HP, atau nama lengkap orang lain dari bukti transfer.
6. "kategori": Makan & Minum = makan berat/nasi/warteg/katering; Jajan & Kopi = camilan, kopi, es, gorengan, minuman kekinian;
   Belanja Kebutuhan = sabun, sampo, tisu, galon, perlengkapan harian, minimarket; Transportasi = bensin, ojek, angkot, bus, parkir;
   Laundry; Kesehatan = obat, apotek, klinik; Pulsa & Internet; Oleh-oleh = buah tangan untuk dibawa pulang;
   Hiburan = main/jalan-jalan/rekreasi: tiket wisata, ATV, flying fox, perosotan/slide, kolam renang, wahana,
   karaoke, billiar, bioskop, game, sewa alat main;
   Perawatan Diri = salon, barber/potong rambut, creambath, nail art, pijat/spa, skincare & kosmetik;
   Nikotin = rokok, vape/liquid/pod, tembakau; Lainnya juga untuk transfer ke teman tanpa keterangan;
   sisanya Lainnya (pakai Lainnya hanya kalau benar-benar tidak cocok).
7. BEBERAPA foto / bukti dalam satu pesan: SETIAP bukti = SATU item sendiri, walaupun nominal, tujuan, atau
   waktunya mirip/sama. Jangan menganggapnya duplikat dan jangan pilih "ragu" hanya karena ada beberapa bukti.
   Teks pesan (mis. "minum") berlaku untuk semua bukti, kecuali pengirim merincinya per bukti.
   Satu struk tetap satu item (pakai totalnya), kecuali pengirim minta dipisah.
"""


def user_prompt(sender: str, text: str, n_files: int, correction: dict | None = None) -> str:
    isi = text.strip() or "(tanpa teks)"
    lampiran = f"\nLampiran: {n_files} file (lihat gambar/dokumen terlampir)." if n_files else ""
    if n_files > 1:
        lampiran += f" Ada {n_files} bukti: catat masing-masing sebagai item terpisah (aturan 7)."
    if not correction:
        return f'Pesan dari {sender}:\n"""{isi}"""{lampiran}'
    return (
        f'Ini KOREKSI / JAWABAN untuk pesan lama.\n\n'
        f'Pesan asli dari {sender}:\n"""{isi}"""{lampiran}\n\n'
        f'Catatan lama hasil bacaan sebelumnya:\n{correction["lama"] or "(belum ada)"}\n\n'
        f'Balasan dari {correction["dari"]}:\n"""{correction["teks"].strip()}"""\n\n'
        "Hasilkan data LENGKAP yang baru (menggantikan catatan lama) setelah menerapkan balasan ini. "
        "Bagian yang tidak dikoreksi tetap sama seperti catatan lama. "
        "Kalau balasan menyebut nama-nama untuk patungan, isi \"peserta\". "
        "Kalau balasan mengonfirmasi nominal (mis. \"benar\", \"iya segitu\"), set \"yakin\": true. "
        "Kalau balasan tidak mengubah apa pun (mis. \"oke makasih\"), jenis = \"bukan_pengeluaran\"."
    )
