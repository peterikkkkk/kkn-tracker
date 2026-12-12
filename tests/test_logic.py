"""Uji logika tanpa internet: python -m unittest discover tests"""
import datetime as dt
import unittest

from tracker.evaluate import Context, evaluate
from tracker.rekap import build_rekap
from tracker.sheets import DEFAULT_ANGGOTA, Member, match_member
from tracker.util import parse_date, parse_int, rupiah, snowflake_from_date, snowflake_time

MEMBERS = [Member(n, "", str(i), n == "Peter", i + 2) for i, n in enumerate(DEFAULT_ANGGOTA)]
BY = {m.nama: m for m in MEMBERS}
DAY = dt.date(2026, 12, 6)


def ctx(sender="Rafiq", **kw):
    return Context(msg_id="111", sender=BY[sender], sent_date=DAY, members=MEMBERS, link="L",
                   mulai=dt.date(2026, 11, 20), selesai=dt.date(2026, 12, 22), now_iso="x", **kw)


def item(**kw):
    base = dict(untuk=None, keterangan="Makan siang", kategori="Makan & Minum", total=20000, tanggal=None,
                sumber_tanggal="pesan", patungan=False, jumlah_orang=None, peserta=[], yakin=True)
    base.update(kw)
    return base


class TestUtil(unittest.TestCase):
    def test_rupiah(self):
        self.assertEqual(rupiah(1500000), "Rp 1.500.000")

    def test_parse_date(self):
        self.assertEqual(parse_date("2026-12-06"), DAY)
        self.assertEqual(parse_date("06/12/2026"), DAY)
        self.assertEqual(parse_date(46362), DAY)  # serial Sheets
        self.assertIsNone(parse_date("besok"))

    def test_parse_int(self):
        self.assertEqual(parse_int("Rp 20.000"), 20000)
        self.assertEqual(parse_int(15000.0), 15000)

    def test_snowflake_roundtrip(self):
        self.assertEqual(snowflake_time(snowflake_from_date(DAY) + (1 << 22)).date(), DAY)

    def test_match(self):
        self.assertIs(match_member(MEMBERS, "brigitte"), BY["Brigitte"])
        self.assertIs(match_member(MEMBERS, "Brigit"), BY["Brigitte"])
        self.assertIs(match_member(MEMBERS, "Fadil"), BY["Fadhil"])
        self.assertIsNone(match_member(MEMBERS, "dina"))


class TestEvaluate(unittest.TestCase):
    def test_simple(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item()]}, ctx())
        self.assertEqual(out.pesan_status, "selesai")
        self.assertEqual(out.reaction, "✅")
        self.assertEqual(len(out.rows), 1)
        self.assertEqual(out.rows[0]["Anggota"], "Rafiq")
        self.assertEqual(out.rows[0]["Nominal"], 20000)
        self.assertIn("✅ Tercatat: Rafiq · Makan & Minum · Rp 20.000 · 6 Des", out.reply)

    def test_titip(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(untuk="brigitte", total=15000)]}, ctx("Cheri"))
        self.assertEqual(out.rows[0]["Anggota"], "Brigitte")
        self.assertEqual(out.rows[0]["Pengirim"], "Cheri")

    def test_patungan_with_outsider(self):
        it = item(total=100000, patungan=True, jumlah_orang=5, peserta=["rafiq", "dina", "cheri", "grace"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "selesai")
        names = sorted(r["Anggota"] for r in out.rows)
        self.assertEqual(names, ["Cheri", "Grace", "Peter", "Rafiq"])  # dina tidak dicatat
        self.assertTrue(all(r["Nominal"] == 20000 for r in out.rows))
        self.assertIn("dibagi 5", out.reply)
        self.assertIn("dina", out.reply)

    def test_patungan_rounding(self):
        it = item(total=100000, patungan=True, peserta=["rafiq", "cheri"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(sum(r["Nominal"] for r in out.rows), 100000)

    def test_patungan_no_names(self):
        it = item(total=100000, patungan=True, jumlah_orang=5)
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx())
        self.assertEqual(out.pesan_status, "belum lengkap")
        self.assertEqual(out.rows[0]["Status"], "belum lengkap")
        self.assertEqual(out.rows[0]["Nominal"], "")
        self.assertIn("Bagi ke siapa saja?", out.reply)

    def test_patungan_count_mismatch(self):
        it = item(total=100000, patungan=True, jumlah_orang=5, peserta=["rafiq"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "belum lengkap")

    def test_patungan_payer_excluded(self):
        # "patungan bertiga jofan, rafiq, fadhil" dari Peter → Peter tidak dihitung
        it = item(total=60000, patungan=True, jumlah_orang=3, peserta=["jofan", "rafiq", "fadhil"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "selesai")
        self.assertEqual(sorted(r["Anggota"] for r in out.rows), ["Fadhil", "Jofan", "Rafiq"])
        self.assertTrue(all(r["Nominal"] == 20000 for r in out.rows))
        self.assertIn("Peter tidak ikut dihitung", out.reply)

    def test_patungan_payer_included_when_count_plus_one(self):
        it = item(total=60000, patungan=True, jumlah_orang=3, peserta=["jofan", "rafiq"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(sorted(r["Anggota"] for r in out.rows), ["Jofan", "Peter", "Rafiq"])

    def test_patungan_all_by_count(self):
        it = item(total=80000, patungan=True, jumlah_orang=8)
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "selesai")
        self.assertEqual(len(out.rows), 8)
        self.assertTrue(all(r["Nominal"] == 10000 for r in out.rows))

    def test_patungan_all_by_word(self):
        it = item(total=80000, patungan=True, semua_anggota=True)
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Grace"))
        self.assertEqual(len(out.rows), 8)

    def test_patungan_except(self):
        it = item(total=70000, patungan=True, jumlah_orang=7, kecuali=["brigitte"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "selesai")
        names = [r["Anggota"] for r in out.rows]
        self.assertEqual(len(names), 7)
        self.assertNotIn("Brigitte", names)

    def test_patungan_except_count_mismatch(self):
        it = item(total=70000, patungan=True, jumlah_orang=6, kecuali=["brigitte"])
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "belum lengkap")

    def test_patungan_seven_without_names_asks(self):
        it = item(total=70000, patungan=True, jumlah_orang=7)
        out = evaluate({"jenis": "pengeluaran", "item": [it]}, ctx("Peter"))
        self.assertEqual(out.pesan_status, "belum lengkap")

    def test_proker_online(self):
        self.assertIn("proker", evaluate({"jenis": "proker", "item": []}, ctx()).reply)
        self.assertIn("online", evaluate({"jenis": "online", "item": []}, ctx()).reply)

    def test_chat_ignored(self):
        out = evaluate({"jenis": "bukan_pengeluaran", "item": []}, ctx())
        self.assertEqual(out.pesan_status, "diabaikan")
        self.assertFalse(out.change_rows)

    def test_ragu(self):
        out = evaluate({"jenis": "ragu", "pertanyaan": "Fotonya buram, totalnya berapa?", "item": []}, ctx())
        self.assertEqual(out.pesan_status, "perlu dicek")
        self.assertEqual(out.rows[0]["Status"], "perlu dicek")
        self.assertIn("buram", out.reply)

    def test_not_sure_amount(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(yakin=False, catatan_ragu="15 atau 15.000?")]}, ctx())
        self.assertEqual(out.pesan_status, "perlu dicek")

    def test_too_big_then_confirmed(self):
        it = item(total=3000000)
        self.assertEqual(evaluate({"jenis": "pengeluaran", "item": [it]}, ctx()).pesan_status, "perlu dicek")
        self.assertEqual(evaluate({"jenis": "pengeluaran", "item": [it]}, ctx(correction=True)).pesan_status,
                         "selesai")

    def test_date_priority_and_future(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(tanggal="2026-12-05", sumber_tanggal="chat")]}, ctx())
        self.assertEqual(out.rows[0]["Tanggal"], "2026-12-05")
        out = evaluate({"jenis": "pengeluaran", "item": [item(tanggal="2026-12-09", sumber_tanggal="struk")]}, ctx())
        self.assertEqual(out.rows[0]["Tanggal"], "2026-12-06")

    def test_outside_kkn(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(tanggal="2026-10-01", sumber_tanggal="struk")]}, ctx())
        self.assertEqual(out.pesan_status, "perlu dicek")

    def test_multi_items(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(), item(keterangan="Laundry", kategori="Laundry",
                                                                       total=10000)]}, ctx())
        self.assertEqual([r["ID"] for r in out.rows], ["111-1", "111-2"])

    def test_unknown_titip(self):
        out = evaluate({"jenis": "pengeluaran", "item": [item(untuk="budi")]}, ctx())
        self.assertEqual(out.pesan_status, "perlu dicek")

    def test_cancel(self):
        out = evaluate({"jenis": "batal", "item": []}, ctx(correction=True))
        self.assertEqual(out.rows, [])
        self.assertTrue(out.change_rows)


class TestRekap(unittest.TestCase):
    def test_rekap(self):
        rows = [
            {"Tanggal": "2026-12-06", "Anggota": "Rafiq", "Kategori": "Makan & Minum", "Nominal": 20000,
             "Status": "tercatat"},
            {"Tanggal": "2026-12-06", "Anggota": "Cheri", "Kategori": "Laundry", "Nominal": 10000,
             "Status": "tercatat"},
            {"Tanggal": "2026-12-05", "Anggota": "Cheri", "Kategori": "Laundry", "Nominal": 5000,
             "Status": "tercatat"},
            {"Tanggal": "2026-12-06", "Anggota": "Grace", "Pengirim": "Grace", "Keterangan": "Struk",
             "Nominal": "", "Status": "perlu dicek", "Alasan": "Foto buram"},
        ]
        text = build_rekap(rows, DEFAULT_ANGGOTA, DAY, antre=2, link="https://x")
        self.assertIn("Minggu, 6 Desember 2026", text)
        self.assertIn("Total kelompok hari ini: **Rp 30.000**", text)
        self.assertIn("Kategori terbanyak: Makan & Minum", text)
        self.assertIn("Total sejak awal KKN s.d. 6 Des: **Rp 35.000**", text)
        self.assertIn("Foto buram", text)
        self.assertIn("2 pesan masih antre", text)


class FakeStore:
    def __init__(self, members, pesan, catatan):
        self.members, self.pesan, self.catatan = members, pesan, catatan

    def set_member_id(self, m, uid):
        m.user_id = uid

    def catatan_for(self, mid):
        return [c for c in self.catatan if c["Message ID"] == mid]

    def replace_catatan(self, mid, rows):
        self.catatan = [c for c in self.catatan if c["Message ID"] != mid] + rows

    def update_pesan(self, mid, **kw):
        self.pesan[mid].update({k.replace("_", " "): v for k, v in kw.items()})


class FakeDiscord:
    def user(self, uid):
        return {"id": uid, "username": "ayambawang"}


class TestDashboard(unittest.TestCase):
    def test_kategori_terbesar(self):
        from tracker.dashboard import build_data
        rows = [
            {"Tanggal": "2026-12-06", "Anggota": "Rafiq", "Kategori": "Makan & Minum", "Nominal": 30000, "Status": "tercatat"},
            {"Tanggal": "2026-12-06", "Anggota": "Rafiq", "Kategori": "Laundry", "Nominal": 10000, "Status": "tercatat"},
            {"Tanggal": "2026-12-06", "Anggota": "Rafiq", "Kategori": "Laundry", "Nominal": 99000, "Status": "perlu dicek"},
        ]
        data = build_data(rows, DEFAULT_ANGGOTA, {"tanggal_mulai_kkn": "2026-12-03"})
        by = {a["nama"]: a for a in data["anggota"]}
        self.assertEqual(by["Rafiq"]["kategori_terbesar"], {"nama": "Makan & Minum", "total": 30000, "persen": 75})
        self.assertIsNone(by["Grace"]["kategori_terbesar"])


class TestTanggalRekap(unittest.TestCase):
    def t(self, *a):
        from tracker.rekap import tanggal_rekap
        return tanggal_rekap(*a)

    def test_late_run_recaps_yesterday(self):
        from tracker.util import WIB
        now = dt.datetime(2026, 12, 9, 8, 44, tzinfo=WIB)
        self.assertEqual(self.t(now, dt.date(2026, 12, 7)), [dt.date(2026, 12, 8)])

    def test_on_time(self):
        from tracker.util import WIB
        now = dt.datetime(2026, 12, 9, 23, 2, tzinfo=WIB)
        self.assertEqual(self.t(now, dt.date(2026, 12, 8)), [dt.date(2026, 12, 9)])
        self.assertEqual(self.t(now, dt.date(2026, 12, 9)), [])  # sudah terkirim → tidak dobel

    def test_catch_up_and_bounds(self):
        from tracker.util import WIB
        now = dt.datetime(2026, 12, 9, 23, 0, tzinfo=WIB)
        self.assertEqual(self.t(now, dt.date(2026, 12, 6)), [dt.date(2026, 12, 7), dt.date(2026, 12, 8),
                                                             dt.date(2026, 12, 9)])
        self.assertEqual(len(self.t(now, dt.date(2026, 12, 1))), 3)
        self.assertEqual(self.t(now, None), [dt.date(2026, 12, 9)])
        late = dt.datetime(2026, 12, 23, 1, 0, tzinfo=WIB)
        self.assertEqual(self.t(late, dt.date(2026, 12, 21), None, dt.date(2026, 12, 22)), [dt.date(2026, 12, 22)])
        self.assertEqual(self.t(dt.datetime(2026, 12, 24, 23, 0, tzinfo=WIB), dt.date(2026, 12, 22), None,
                                dt.date(2026, 12, 22)), [])


class TestSyncMembers(unittest.TestCase):
    def test_username_fixed_moves_rows(self):
        from tracker.processor import Processor
        members = [Member("Brigitte", "brigittexx", "999", False, 3), Member("Cheri", "ayambawang", "", False, 5),
                   Member("Rafiq", "rafiqq", "", False, 4)]
        pesan = {"1": {"Message ID": "1", "Pengirim ID": "999", "Status": "selesai", "Channel": "C"}}
        catatan = [{"Message ID": "1", "Anggota": "Brigitte", "Pengirim": "Brigitte", "Nominal": 9000},
                   {"Message ID": "1", "Anggota": "Rafiq", "Pengirim": "Brigitte", "Nominal": 9000}]
        store = FakeStore(members, pesan, catatan)
        pr = Processor(store, FakeDiscord(), None, "C")
        pr.log = lambda *a: None
        pr.sync_members()
        self.assertEqual(members[0].user_id, "")
        self.assertEqual(members[1].user_id, "999")
        self.assertEqual(sorted(c["Anggota"] for c in store.catatan), ["Cheri", "Rafiq"])
        self.assertTrue(all(c["Pengirim"] == "Cheri" for c in store.catatan))
        pr.sync_members()  # kedua kali tidak mengubah apa-apa
        self.assertEqual(sorted(c["Anggota"] for c in store.catatan), ["Cheri", "Rafiq"])


if __name__ == "__main__":
    unittest.main()
