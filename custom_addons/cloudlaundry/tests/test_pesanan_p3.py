import re
from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import HttpCase, TransactionCase


class TestPesananP3(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.pelanggan = cls.env["res.partner"].create(
            {"name": "Pelanggan Uji Pembayaran P3", "customer_rank": 1}
        )
        cls.karyawan_admin = cls.env["hr.employee"].create(
            {
                "name": "Admin Uji Pembayaran P3",
                "x_id_cabang": cls.cabang.id,
            }
        )
        cls.user_admin = cls.env["res.users"].create(
            {
                "name": "Admin Uji Pembayaran P3",
                "login": "admin_uji_pembayaran_p3",
                "x_peran": "admin",
                "x_id_karyawan": cls.karyawan_admin.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("cloudlaundry.group_cloudlaundry_admin").id,
                        ],
                    )
                ],
            }
        )
        cls.karyawan_admin.user_id = cls.user_admin
        uom_unit = cls.env.ref("uom.product_uom_unit")
        cls.layanan = cls.env["product.template"].create(
            {
                "name": "Layanan Uji Pembayaran P3",
                "detailed_type": "service",
                "uom_id": uom_unit.id,
                "uom_po_id": uom_unit.id,
                "list_price": 12500.0,
                "taxes_id": [(5, 0, 0)],
            }
        )

    def _buat_pesanan_uji(self, waktu_diterima=None, tambah_layanan=True):
        vals = {
            "partner_id": self.pelanggan.id,
            "warehouse_id": self.cabang.id,
            "x_tipe": "walk_in",
        }
        if waktu_diterima:
            vals["x_waktu_diterima"] = waktu_diterima
        pesanan = self.env["sale.order"].create(vals)
        if tambah_layanan:
            self.env["sale.order.line"].tambahItem(
                pesanan, self.layanan, qty=2.0
            )
        return pesanan

    def test_catat_pembayaran_tunai_melunasi_pesanan(self):
        pesanan = self._buat_pesanan_uji()

        with self.assertRaises(ValidationError):
            pesanan.write({"x_status_bayar": "lunas"})

        pesanan.action_catat_pembayaran_tunai()

        pembayaran = self.env["cloudlaundry.pembayaran"].search(
            [("x_id_pesanan", "=", pesanan.id)]
        )
        self.assertEqual(len(pembayaran), 1)
        self.assertEqual(pembayaran.x_metode, "tunai")
        self.assertEqual(pembayaran.x_status, "berhasil")
        self.assertEqual(pembayaran.x_nominal, pesanan.amount_total)
        self.assertEqual(pembayaran.x_mata_uang_id, pesanan.currency_id)
        self.assertTrue(pembayaran.x_waktu)
        self.assertEqual(pesanan.x_status_bayar, "lunas")

        with self.assertRaises(ValidationError):
            pesanan.action_catat_pembayaran_tunai()
        with self.assertRaises(ValidationError):
            pesanan.write({"x_status_bayar": "belum_lunas"})
        self.assertEqual(
            self.env["cloudlaundry.pembayaran"].search_count(
                [("x_id_pesanan", "=", pesanan.id)]
            ),
            1,
        )

    def test_tagihan_qris_dibuat_dan_dibuka_ulang_tanpa_duplikasi(self):
        pesanan = self._buat_pesanan_uji()

        aksi = pesanan.with_user(self.user_admin).action_buka_tagihan_qris()
        pembayaran = self.env["cloudlaundry.pembayaran"].search(
            [("x_id_pesanan", "=", pesanan.id), ("x_metode", "=", "qris")]
        )

        self.assertIn(f"/cloudlaundry/pembayaran/{pesanan.x_token_portal}", aksi["url"])
        self.assertEqual(len(pembayaran), 1)
        self.assertEqual(pembayaran.x_status, "menunggu")
        self.assertEqual(pembayaran.x_nominal, pesanan.amount_total)
        self.assertEqual(pembayaran.x_mata_uang_id, pesanan.currency_id)

        pesanan.with_user(self.user_admin).action_buka_tagihan_qris()
        self.assertEqual(
            self.env["cloudlaundry.pembayaran"].search_count(
                [
                    ("x_id_pesanan", "=", pesanan.id),
                    ("x_metode", "=", "qris"),
                    ("x_status", "=", "menunggu"),
                ]
            ),
            1,
        )

    def test_verifikasi_qris_simulasi_melunasi_pesanan(self):
        pesanan = self._buat_pesanan_uji()
        pembayaran = (
            self.env["cloudlaundry.pembayaran"]
            .with_user(self.user_admin)
            .buatTagihanQRIS(pesanan)
        )

        self.assertTrue(pembayaran.verifikasiNotifikasi())

        self.assertEqual(pembayaran.x_status, "berhasil")
        self.assertTrue(pembayaran.x_waktu)
        self.assertEqual(pesanan.x_status_bayar, "lunas")
        self.assertTrue(pembayaran.verifikasiNotifikasi())

    def test_verifikasi_qris_menolak_nominal_tagihan_yang_kedaluwarsa(self):
        pesanan = self._buat_pesanan_uji()
        pembayaran = (
            self.env["cloudlaundry.pembayaran"]
            .with_user(self.user_admin)
            .buatTagihanQRIS(pesanan)
        )
        pesanan.order_line.write({"product_uom_qty": 3.0})

        with self.assertRaises(ValidationError):
            pembayaran.verifikasiNotifikasi()

        self.assertEqual(pembayaran.x_status, "menunggu")
        self.assertEqual(pesanan.x_status_bayar, "belum_lunas")

    def test_nominal_tunai_harus_sama_dengan_sisa_tagihan(self):
        pesanan = self._buat_pesanan_uji()
        pembayaran_model = self.env["cloudlaundry.pembayaran"]
        nominal_berlebih = pesanan.amount_total + 1

        with self.assertRaises(ValidationError):
            pembayaran_model.catatTunai(pesanan, nominal=nominal_berlebih)
        with self.assertRaises(ValidationError):
            pembayaran_model.catatTunai(
                pesanan, nominal=pesanan.amount_total - 1
            )

        self.assertEqual(pesanan.x_status_bayar, "belum_lunas")
        self.assertFalse(
            pembayaran_model.search([("x_id_pesanan", "=", pesanan.id)])
        )

    def test_pembayaran_tunai_menggunakan_sisa_setelah_pembayaran_sebelumnya(self):
        pesanan = self._buat_pesanan_uji()
        pembayaran_model = self.env["cloudlaundry.pembayaran"]
        nominal_awal = 5000.0
        pembayaran_model.create(
            {
                "x_id_pesanan": pesanan.id,
                "x_metode": "qris",
                "x_nominal": nominal_awal,
                "x_mata_uang_id": pesanan.currency_id.id,
                "x_status": "berhasil",
                "x_waktu": fields.Datetime.now(),
            }
        )

        pembayaran_tunai = pembayaran_model.catatTunai(pesanan)

        self.assertEqual(
            pembayaran_tunai.x_nominal,
            pesanan.amount_total - nominal_awal,
        )
        self.assertEqual(pesanan.x_status_bayar, "lunas")

    def test_tolak_pembayaran_tunai_untuk_tagihan_nol(self):
        pesanan = self._buat_pesanan_uji(tambah_layanan=False)

        with self.assertRaises(ValidationError):
            pesanan.action_catat_pembayaran_tunai()

        self.assertEqual(pesanan.x_status_bayar, "belum_lunas")
        self.assertFalse(
            self.env["cloudlaundry.pembayaran"].search(
                [("x_id_pesanan", "=", pesanan.id)]
            )
        )

    def test_lama_tunggakan_hanya_dihitung_untuk_pesanan_belum_lunas(self):
        waktu_diterima = fields.Datetime.now() - timedelta(days=3, hours=5)
        pesanan = self._buat_pesanan_uji(waktu_diterima=waktu_diterima)

        self.assertIn("3 hari", pesanan.x_lama_tunggakan)
        self.assertIn("jam", pesanan.x_lama_tunggakan)

        pesanan.action_catat_pembayaran_tunai()
        self.assertFalse(pesanan.x_lama_tunggakan)


class TestPortalPayment(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cabang = cls.env.ref("stock.warehouse0")
        pelanggan = cls.env["res.partner"].create(
            {"name": "Pelanggan Portal QRIS Uji", "customer_rank": 1}
        )
        karyawan_admin = cls.env["hr.employee"].create(
            {
                "name": "Admin Portal QRIS Uji",
                "x_id_cabang": cabang.id,
            }
        )
        cls.user_admin = cls.env["res.users"].create(
            {
                "name": "Admin Portal QRIS Uji",
                "login": "admin_portal_qris_uji",
                "x_peran": "admin",
                "x_id_karyawan": karyawan_admin.id,
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            cls.env.ref("base.group_user").id,
                            cls.env.ref("cloudlaundry.group_cloudlaundry_admin").id,
                        ],
                    )
                ],
            }
        )
        karyawan_admin.user_id = cls.user_admin
        uom_unit = cls.env.ref("uom.product_uom_unit")
        layanan = cls.env["product.template"].create(
            {
                "name": "Layanan Portal QRIS Uji",
                "detailed_type": "service",
                "uom_id": uom_unit.id,
                "uom_po_id": uom_unit.id,
                "list_price": 12500.0,
                "taxes_id": [(5, 0, 0)],
            }
        )
        cls.pesanan = cls.env["sale.order"].create(
            {
                "partner_id": pelanggan.id,
                "warehouse_id": cabang.id,
                "x_tipe": "walk_in",
            }
        )
        cls.env["sale.order.line"].tambahItem(cls.pesanan, layanan, qty=2.0)

    def test_portal_qris_download_and_simulated_verification(self):
        self.pesanan.with_user(self.user_admin).action_buka_tagihan_qris()
        url = f"/cloudlaundry/pembayaran/{self.pesanan.x_token_portal}"

        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Tagihan QRIS", response.text)
        self.assertIn("Jumlah tagihan", response.text)
        self.assertIn("Rp", response.text)
        self.assertIn("Verifikasi Pembayaran", response.text)
        self.assertIn("bukan QRIS aktif", response.text)

        download = self.url_open(f"{url}/qris.png")
        self.assertEqual(download.status_code, 200)
        self.assertIn("image/png", download.headers.get("Content-Type", ""))
        self.assertIn(
            "attachment; filename=\"qris-demonstrasi.png\"",
            download.headers.get("Content-Disposition", ""),
        )
        self.assertTrue(download.content.startswith(b"\x89PNG\r\n\x1a\n"))

        csrf = re.search(
            r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"',
            response.text,
        )
        self.assertTrue(csrf)
        verified = self.url_open(
            f"{url}/verifikasi",
            data={"csrf_token": csrf.group(1)},
        )
        self.assertEqual(verified.status_code, 200)
        self.assertIn("Pembayaran berhasil diverifikasi", verified.text)
        self.assertEqual(self.pesanan.x_status_bayar, "lunas")
        self.assertEqual(
            self.env["cloudlaundry.pembayaran"].search(
                [
                    ("x_id_pesanan", "=", self.pesanan.id),
                    ("x_metode", "=", "qris"),
                ]
            ).x_status,
            "berhasil",
        )
