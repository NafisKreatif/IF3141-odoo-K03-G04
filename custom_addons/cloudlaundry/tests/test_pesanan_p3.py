from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


class TestPesananP3(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pelanggan = cls.env["res.partner"].create(
            {"name": "Pelanggan Uji Pembayaran P3", "customer_rank": 1}
        )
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
        vals = {"partner_id": self.pelanggan.id, "x_tipe": "walk_in"}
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
