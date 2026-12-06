import base64

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestImporAturKuliner(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.finance = (
            cls.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": "Finance Uji Impor",
                    "login": "finance_uji_impor",
                    "groups_id": [
                        (
                            6,
                            0,
                            [
                                cls.env.ref("base.group_user").id,
                                cls.env.ref("cloudlaundry.group_cloudlaundry_finance").id,
                            ],
                        )
                    ],
                }
            )
        )

    def _buat_wizard(self, jenis, isi):
        return (
            self.env["cloudlaundry.impor_atur_kuliner"]
            .with_user(self.finance)
            .create(
                {
                    "x_jenis_data": jenis,
                    "x_berkas": base64.b64encode(isi.encode("utf-8")),
                    "x_nama_berkas": f"uji_{jenis}.csv",
                }
            )
        )

    def _impor(self, jenis, isi):
        wizard = self._buat_wizard(jenis, isi)
        wizard.prosesImpor()
        return wizard

    def _pelanggan(self, nomor):
        return (
            self.env["res.partner"]
            .with_context(active_test=False)
            .search([("x_no_whatsapp", "=", nomor)])
        )

    def test_01_pelanggan_campuran_valid_dan_tidak_valid(self):
        isi = (
            " Nama ,NO_WHATSAPP, alamat_jemput\n"
            'Rina Kusuma,0857-1111-0001,"Jl. Ganesha No. 10, Bandung"\n'
            "Sari Ayu,08abc,Jl. Cihampelas No. 5\n"
            ",0857-1111-0002,Jl. Dago No. 3\n"
            "\n"
            ",,\n"
            "Tono Sugiarto,+62 857 1111 0003,\n"
        )
        wizard = self._impor("pelanggan", isi)
        self.assertEqual(wizard.x_status, "selesai")
        self.assertEqual(wizard.x_jumlah_berhasil, 2)
        self.assertEqual(wizard.x_jumlah_gagal, 2)
        self.assertEqual(wizard.x_baris_gagal_ids.mapped("x_nomor_baris"), [3, 4])
        gagal_nomor, gagal_nama = wizard.x_baris_gagal_ids
        self.assertIn("tidak valid", gagal_nomor.x_alasan)
        self.assertIn("Sari Ayu", gagal_nomor.x_isi)
        self.assertIn("nama", gagal_nama.x_alasan)
        rina = self._pelanggan("6285711110001")
        self.assertEqual(rina.name, "Rina Kusuma")
        self.assertEqual(rina.x_alamat_jemput, "Jl. Ganesha No. 10, Bandung")
        self.assertEqual(rina.customer_rank, 1)
        self.assertTrue(self._pelanggan("6285711110003"))
        self.assertFalse(self._pelanggan("6285711110002"))

    def test_02_duplikat_dalam_berkas_baris_kedua_gagal(self):
        isi = (
            "nama;no_whatsapp;alamat_jemput\n"
            "Rina Kusuma;0857-1111-0001;Jl. Ganesha No. 10, Bandung\n"
            "Rini Kusumah;+62 857 1111 0001;Jl. Dago No. 3, Bandung\n"
        )
        wizard = self._impor("pelanggan", isi)
        self.assertEqual(wizard.x_jumlah_berhasil, 1)
        self.assertEqual(wizard.x_jumlah_gagal, 1)
        baris = wizard.x_baris_gagal_ids
        self.assertEqual(baris.x_nomor_baris, 3)
        self.assertIn("Rina Kusuma", baris.x_alasan)
        self.assertEqual(len(self._pelanggan("6285711110001")), 1)

    def test_03_header_wajib_hilang_impor_ditolak(self):
        isi = "nama,alamat_jemput\nRina Kusuma,Jl. Ganesha No. 10\n"
        wizard = self._buat_wizard("pelanggan", isi)
        with self.assertRaises(UserError) as ctx:
            wizard.prosesImpor()
        self.assertIn("tidak ditemukan: no_whatsapp.", str(ctx.exception))
        self.assertFalse(
            self.env["res.partner"].search([("name", "=", "Rina Kusuma")])
        )
        self.assertEqual(wizard.x_status, "draf")

    def test_04_impor_layanan(self):
        isi = (
            "nama_layanan,jenis,satuan,tarif,durasi_jam\n"
            "Cuci Uji Reguler,Reguler,kg,8000,\n"
            "Cuci Uji Kilat,kilat,KG,20.000,6\n"
            "Setrika Uji Nol,satuan,pcs,0,24\n"
            "Cuci Uji Premium,premium,kg,9000,\n"
            "Cuci Uji Tarif,reguler,kg,abc,\n"
            "cuci uji reguler,express,kg,9000,\n"
        )
        wizard = self._impor("layanan", isi)
        self.assertEqual(wizard.x_jumlah_berhasil, 2)
        self.assertEqual(wizard.x_jumlah_gagal, 4)
        baris = wizard.x_baris_gagal_ids
        alasan = dict(zip(baris.mapped("x_nomor_baris"), baris.mapped("x_alasan")))
        self.assertEqual(sorted(alasan), [4, 5, 6, 7])
        self.assertIn("lebih dari 0", alasan[4])
        self.assertIn("tidak dikenal", alasan[5])
        self.assertIn("bukan angka", alasan[6])
        self.assertIn("sudah ada", alasan[7])

        Layanan = self.env["product.template"]
        reguler = Layanan.search([("name", "=", "Cuci Uji Reguler")])
        self.assertEqual(reguler.detailed_type, "service")
        self.assertEqual(reguler.x_jenis_layanan, "reguler")
        self.assertEqual(reguler.x_satuan_harga, "kg")
        self.assertEqual(reguler.uom_id, self.env.ref("uom.product_uom_kgm"))
        self.assertEqual(reguler.list_price, 8000.0)
        self.assertEqual(reguler.x_durasi_jam, 72.0)
        kilat = Layanan.search([("name", "=", "Cuci Uji Kilat")])
        self.assertEqual(kilat.list_price, 20000.0)
        self.assertEqual(kilat.x_durasi_jam, 6.0)
        self.assertFalse(
            Layanan.search(
                [("name", "in", ["Setrika Uji Nol", "Cuci Uji Premium", "Cuci Uji Tarif"])]
            )
        )
