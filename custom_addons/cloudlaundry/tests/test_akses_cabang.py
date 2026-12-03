from datetime import datetime

from odoo.tests.common import TransactionCase


class TestAksesCabang(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Gudang = cls.env["stock.warehouse"]
        cls.cabang_a = Gudang.create({"name": "Uji Cabang A", "code": "UJA"})
        cls.cabang_b = Gudang.create({"name": "Uji Cabang B", "code": "UJB"})

        cls.admin_a = cls._buat_akun("uji_admin_a", "admin", cls.cabang_a)
        cls.admin_nol = cls._buat_akun("uji_admin_nol", "admin", None)
        cls.finance = cls._buat_akun("uji_finance", "finance", None)
        cls.area_manager = cls._buat_akun("uji_area_manager", "area_manager", None)
        cls.kurir_a = cls._buat_akun("uji_kurir_a", "kurir", cls.cabang_a)
        cls.staf_a1 = cls._buat_akun("uji_staf_a1", "staf_operasional", cls.cabang_a)
        cls.staf_a2 = cls._buat_akun("uji_staf_a2", "staf_operasional", cls.cabang_a)

        pelanggan = cls.env["res.partner"].create({"name": "Pelanggan Uji"})
        Pesanan = cls.env["sale.order"]
        cls.pesanan_a = Pesanan.create(
            {"partner_id": pelanggan.id, "warehouse_id": cls.cabang_a.id}
        )
        cls.pesanan_b = Pesanan.create(
            {"partner_id": pelanggan.id, "warehouse_id": cls.cabang_b.id}
        )

        Pengantaran = cls.env["cloudlaundry.pengantaran"]
        cls.antar_a = Pengantaran.create(
            {"x_id_pesanan": cls.pesanan_a.id, "x_jenis": "antar"}
        )
        cls.antar_b = Pengantaran.create(
            {"x_id_pesanan": cls.pesanan_b.id, "x_jenis": "antar"}
        )

        cls.hadir_1 = cls._buat_kehadiran(cls.staf_a1, cls.cabang_a)
        cls.hadir_2 = cls._buat_kehadiran(cls.staf_a2, cls.cabang_a)

        proyek = cls.env["project.project"].create(
            {"name": "Proyek Uji Cabang", "privacy_visibility": "employees"}
        )
        Tugas = cls.env["project.task"]
        cls.tugas_a = Tugas.create(
            {"name": "Tugas A", "project_id": proyek.id, "x_id_cabang": cls.cabang_a.id}
        )
        cls.tugas_b = Tugas.create(
            {"name": "Tugas B", "project_id": proyek.id, "x_id_cabang": cls.cabang_b.id}
        )

    @classmethod
    def _buat_akun(cls, login, peran, cabang):
        karyawan = cls.env["hr.employee"].create(
            {"name": login, "x_id_cabang": cabang.id if cabang else False}
        )
        user = cls.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
                "x_peran": peran,
                "x_id_karyawan": karyawan.id,
            }
        )
        karyawan.user_id = user
        return user

    @classmethod
    def _buat_kehadiran(cls, user, cabang):
        return cls.env["hr.attendance"].create(
            {
                "employee_id": user.x_id_karyawan.id,
                "x_id_cabang": cabang.id,
                "check_in": datetime(2026, 1, 5, 8, 0),
                "check_out": datetime(2026, 1, 5, 16, 0),
            }
        )

    def _terlihat(self, model, user, records):
        return self.env[model].with_user(user).search([("id", "in", records.ids)])

    def test_admin_cabang_a_hanya_lihat_pesanan_cabang_a(self):
        semua = self.pesanan_a | self.pesanan_b
        terlihat = self._terlihat("sale.order", self.admin_a, semua)
        self.assertEqual(terlihat, self.pesanan_a)
        self.assertNotIn(self.pesanan_b, terlihat)

    def test_finance_pusat_lihat_pesanan_kedua_cabang(self):
        semua = self.pesanan_a | self.pesanan_b
        self.assertEqual(self._terlihat("sale.order", self.finance, semua), semua)

    def test_kurir_cabang_a_tidak_lihat_pengantaran_cabang_b(self):
        semua = self.antar_a | self.antar_b
        terlihat = self._terlihat("cloudlaundry.pengantaran", self.kurir_a, semua)
        self.assertEqual(terlihat, self.antar_a)
        self.assertNotIn(self.antar_b, terlihat)

    def test_staf_tetap_hanya_lihat_kehadiran_sendiri(self):
        semua = self.hadir_1 | self.hadir_2
        terlihat = self._terlihat("hr.attendance", self.staf_a1, semua)
        self.assertEqual(terlihat, self.hadir_1)

    def test_peran_cabang_tanpa_cabang_tidak_lihat_apa_pun(self):
        semua = self.pesanan_a | self.pesanan_b
        self.assertFalse(self._terlihat("sale.order", self.admin_nol, semua))

    def test_admin_cabang_a_hanya_lihat_tugas_cabang_a(self):
        semua = self.tugas_a | self.tugas_b
        terlihat = self._terlihat("project.task", self.admin_a, semua)
        self.assertEqual(terlihat, self.tugas_a)
        self.assertNotIn(self.tugas_b, terlihat)

    def test_area_manager_pusat_lihat_tugas_kedua_cabang(self):
        semua = self.tugas_a | self.tugas_b
        self.assertEqual(self._terlihat("project.task", self.area_manager, semua), semua)
