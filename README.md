# KKN Tracker – Kuningan

Pencatat otomatis pengeluaran pribadi anggota KKN selama di Kuningan
(Discord → GitHub Actions → Gemini → Google Sheets → dashboard GitHub Pages),
untuk laporan dampak ekonomi KKN.

Kunci & token disimpan sebagai **GitHub Secrets**, tidak pernah di dalam repo ini.

## Untuk admin
- **Dashboard:** https://peterikkkkk.github.io/kkn-tracker/
- **Panduan kelompok:** [PANDUAN.md](PANDUAN.md) (di-pin di #catat-pengeluaran)
- **Jadwal:** proses tiap 15 menit, rekap 23.00 WIB (bisa telat 5–30 menit).
- **Jalankan sekarang:** tab *Actions* → "Proses catatan" → *Run workflow*.
- **Edit data:** langsung di Google Sheets tab *Catatan* (ubah nominal/kategori/status). Status `tercatat` masuk angka;
  `perlu dicek` / `belum lengkap` belum; `dihapus` diabaikan. Dashboard ikut berubah di putaran berikutnya.
- **Pengaturan:** tab *Pengaturan* (model Gemini, jeda, batas nominal wajar, tanggal KKN).
- **Jangan** mengurutkan (sort) tab *Pesan*: bot memakai nomor barisnya.
