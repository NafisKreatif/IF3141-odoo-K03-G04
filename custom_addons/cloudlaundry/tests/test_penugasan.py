from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase

from odoo.addons.cloudlaundry.models.master_data import hari_ini_lokal


class TestPenugasan(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.hari_ini = hari_ini_lokal(cls.env)
        Karyawan = cls.env["hr.employee"]
        cls.staf_a = Karyawan.create({"name": "Staf A", "x_id_cabang": cls.cabang.id})
        cls.staf_b = Karyawan.create({"name": "Staf B", "x_id_cabang": cls.cabang.id})
        cls.staf_absen = Karyawan.create(
            {"name": "Staf Absen", "x_id_cabang": cls.cabang.id}
        )
        for staf in cls.staf_a | cls.staf_b:
            cls.env["hr.attendance"].create(
                {"employee_id": staf.id, "check_in": fields.Datetime.now()}
            )
        pelanggan = cls.env["res.partner"].create({"name": "Pelanggan Uji Tugas"})
        cls.pesanan = cls.env["sale.order"].create({"partner_id": pelanggan.id})

    def _buat_tugas(self, **vals):
        return self.env["project.task"].create(
            {
                "name": "Tugas Uji",
                "x_jenis_cloudlaundry": "operasional",
                "x_id_cabang": self.cabang.id,
                "x_id_pesanan": self.pesanan.id,
                "x_tanggal": self.hari_ini,
                "x_tahap": "cuci",
                "x_id_pic": self.staf_a.id,
                **vals,
            }
        )

    def test_tugas_masuk_proyek_operasional(self):
        tugas = self._buat_tugas()
        self.assertEqual(
            tugas.project_id, self.env.ref("cloudlaundry.project_operasional")
        )

    def test_pic_harus_hadir(self):
        tugas = self._buat_tugas()
        self.assertIn(self.staf_a, tugas.x_pic_tersedia_ids)
        self.assertNotIn(self.staf_absen, tugas.x_pic_tersedia_ids)
        with self.assertRaises(ValidationError):
            self._buat_tugas(x_id_pic=self.staf_absen.id)

    def test_transisi_status(self):
        tugas = self._buat_tugas()
        with self.assertRaises(UserError):
            tugas.tandaiSelesai()
        tugas.mulaiKerjakan()
        self.assertEqual(tugas.x_status, "dikerjakan")
        with self.assertRaises(UserError):
            tugas.mulaiKerjakan()
        tugas.tandaiSelesai()
        self.assertEqual(tugas.x_status, "selesai")

    def test_mulai_tanpa_pic_ditolak(self):
        tugas = self._buat_tugas(x_id_pic=False)
        with self.assertRaises(UserError):
            tugas.mulaiKerjakan()

    def test_penanda_tertunda(self):
        lewat = fields.Datetime.now() - timedelta(hours=1)
        tugas = self._buat_tugas(
            x_jadwal_mulai=lewat - timedelta(hours=1), x_jadwal_selesai=lewat
        )
        tepat_waktu = self._buat_tugas(
            x_tahap="kering",
            x_jadwal_selesai=fields.Datetime.now() + timedelta(hours=1),
        )
        self.assertTrue(tugas.x_tertunda)
        self.assertFalse(tepat_waktu.x_tertunda)
        Tugas = self.env["project.task"]
        self.assertIn(tugas, Tugas.search([("x_tertunda", "=", True)]))
        self.assertNotIn(tepat_waktu, Tugas.search([("x_tertunda", "=", True)]))
        tugas.mulaiKerjakan()
        tugas.tandaiSelesai()
        self.assertFalse(tugas.x_tertunda)

    def test_penanda_dobel(self):
        tugas_a = self._buat_tugas()
        tugas_a_lagi = self._buat_tugas()
        self.assertFalse(tugas_a.x_dobel, "PIC sama tidak dihitung dobel")
        tugas_b = self._buat_tugas(x_id_pic=self.staf_b.id)
        tahap_lain = self._buat_tugas(x_id_pic=self.staf_b.id, x_tahap="kemas")
        (tugas_a | tugas_a_lagi | tugas_b | tahap_lain).invalidate_recordset(["x_dobel"])
        self.assertTrue(tugas_a.x_dobel)
        self.assertTrue(tugas_b.x_dobel)
        self.assertFalse(tahap_lain.x_dobel)
        dobel = self.env["project.task"].search([("x_dobel", "=", True)])
        self.assertIn(tugas_b, dobel)
        self.assertNotIn(tahap_lain, dobel)
        self.assertEqual(tugas_b.cekDobel(), tugas_b)
