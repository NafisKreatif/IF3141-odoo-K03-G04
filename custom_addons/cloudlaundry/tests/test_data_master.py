from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged

NOMOR_BAKU = "6281234567890"


@tagged("post_install", "-at_install")
class TestDataMaster(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Pelanggan = cls.env["res.partner"]
        cls.uom_kg = cls.env.ref("uom.product_uom_kgm")

    def _buat_layanan(self, pengguna=None, **vals):
        data = {
            "name": "Layanan Uji Master",
            "detailed_type": "service",
            "uom_id": self.uom_kg.id,
            "uom_po_id": self.uom_kg.id,
            "list_price": 7000.0,
            "taxes_id": [(5, 0, 0)],
            "x_jenis_layanan": "reguler",
            "x_satuan_harga": "kg",
        }
        data.update(vals)
        Layanan = self.env["product.template"]
        if pengguna:
            Layanan = Layanan.with_user(pengguna)
        return Layanan.create(data)

    def test_01_tiga_format_nomor_tersimpan_identik(self):
        for format_nomor in ("0812-3456 7890", "+6281234567890", NOMOR_BAKU):
            with self.subTest(format_nomor=format_nomor):
                pelanggan = self.Pelanggan.create(
                    {"name": "Uji Format", "x_no_whatsapp": format_nomor}
                )
                self.assertEqual(pelanggan.x_no_whatsapp, NOMOR_BAKU)
                pelanggan.unlink()

    def test_02_normalisasi_saat_write_dan_nomor_kosong(self):
        pelanggan = self.Pelanggan.create({"name": "Uji Write"})
        pelanggan.write({"x_no_whatsapp": "(0813) 9999.0000"})
        self.assertEqual(pelanggan.x_no_whatsapp, "6281399990000")
        pelanggan.write({"x_no_whatsapp": "   "})
        self.assertFalse(pelanggan.x_no_whatsapp)

    def test_03_nomor_ganda_ditolak_dan_menyebut_nama_pertama(self):
        self.Pelanggan.create(
            {"name": "Budi Pertama", "x_no_whatsapp": "0812-3456 7890"}
        )
        with self.assertRaises(ValidationError) as ctx:
            self.Pelanggan.create(
                {"name": "Citra Kedua", "x_no_whatsapp": "+6281234567890"}
            )
        self.assertIn("Budi Pertama", str(ctx.exception))

        kedua = self.Pelanggan.create(
            {"name": "Dewi Ketiga", "x_no_whatsapp": "0813-0000-1111"}
        )
        with self.assertRaises(ValidationError) as ctx:
            kedua.write({"x_no_whatsapp": "62 812-3456 7890"})
        self.assertIn("Budi Pertama", str(ctx.exception))

        with self.assertRaises(ValidationError) as ctx:
            self.Pelanggan.create(
                [
                    {"name": "Eko Batch A", "x_no_whatsapp": "0814-0000-2222"},
                    {"name": "Eko Batch B", "x_no_whatsapp": "+62 814 0000 2222"},
                ]
            )
        self.assertIn("Eko Batch A", str(ctx.exception))

    def test_04_nomor_tidak_valid_ditolak(self):
        for nomor in (
            "0812-ABCD-7890",
            "0812",
            "628123456789012345",
            "0812345678+90",
            "abc",
        ):
            with self.subTest(nomor=nomor), self.assertRaises(ValidationError):
                self.Pelanggan.create(
                    {"name": "Uji Tidak Valid", "x_no_whatsapp": nomor}
                )

    def test_05_tarif_nol_atau_satuan_kosong_ditolak(self):
        for tarif in (0.0, -1000.0):
            with self.subTest(tarif=tarif), self.assertRaises(ValidationError):
                self._buat_layanan(list_price=tarif)
        layanan = self._buat_layanan()
        with self.assertRaises(ValidationError):
            layanan.write({"list_price": 0.0})
        with self.assertRaises(ValidationError):
            self._buat_layanan(x_satuan_harga=False)

    def test_06_durasi_default_per_jenis(self):
        for jenis, durasi in (("reguler", 72.0), ("express", 24.0), ("kilat", 4.0)):
            with self.subTest(jenis=jenis):
                self.assertEqual(
                    self._buat_layanan(x_jenis_layanan=jenis).x_durasi_jam, durasi
                )
                self.assertEqual(
                    self._buat_layanan(
                        x_jenis_layanan=jenis, x_durasi_jam=0.0
                    ).x_durasi_jam,
                    durasi,
                )
        for jenis in ("satuan", "langganan"):
            with self.subTest(jenis=jenis):
                self.assertFalse(
                    self._buat_layanan(x_jenis_layanan=jenis).x_durasi_jam
                )
        self.assertEqual(
            self._buat_layanan(x_jenis_layanan="kilat", x_durasi_jam=6.0).x_durasi_jam,
            6.0,
        )

    def test_07_durasi_default_saat_write_dan_onchange(self):
        layanan = self._buat_layanan(x_jenis_layanan=False)
        self.assertFalse(layanan.x_durasi_jam)
        layanan.write({"x_jenis_layanan": "express"})
        self.assertEqual(layanan.x_durasi_jam, 24.0)

        draf = self.env["product.template"].new({"x_jenis_layanan": "kilat"})
        draf._onchange_x_jenis_layanan()
        self.assertEqual(draf.x_durasi_jam, 4.0)

    def test_08_tarif_berlaku_saat_pesanan_dicatat(self):
        layanan = self._buat_layanan(list_price=7000.0)
        pelanggan = self.Pelanggan.create({"name": "Pelanggan Uji Tarif"})

        def buat_pesanan():
            return self.env["sale.order"].create(
                {
                    "partner_id": pelanggan.id,
                    "order_line": [
                        (
                            0,
                            0,
                            {
                                "product_id": layanan.product_variant_id.id,
                                "product_uom_qty": 2.0,
                            },
                        )
                    ],
                }
            )

        pesanan_1 = buat_pesanan()
        layanan.write({"list_price": 9000.0})
        pesanan_2 = buat_pesanan()
        self.env.flush_all()
        self.env.invalidate_all()

        self.assertEqual(pesanan_1.order_line.price_unit, 7000.0)
        self.assertEqual(pesanan_1.amount_total, 14000.0)
        self.assertEqual(pesanan_2.order_line.price_unit, 9000.0)
        self.assertEqual(pesanan_2.amount_total, 18000.0)

    def test_09_admin_dapat_membuat_layanan(self):
        admin = (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Admin Uji Layanan",
                    "login": "admin_uji_layanan",
                    "groups_id": [
                        (
                            6,
                            0,
                            [
                                self.env.ref("base.group_user").id,
                                self.env.ref("cloudlaundry.group_cloudlaundry_admin").id,
                            ],
                        )
                    ],
                }
            )
        )
        layanan = self._buat_layanan(pengguna=admin, name="Layanan Uji Admin")
        self.assertEqual(layanan.create_uid, admin)
        tersimpan = self.env["product.template"].search(
            [("name", "=", "Layanan Uji Admin")]
        )
        self.assertEqual(tersimpan, layanan)
        self.assertTrue(tersimpan.product_variant_id)
        self.assertEqual(tersimpan.x_durasi_jam, 72.0)
