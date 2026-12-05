from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase

from ..models.master_data import hari_ini_lokal, rentang_hari_utc


class TestPengantaranF05(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.pelanggan = cls.env["res.partner"].create(
            {
                "name": "Pelanggan Uji Pengantaran F05",
                "customer_rank": 1,
                "x_alamat_jemput": "Jl. Contoh No. 15, Bandung",
            }
        )
        cls.kepala_store = cls.env["hr.employee"].create(
            {
                "name": "Kepala Store Uji Pengantaran F05",
                "x_id_cabang": cls.cabang.id,
            }
        )
        cls.user_kepala_store = cls.env["res.users"].create(
            {
                "name": "Kepala Store Uji Pengantaran F05",
                "login": "kepala_store_uji_pengantaran_f05",
                "x_peran": "kepala_store",
                "x_id_karyawan": cls.kepala_store.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref(
                                "cloudlaundry.group_cloudlaundry_kepala_store"
                            ).id,
                        ],
                    )
                ],
            }
        )
        cls.kepala_store.user_id = cls.user_kepala_store
        cls.kurir = cls.env["hr.employee"].create(
            {
                "name": "Kurir Uji Pengantaran F05",
                "x_id_cabang": cls.cabang.id,
            }
        )
        cls.user_kurir = cls.env["res.users"].create(
            {
                "name": "Kurir Uji Pengantaran F05",
                "login": "kurir_uji_pengantaran_f05",
                "x_peran": "kurir",
                "x_id_karyawan": cls.kurir.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("cloudlaundry.group_cloudlaundry_kurir").id,
                        ],
                    )
                ],
            }
        )
        cls.kurir.user_id = cls.user_kurir
        cls.kurir_lain = cls.env["hr.employee"].create(
            {
                "name": "Kurir Lain Uji Pengantaran F05",
                "x_id_cabang": cls.cabang.id,
            }
        )
        cls.user_kurir_lain = cls.env["res.users"].create(
            {
                "name": "Kurir Lain Uji Pengantaran F05",
                "login": "kurir_lain_uji_pengantaran_f05",
                "x_peran": "kurir",
                "x_id_karyawan": cls.kurir_lain.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("cloudlaundry.group_cloudlaundry_kurir").id,
                        ],
                    )
                ],
            }
        )
        cls.kurir_lain.user_id = cls.user_kurir_lain

    def _buat_pesanan(
        self, tipe="pickup", tahap="siap_antar", status_bayar="lunas"
    ):
        return self.env["sale.order"].with_context(install_mode=True).create(
            {
                "partner_id": self.pelanggan.id,
                "warehouse_id": self.cabang.id,
                "x_tipe": tipe,
                "x_tahap": tahap,
                "x_status_bayar": status_bayar,
            }
        )

    def _buat_pengantaran(self, pesanan, jenis="antar", jadwal=None, kurir=None):
        return self.env["cloudlaundry.pengantaran"].create(
            {
                "x_id_pesanan": pesanan.id,
                "x_id_kurir": (kurir or self.kurir).id,
                "x_jenis": jenis,
                "x_alamat": self.pelanggan.x_alamat_jemput,
                "x_jadwal": jadwal or fields.Datetime.now() + timedelta(hours=1),
            }
        )

    def _konfirmasi_jadwal(self, pengantaran):
        return pengantaran.with_user(self.user_kepala_store).jadwalkan()

    def test_jadwalkan_memvalidasi_pesanan_antar(self):
        pesanan_belum_lunas = self._buat_pesanan(status_bayar="belum_lunas")
        pengantaran_belum_lunas = self._buat_pengantaran(pesanan_belum_lunas)
        with self.assertRaises(ValidationError):
            self._konfirmasi_jadwal(pengantaran_belum_lunas)
        self.assertFalse(pengantaran_belum_lunas.x_waktu_update)

        pesanan_belum_siap = self._buat_pesanan(tahap="dicuci")
        pengantaran_belum_siap = self._buat_pengantaran(pesanan_belum_siap)
        with self.assertRaises(ValidationError):
            self._konfirmasi_jadwal(pengantaran_belum_siap)

        pesanan_walk_in = self._buat_pesanan(tipe="walk_in")
        penjemputan_walk_in = self._buat_pengantaran(
            pesanan_walk_in, jenis="jemput"
        )
        with self.assertRaises(ValidationError):
            self._konfirmasi_jadwal(penjemputan_walk_in)

    def test_jadwalkan_mengisi_waktu_dan_mencegah_jadwal_ganda(self):
        pesanan = self._buat_pesanan()
        pengantaran = self._buat_pengantaran(pesanan)

        self._konfirmasi_jadwal(pengantaran)

        self.assertTrue(pengantaran.x_waktu_update)
        duplikat = self._buat_pengantaran(pesanan)
        with self.assertRaises(ValidationError):
            self._konfirmasi_jadwal(duplikat)

    def test_perbarui_status_berurutan_dan_hanya_untuk_kurir_yang_ditetapkan(self):
        pesanan = self._buat_pesanan()
        pengantaran = self._buat_pengantaran(pesanan)
        self._konfirmasi_jadwal(pengantaran)

        with self.assertRaises(AccessError):
            pengantaran.with_user(self.user_kurir_lain).perbaruiStatus()

        pengantaran.with_user(self.user_kurir).perbaruiStatus()
        self.assertEqual(pengantaran.x_status, "dijemput")
        pengantaran.with_user(self.user_kurir).perbaruiStatus()
        self.assertEqual(pengantaran.x_status, "dalam_perjalanan")
        pengantaran.with_user(self.user_kurir).perbaruiStatus()
        self.assertEqual(pengantaran.x_status, "diterima")
        with self.assertRaises(ValidationError):
            pengantaran.with_user(self.user_kurir).perbaruiStatus()

    def test_daftar_harian_dibatasi_tanggal_dan_kurir(self):
        awal, akhir = rentang_hari_utc(self.env, hari_ini_lokal(self.env))
        pesanan = self._buat_pesanan()
        pengantaran = self._buat_pengantaran(
            pesanan, jadwal=awal + timedelta(hours=1)
        )
        self._konfirmasi_jadwal(pengantaran)
        pesanan_besok = self._buat_pesanan()
        pengantaran_besok = self._buat_pengantaran(
            pesanan_besok, jadwal=akhir + timedelta(hours=1)
        )
        self._konfirmasi_jadwal(pengantaran_besok)

        aksi_admin = self.env["cloudlaundry.pengantaran"].daftarHarian()
        self.assertNotIn("view_id", aksi_admin)
        hasil_admin = self.env["cloudlaundry.pengantaran"].search(
            aksi_admin["domain"]
        )
        self.assertIn(pengantaran, hasil_admin)
        self.assertNotIn(pengantaran_besok, hasil_admin)

        model_kurir = self.env["cloudlaundry.pengantaran"].with_user(
            self.user_kurir
        )
        aksi_kurir = model_kurir.daftarHarian()
        self.assertIn(
            ("x_id_kurir", "=", self.kurir.id),
            aksi_kurir["domain"],
        )
        with self.assertRaises(AccessError):
            model_kurir.daftarHarian(kurir=self.kurir_lain.id)
