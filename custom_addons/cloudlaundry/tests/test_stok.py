from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestStok(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Gudang = cls.env["stock.warehouse"]
        cls.cabang_a = Gudang.create({"name": "Cabang Uji A", "code": "UJA"})
        cls.cabang_b = Gudang.create({"name": "Cabang Uji B", "code": "UJB"})
        litre = cls.env.ref("uom.product_uom_litre")
        cls.bahan = cls.env["product.product"].create(
            {
                "name": "Deterjen Uji Stok",
                "detailed_type": "product",
                "uom_id": litre.id,
                "uom_po_id": litre.id,
                "x_stok_minimum": 10,
            }
        )
        cls.Gerakan = cls.env["stock.move"]
        cls.Quant = cls.env["stock.quant"]

    def _saldo(self, cabang):
        return self.Quant.saldoCabang(self.bahan, cabang)

    def _catat(self, cabang, fisik, jenis="mingguan"):
        return self.Gerakan.catatHitungFisik(cabang, self.bahan, fisik, jenis)

    def _baris_stok(self, cabang):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["cloudlaundry.stok_cabang"].search(
            [("x_id_cabang", "=", cabang.id), ("x_id_bahan", "=", self.bahan.id)]
        )

    def _buat_user(self, login, grup):
        user = self.env["res.users"].with_context(no_reset_password=True).create(
            {
                "name": login,
                "login": login,
                "email": f"{login}@example.com",
                "groups_id": [
                    (6, 0, [self.env.ref("base.group_user").id, self.env.ref(grup).id])
                ],
            }
        )
        return user

    def _pasang_karyawan(self, user, cabang):
        Karyawan = self.env["hr.employee"]
        karyawan = Karyawan.search([("user_id", "=", user.id)], limit=1)
        if karyawan:
            karyawan.x_id_cabang = cabang
        else:
            Karyawan.create(
                {"name": user.name, "user_id": user.id, "x_id_cabang": cabang.id}
            )

    # --- selisih dan penyesuaian
    def test_hitung_selisih(self):
        self.assertEqual(self.Gerakan.hitungSelisih(10, 12.5), 2.5)
        self.assertEqual(self.Gerakan.hitungSelisih(10, 4), -6)
        self.assertEqual(self.Gerakan.hitungSelisih(7, 7), 0)

    def test_hitung_fisik_pertama_menambah_saldo(self):
        self.assertEqual(self._saldo(self.cabang_a), 0)
        gerakan = self._catat(self.cabang_a, 25)
        self.assertEqual(self._saldo(self.cabang_a), 25)
        self.assertEqual(len(gerakan), 1)
        self.assertEqual(gerakan.x_stok_sistem, 0)
        self.assertEqual(gerakan.x_stok_fisik, 25)
        self.assertEqual(gerakan.x_selisih, 25)
        self.assertEqual(gerakan.x_jenis_penyesuaian, "mingguan")
        self.assertEqual(gerakan.x_id_cabang, self.cabang_a)
        self.assertTrue(gerakan.x_tanggal_penyesuaian)

    def test_hitung_fisik_lebih_sedikit_selisih_negatif(self):
        self._catat(self.cabang_a, 25)
        gerakan = self._catat(self.cabang_a, 18, "bulanan")
        self.assertEqual(self._saldo(self.cabang_a), 18)
        self.assertEqual(gerakan.x_stok_sistem, 25)
        self.assertEqual(gerakan.x_selisih, -7)
        self.assertEqual(gerakan.x_jenis_penyesuaian, "bulanan")

    def test_stok_fisik_sama_tidak_membuat_penyesuaian(self):
        self._catat(self.cabang_a, 25)
        self.assertFalse(self._catat(self.cabang_a, 25))
        self.assertEqual(self._saldo(self.cabang_a), 25)

    def test_saldo_terpisah_per_cabang(self):
        self._catat(self.cabang_a, 25)
        self.assertEqual(self._saldo(self.cabang_a), 25)
        self.assertEqual(self._saldo(self.cabang_b), 0)

    def test_stok_fisik_negatif_ditolak(self):
        with self.assertRaises(ValidationError):
            self._catat(self.cabang_a, -1)

    def test_jenis_tidak_valid_ditolak(self):
        with self.assertRaises(UserError):
            self._catat(self.cabang_a, 5, "harian")

    # --- stok per cabang dan stok minimum
    def test_baris_stok_cabang_dan_peringatan_minimum(self):
        self._catat(self.cabang_a, 25)
        baris_a = self._baris_stok(self.cabang_a)
        baris_b = self._baris_stok(self.cabang_b)
        self.assertEqual(baris_a.x_saldo, 25)
        self.assertFalse(baris_a.x_di_bawah_minimum)
        # Cabang tanpa saldo tetap punya baris dan berada di bawah minimum.
        self.assertEqual(baris_b.x_saldo, 0)
        self.assertTrue(baris_b.x_di_bawah_minimum)
        self.assertEqual(baris_b.x_kekurangan, 10)

    def test_stok_tepat_minimum_belum_peringatan(self):
        self._catat(self.cabang_a, 10)
        self.assertFalse(self._baris_stok(self.cabang_a).x_di_bawah_minimum)
        self._catat(self.cabang_a, 9)
        self.assertTrue(self._baris_stok(self.cabang_a).x_di_bawah_minimum)

    def test_cek_stok_minimum_per_cabang(self):
        self._catat(self.cabang_a, 25)
        peringatan = self.Quant.cekStokMinimum(self.cabang_b)
        self.assertIn(self.bahan, peringatan.mapped("x_id_bahan"))
        self.assertNotIn(
            self.bahan, self.Quant.cekStokMinimum(self.cabang_a).mapped("x_id_bahan")
        )

    def test_atur_stok_minimum(self):
        self._catat(self.cabang_a, 25)
        self.bahan.product_tmpl_id.aturStokMinimum(30)
        self.assertTrue(self._baris_stok(self.cabang_a).x_di_bawah_minimum)

    def test_stok_minimum_negatif_ditolak(self):
        with self.assertRaises(ValidationError):
            self.bahan.product_tmpl_id.aturStokMinimum(-1)

    # --- layar hitung fisik
    def test_form_hitung_fisik_menghitung_stok_sistem_dan_selisih(self):
        self._catat(self.cabang_a, 25)
        form = self.env["cloudlaundry.hitung_fisik"].create(
            {
                "x_id_cabang": self.cabang_a.id,
                "x_jenis": "mingguan",
                "x_baris_ids": [(0, 0, {"x_id_bahan": self.bahan.id, "x_stok_fisik": 20})],
            }
        )
        baris = form.x_baris_ids
        self.assertEqual(baris.x_stok_sistem, 25)
        self.assertEqual(baris.x_selisih, -5)

    def test_baris_awal_memuat_bahan_dengan_stok_fisik_sama_sistem(self):
        self._catat(self.cabang_a, 25)
        perintah = self.env["cloudlaundry.hitung_fisik"]._baris_awal(self.cabang_a)
        nilai = [c[2] for c in perintah[1:] if c[2]["x_id_bahan"] == self.bahan.id]
        self.assertEqual(nilai[0]["x_stok_fisik"], 25)

    def test_form_hitung_fisik_mencatat_penyesuaian(self):
        form = self.env["cloudlaundry.hitung_fisik"].create(
            {
                "x_id_cabang": self.cabang_a.id,
                "x_jenis": "bulanan",
                "x_baris_ids": [(0, 0, {"x_id_bahan": self.bahan.id, "x_stok_fisik": 12})],
            }
        )
        aksi = form.action_catat()
        self.assertEqual(aksi["res_model"], "stock.move")
        self.assertEqual(self._saldo(self.cabang_a), 12)

    def test_form_hitung_fisik_tanpa_selisih_memberi_notifikasi(self):
        self._catat(self.cabang_a, 12)
        form = self.env["cloudlaundry.hitung_fisik"].create(
            {
                "x_id_cabang": self.cabang_a.id,
                "x_baris_ids": [(0, 0, {"x_id_bahan": self.bahan.id, "x_stok_fisik": 12})],
            }
        )
        self.assertEqual(form.action_catat()["tag"], "display_notification")

    # --- hak akses
    def test_kepala_store_hanya_cabang_sendiri(self):
        user = self._buat_user("kepala_stok_uji", "cloudlaundry.group_cloudlaundry_kepala_store")
        self._pasang_karyawan(user, self.cabang_a)
        Gerakan = self.Gerakan.with_user(user)
        Gerakan._cek_hak_catat(self.cabang_a)
        with self.assertRaises(AccessError):
            Gerakan._cek_hak_catat(self.cabang_b)

    def test_finance_boleh_semua_cabang(self):
        user = self._buat_user("finance_stok_uji", "cloudlaundry.group_cloudlaundry_finance")
        Gerakan = self.Gerakan.with_user(user)
        Gerakan._cek_hak_catat(self.cabang_a)
        Gerakan._cek_hak_catat(self.cabang_b)

    def test_staf_operasional_ditolak(self):
        user = self._buat_user("staf_stok_uji", "cloudlaundry.group_cloudlaundry_staf_operasional")
        self._pasang_karyawan(user, self.cabang_a)
        with self.assertRaises(AccessError):
            self.Gerakan.with_user(user)._cek_hak_catat(self.cabang_a)