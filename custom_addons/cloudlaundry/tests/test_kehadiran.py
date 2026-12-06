from datetime import timedelta

from odoo.api import call_kw
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase


class TestKehadiran(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.group_user = cls.env.ref("base.group_user")
        cls.staf = cls._buat_user("cl_staf_hadir", "staf_operasional")
        cls.karyawan = cls.env["hr.employee"].create(
            {
                "name": "Staf Uji Kehadiran",
                "user_id": cls.staf.id,
                "x_id_cabang": cls.cabang.id,
            }
        )
        cls.Kehadiran = cls.env["hr.attendance"].with_user(cls.staf)

    @classmethod
    def _buat_user(cls, login, peran):
        return cls.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "groups_id": [(6, 0, [cls.group_user.id])],
                "x_peran": peran,
            }
        )

    def _kehadiran_staf(self):
        return self.env["hr.attendance"].search(
            [("employee_id", "=", self.karyawan.id)]
        )

    def test_check_in_mengisi_cabang_karyawan(self):
        self.Kehadiran.checkIn()
        kehadiran = self._kehadiran_staf()
        self.assertEqual(len(kehadiran), 1)
        self.assertEqual(kehadiran.x_id_cabang, self.cabang)
        self.assertFalse(kehadiran.check_out)

    def test_tombol_header_list(self):
        # Tombol di header list memanggil method lewat call_kw dengan daftar id
        # terpilih sebagai argumen pertama (kosong bila tidak ada yang dicentang).
        call_kw(self.Kehadiran, "checkIn", [[]], {})
        self.assertEqual(len(self._kehadiran_staf()), 1)
        call_kw(self.Kehadiran, "checkOut", [[]], {})
        self.assertTrue(self._kehadiran_staf().check_out)

    def test_check_in_ganda_ditolak(self):
        self.Kehadiran.checkIn()
        with self.assertRaises(UserError):
            self.Kehadiran.checkIn()
        self.assertEqual(len(self._kehadiran_staf()), 1)

    def test_check_out(self):
        with self.assertRaises(UserError):
            self.Kehadiran.checkOut()
        self.Kehadiran.checkIn()
        self.Kehadiran.checkOut()
        self.assertTrue(self._kehadiran_staf().check_out)

    def test_peran_hanya_baca_tetap_bisa_check_in(self):
        admin = self._buat_user("cl_admin_hadir", "admin")
        karyawan_admin = self.env["hr.employee"].create(
            {"name": "Admin Uji", "user_id": admin.id}
        )
        self.env["hr.attendance"].with_user(admin).checkIn()
        self.assertTrue(
            self.env["hr.attendance"].search([("employee_id", "=", karyawan_admin.id)])
        )

    def test_akun_tanpa_karyawan_ditolak(self):
        tanpa_karyawan = self._buat_user("cl_tanpa_karyawan", "kurir")
        with self.assertRaises(UserError):
            self.env["hr.attendance"].with_user(tanpa_karyawan).checkIn()

    def test_daftar_hadir_hari_ini(self):
        Karyawan = self.env["hr.employee"]
        self.assertNotIn(self.karyawan, Karyawan.daftarHadirHariIni(cabang=self.cabang))
        self.Kehadiran.checkIn()
        self.assertIn(self.karyawan, Karyawan.daftarHadirHariIni(cabang=self.cabang))
        kehadiran = self._kehadiran_staf()
        dua_hari_lalu = kehadiran.check_in.date() - timedelta(days=2)
        self.assertNotIn(
            self.karyawan, Karyawan.daftarHadirHariIni(tanggal=dua_hari_lalu)
        )
