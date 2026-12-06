import base64
from datetime import date, datetime

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestRekapKehadiran(TransactionCase):
    # Semua jam ditulis dalam UTC. Jam masuk cabang 08:00 WIB = 01:00 UTC.
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.cabang.x_jam_masuk = 8.0
        cls.karyawan = cls.env["hr.employee"].create(
            {"name": "Staf Uji Rekap", "x_id_cabang": cls.cabang.id}
        )
        Kehadiran = cls.env["hr.attendance"]
        # Hari 1: masuk 08:30 WIB (terlambat 30 menit), lalu check-in kedua sore.
        Kehadiran.create(
            {
                "employee_id": cls.karyawan.id,
                "check_in": datetime(2026, 10, 5, 1, 30),
                "check_out": datetime(2026, 10, 5, 5, 0),
            }
        )
        Kehadiran.create(
            {
                "employee_id": cls.karyawan.id,
                "check_in": datetime(2026, 10, 5, 6, 0),
                "check_out": datetime(2026, 10, 5, 10, 0),
            }
        )
        # Hari 2: masuk 07:50 WIB (tepat waktu).
        Kehadiran.create(
            {
                "employee_id": cls.karyawan.id,
                "check_in": datetime(2026, 10, 6, 0, 50),
                "check_out": datetime(2026, 10, 6, 10, 0),
            }
        )
        cls.env.flush_all()

    def _rekap_harian(self):
        return self.env["cloudlaundry.rekap_kehadiran"].search(
            [("x_id_karyawan", "=", self.karyawan.id)], order="x_tanggal"
        )

    def test_satu_baris_per_hari(self):
        hari_1, hari_2 = self._rekap_harian()
        self.assertEqual(hari_1.x_tanggal, date(2026, 10, 5))
        self.assertEqual(hari_1.x_id_cabang, self.cabang)
        self.assertTrue(hari_1.x_terlambat)
        self.assertEqual(hari_1.x_menit_terlambat, 30)
        self.assertEqual(hari_2.x_tanggal, date(2026, 10, 6))
        self.assertFalse(hari_2.x_terlambat)
        self.assertEqual(hari_2.x_menit_terlambat, 0)

    def test_jam_kerja_dijumlah_per_hari(self):
        hari_1 = self._rekap_harian()[0]
        kehadiran = self.env["hr.attendance"].search(
            [
                ("employee_id", "=", self.karyawan.id),
                ("check_in", "<", datetime(2026, 10, 6)),
            ]
        )
        self.assertEqual(len(kehadiran), 2)
        self.assertAlmostEqual(
            hari_1.x_jam_kerja, sum(kehadiran.mapped("worked_hours")), places=4
        )

    def test_rekap_periode(self):
        Kehadiran = self.env["hr.attendance"]
        rekap = Kehadiran.rekapPeriode(date(2026, 10, 1), date(2026, 10, 31), self.cabang)
        baris = next(b for b in rekap if b["karyawan"] == self.karyawan)
        self.assertEqual(baris["hari_hadir"], 2)
        self.assertEqual(baris["jumlah_terlambat"], 1)
        self.assertEqual(baris["menit_terlambat"], 30)
        kosong = Kehadiran.rekapPeriode(date(2026, 9, 1), date(2026, 9, 30))
        self.assertFalse([b for b in kosong if b["karyawan"] == self.karyawan])

    def test_ekspor_csv(self):
        wizard = self.env["cloudlaundry.ekspor_rekap_kehadiran"].create(
            {
                "x_tanggal_awal": date(2026, 10, 1),
                "x_tanggal_akhir": date(2026, 10, 31),
                "x_id_cabang": self.cabang.id,
            }
        )
        aksi = wizard.eksporCsv()
        self.assertEqual(aksi["type"], "ir.actions.act_url")
        lampiran_id = int(aksi["url"].split("/web/content/")[1].split("?")[0])
        lampiran = self.env["ir.attachment"].browse(lampiran_id)
        isi = base64.b64decode(lampiran.datas).decode("utf-8-sig")
        self.assertIn("Hari Hadir", isi)
        self.assertIn("Staf Uji Rekap", isi)

    def test_periode_terbalik_ditolak(self):
        with self.assertRaises(ValidationError):
            self.env["cloudlaundry.ekspor_rekap_kehadiran"].create(
                {
                    "x_tanggal_awal": date(2026, 10, 31),
                    "x_tanggal_akhir": date(2026, 10, 1),
                }
            )
