import re
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import TransactionCase

from odoo.addons.cloudlaundry.models.master_data import hari_ini_lokal
from odoo.addons.cloudlaundry.models.operasional import (
    TENGGAT_SELESAI,
    TENGGAT_TANGGAPAN,
)

# PNG 1x1 piksel yang valid untuk foto barang.
PNG_1X1 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA"
    "60e6kgAAAABJRU5ErkJggg=="
)


class TestKomplain(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        pelanggan = cls.env["res.partner"].create({"name": "Pelanggan Uji Komplain"})
        cls.pelanggan = pelanggan
        cls.pesanan = cls.env["sale.order"].create({"partner_id": pelanggan.id})
        cls.pic = cls.env["hr.employee"].create(
            {"name": "PIC Uji Komplain", "x_id_cabang": cls.cabang.id}
        )

    def _buat_kasus(self, **vals):
        return self.env["project.task"].create(
            {
                "x_jenis_cloudlaundry": "komplain",
                "x_id_pesanan": self.pesanan.id,
                "x_id_cabang": self.cabang.id,
                **vals,
            }
        )

    def _pesanan_selesai(self):
        pesanan = self.env["sale.order"].create({"partner_id": self.pelanggan.id})
        for _ in range(6):
            pesanan.perbaruiTahap()
        self.assertEqual(pesanan.x_tahap, "selesai")
        return pesanan

    def _sampai_penanganan(self, kasus):
        kasus.tetapkanPIC(self.pic)
        kasus.perbaruiStatus("ditanggapi")
        kasus.perbaruiStatus("dalam_penanganan")

    # --- F-10: pencatatan
    def test_nomor_kasus_otomatis_dan_unik(self):
        Tugas = self.env["project.task"].with_context(
            default_x_jenis_cloudlaundry="komplain", default_name="Baru"
        )
        kasus_1 = Tugas.create({"x_id_pesanan": self.pesanan.id})
        kasus_2 = Tugas.create({"x_id_pesanan": self.pesanan.id})
        tahun = str(hari_ini_lokal(self.env).year)
        for kasus in (kasus_1, kasus_2):
            self.assertRegex(kasus.name, r"^KMP-%s-\d{3,}$" % tahun)
        self.assertNotEqual(kasus_1.name, kasus_2.name)

    def test_nomor_eksplisit_tidak_ditimpa(self):
        kasus = self._buat_kasus(name="KMP-UJI-001")
        self.assertEqual(kasus.name, "KMP-UJI-001")

    def test_tugas_operasional_tidak_diberi_nomor_kasus(self):
        tugas = self.env["project.task"].create(
            {"name": "Cuci pesanan uji", "x_jenis_cloudlaundry": "operasional"}
        )
        self.assertEqual(tugas.name, "Cuci pesanan uji")

    def test_waktu_dan_pencatat_terisi(self):
        kasus = self._buat_kasus()
        self.assertTrue(kasus.x_waktu_dicatat)
        self.assertEqual(kasus.x_id_pencatat, self.env.user)

    def test_pesanan_wajib(self):
        with self.assertRaises(ValidationError):
            self._buat_kasus(x_id_pesanan=False)

    def test_kasus_masuk_proyek_komplain(self):
        kasus = self._buat_kasus()
        self.assertEqual(
            kasus.project_id, self.env.ref("cloudlaundry.project_komplain")
        )

    def test_foto_pesanan_tertaut(self):
        foto = self.env["ir.attachment"].unggahFoto(self.pesanan, "foto.png", PNG_1X1)
        kasus = self._buat_kasus()
        self.assertIn(foto, kasus.x_foto_pesanan_ids)

    def test_buat_kasus_menandai_jenis_komplain(self):
        kasus = self.env["project.task"].buatKasus(
            {"name": "Baru", "x_id_pesanan": self.pesanan.id}
        )
        self.assertEqual(kasus.x_jenis_cloudlaundry, "komplain")
        self.assertTrue(kasus.name.startswith("KMP-"))

    # --- F-11: tenggat, PIC, status
    def test_tenggat_dari_waktu_dicatat(self):
        waktu = fields.Datetime.now().replace(microsecond=0)
        kasus = self._buat_kasus(x_waktu_dicatat=waktu)
        self.assertEqual(kasus.x_tenggat_tanggapan, waktu + TENGGAT_TANGGAPAN)
        self.assertEqual(kasus.x_tenggat_selesai, waktu + TENGGAT_SELESAI)
        self.assertEqual(TENGGAT_TANGGAPAN, timedelta(hours=24))
        self.assertEqual(TENGGAT_SELESAI, timedelta(hours=72))

    def test_status_butuh_pic(self):
        kasus = self._buat_kasus()
        with self.assertRaises(UserError):
            kasus.perbaruiStatus("ditanggapi")

    def test_urutan_status_sah(self):
        kasus = self._buat_kasus()
        kasus.tetapkanPIC(self.pic)
        with self.assertRaises(UserError):
            kasus.perbaruiStatus("selesai")
        kasus.perbaruiStatus("ditanggapi")
        with self.assertRaises(UserError):
            kasus.perbaruiStatus("cuci_ulang")
        kasus.perbaruiStatus("dalam_penanganan")
        self.assertEqual(kasus.x_status_komplain, "dalam_penanganan")

    def test_selesai_butuh_hasil_penyelesaian(self):
        kasus = self._buat_kasus()
        self._sampai_penanganan(kasus)
        with self.assertRaises(UserError):
            kasus.perbaruiStatus("selesai")
        kasus.x_hasil_penyelesaian = "Noda sudah dihilangkan."
        kasus.perbaruiStatus("selesai")
        self.assertEqual(kasus.x_status_komplain, "selesai")

    def test_pic_tidak_bisa_diubah_setelah_selesai(self):
        kasus = self._buat_kasus(x_hasil_penyelesaian="Beres.")
        self._sampai_penanganan(kasus)
        kasus.perbaruiStatus("selesai")
        with self.assertRaises(UserError):
            kasus.tetapkanPIC(self.pic)

    # --- penanda terlambat
    def test_belum_ditanggapi_lewat_tenggat_terlambat(self):
        lama = fields.Datetime.now() - timedelta(hours=25)
        kasus = self._buat_kasus(x_waktu_dicatat=lama)
        baru = self._buat_kasus()
        self.assertFalse(kasus.x_terlambat)
        terlambat = (kasus | baru).cekTerlambat()
        self.assertIn(kasus, terlambat)
        self.assertNotIn(baru, terlambat)
        self.assertTrue(kasus.x_terlambat)
        self.assertFalse(baru.x_terlambat)

    def test_penyelesaian_lewat_tenggat_terlambat(self):
        lama = fields.Datetime.now() - timedelta(hours=80)
        kasus = self._buat_kasus(x_waktu_dicatat=lama)
        self._sampai_penanganan(kasus)
        self.assertTrue(kasus.x_terlambat)

    def test_penanda_terlambat_tetap_setelah_selesai(self):
        lama = fields.Datetime.now() - timedelta(hours=80)
        kasus = self._buat_kasus(
            x_waktu_dicatat=lama, x_hasil_penyelesaian="Sudah beres."
        )
        self._sampai_penanganan(kasus)
        kasus.perbaruiStatus("selesai")
        self.assertTrue(kasus.x_terlambat)

    def test_kasus_selesai_tidak_ditandai_oleh_cek(self):
        lama = fields.Datetime.now() - timedelta(hours=80)
        kasus = self._buat_kasus(
            x_waktu_dicatat=lama, x_status_komplain="selesai"
        )
        kasus.cekTerlambat()
        self.assertFalse(kasus.x_terlambat)

    def test_cron_menandai_kasus_terlambat(self):
        lama = fields.Datetime.now() - timedelta(hours=80)
        kasus = self._buat_kasus(x_waktu_dicatat=lama)
        self.env["project.task"].cron_cek_terlambat()
        self.assertTrue(kasus.x_terlambat)

    # --- cuci ulang
    def test_cuci_ulang_mengembalikan_pesanan_selesai_ke_dicuci(self):
        pesanan = self._pesanan_selesai()
        kasus = self._buat_kasus(x_id_pesanan=pesanan.id)
        self._sampai_penanganan(kasus)
        kasus.perbaruiStatus("cuci_ulang")
        self.assertEqual(pesanan.x_tahap, "dicuci")
        self.assertTrue(kasus.x_pernah_cuci_ulang)

    def test_cuci_ulang_tidak_mengubah_pesanan_yang_belum_selesai(self):
        kasus = self._buat_kasus()
        self._sampai_penanganan(kasus)
        tahap_awal = self.pesanan.x_tahap
        kasus.perbaruiStatus("cuci_ulang")
        self.assertEqual(self.pesanan.x_tahap, tahap_awal)
        self.assertEqual(kasus.x_status_komplain, "cuci_ulang")

    def test_cuci_ulang_tercatat_pada_riwayat_pesanan(self):
        pesanan = self._pesanan_selesai()
        kasus = self._buat_kasus(x_id_pesanan=pesanan.id)
        self._sampai_penanganan(kasus)
        kasus.perbaruiStatus("cuci_ulang")
        terbaru = self.env["cloudlaundry.riwayat_status"].search(
            [("x_id_pesanan", "=", pesanan.id)], limit=1
        )
        self.assertEqual(terbaru.x_tahap, "dicuci")