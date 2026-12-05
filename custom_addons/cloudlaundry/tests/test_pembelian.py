from datetime import date, datetime

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase


class TestPembelian(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Gudang = cls.env["stock.warehouse"]
        cls.cabang_a = Gudang.create({"name": "Cabang Beli A", "code": "PBA"})
        cls.cabang_b = Gudang.create({"name": "Cabang Beli B", "code": "PBB"})
        Partner = cls.env["res.partner"]
        cls.supplier_1 = Partner.tambahSupplier("PT Uji Satu", "Rina")
        cls.supplier_2 = Partner.tambahSupplier("PT Uji Dua", "Budi")
        cls.supplier_3 = Partner.tambahSupplier("PT Uji Tiga", "Sari")
        litre = cls.env.ref("uom.product_uom_litre")
        cls.bahan = cls.env["product.product"].create(
            {
                "name": "Deterjen Uji Beli",
                "detailed_type": "product",
                "uom_id": litre.id,
                "uom_po_id": litre.id,
                "standard_price": 20000,
                "supplier_taxes_id": [(5, 0, 0)],
            }
        )
        cls.PO = cls.env["purchase.order"]
        cls.Quant = cls.env["stock.quant"]

    def _po(self, cabang, supplier, jumlah=10, harga=None, tanggal=None):
        return self.PO.buatPO(cabang, supplier, [(self.bahan, jumlah, harga)], tanggal)

    def _saldo(self, cabang):
        return self.Quant.saldoCabang(self.bahan, cabang)

    def _buat_user(self, login, grup):
        return self.env["res.users"].with_context(no_reset_password=True).create(
            {
                "name": login,
                "login": login,
                "email": f"{login}@example.com",
                "groups_id": [
                    (6, 0, [self.env.ref("base.group_user").id, self.env.ref(grup).id])
                ],
            }
        )

    def _pasang_karyawan(self, user, cabang):
        Karyawan = self.env["hr.employee"]
        karyawan = Karyawan.search([("user_id", "=", user.id)], limit=1)
        if karyawan:
            karyawan.x_id_cabang = cabang
        else:
            Karyawan.create(
                {"name": user.name, "user_id": user.id, "x_id_cabang": cabang.id}
            )

    # --- supplier
    def test_tambah_supplier(self):
        supplier = self.supplier_1
        self.assertGreater(supplier.supplier_rank, 0)
        self.assertEqual(supplier.x_narahubung, "Rina")

    def test_supplier_wajib_nama_dan_narahubung(self):
        Partner = self.env["res.partner"]
        with self.assertRaises(ValidationError):
            Partner.tambahSupplier("  ", "Rina")
        with self.assertRaises(ValidationError):
            Partner.tambahSupplier("PT Tanpa Narahubung", "")

    def test_nama_supplier_unik_tanpa_membedakan_huruf(self):
        with self.assertRaises(ValidationError):
            self.env["res.partner"].tambahSupplier("pt uji SATU", "Lain")

    def test_ubah_supplier(self):
        self.supplier_1.ubahSupplier(x_narahubung="Dewi", phone="022-555")
        self.assertEqual(self.supplier_1.x_narahubung, "Dewi")
        self.assertEqual(self.supplier_1.phone, "022-555")

    def test_ubah_supplier_kolom_tidak_sah(self):
        with self.assertRaises(UserError):
            self.supplier_1.ubahSupplier(supplier_rank=0)

    # --- PO draf
    def test_po_draf_ke_cabang_tujuan(self):
        po = self._po(self.cabang_a, self.supplier_1)
        self.assertEqual(po.x_status_pembelian, "draf")
        self.assertEqual(po.x_id_cabang, self.cabang_a)
        self.assertEqual(po.picking_type_id, self.cabang_a.in_type_id)

    def test_harga_item_acuan_dan_eksplisit(self):
        po = self._po(self.cabang_a, self.supplier_1)
        self.assertEqual(po.order_line.price_unit, 20000)
        po2 = self._po(self.cabang_a, self.supplier_1, harga=18500)
        self.assertEqual(po2.order_line.price_unit, 18500)

    def test_po_tanpa_item_ditolak(self):
        with self.assertRaises(ValidationError):
            self.PO.buatPO(self.cabang_a, self.supplier_1, [])

    def test_cabang_diturunkan_dari_tipe_penerimaan(self):
        po = self.PO.create(
            {
                "partner_id": self.supplier_1.id,
                "picking_type_id": self.cabang_b.in_type_id.id,
            }
        )
        self.assertEqual(po.x_id_cabang, self.cabang_b)

    def test_ganti_cabang_pada_draf_memindahkan_tipe_penerimaan(self):
        po = self._po(self.cabang_a, self.supplier_1)
        po.x_id_cabang = self.cabang_b
        self.assertEqual(po.picking_type_id, self.cabang_b.in_type_id)

    def test_tambah_item_hanya_pada_draf(self):
        po = self._po(self.cabang_a, self.supplier_1)
        self.env["purchase.order.line"].tambahItem(po, self.bahan, 5, 19000)
        self.assertEqual(len(po.order_line), 2)
        with self.assertRaises(ValidationError):
            self.env["purchase.order.line"].tambahItem(po, self.bahan, 0)
        po.konfirmasiPO()
        with self.assertRaises(UserError):
            self.env["purchase.order.line"].tambahItem(po, self.bahan, 5)

    # --- konfirmasi
    def test_konfirmasi_po_menjadi_dipesan(self):
        po = self._po(self.cabang_a, self.supplier_1)
        po.konfirmasiPO()
        self.assertEqual(po.x_status_pembelian, "dipesan")
        self.assertTrue(po.picking_ids)

    def test_konfirmasi_po_tanpa_item_ditolak(self):
        po = self.PO.create(
            {"partner_id": self.supplier_1.id, "x_id_cabang": self.cabang_a.id}
        )
        with self.assertRaises(UserError):
            po.konfirmasiPO()

    def test_konfirmasi_dua_kali_ditolak(self):
        po = self._po(self.cabang_a, self.supplier_1)
        po.konfirmasiPO()
        with self.assertRaises(UserError):
            po.konfirmasiPO()

    def test_cabang_tidak_bisa_diganti_setelah_dipesan(self):
        po = self._po(self.cabang_a, self.supplier_1)
        po.konfirmasiPO()
        with self.assertRaises(UserError):
            po.x_id_cabang = self.cabang_b

    # --- penerimaan
    def test_terima_barang_menambah_stok_cabang_tujuan(self):
        po = self._po(self.cabang_a, self.supplier_1, jumlah=12)
        po.konfirmasiPO()
        self.assertEqual(self._saldo(self.cabang_a), 0)
        po.terimaBarang()
        self.assertEqual(po.x_status_pembelian, "diterima")
        self.assertEqual(self._saldo(self.cabang_a), 12)
        self.assertEqual(self._saldo(self.cabang_b), 0)

    def test_terima_barang_sebelum_dipesan_ditolak(self):
        po = self._po(self.cabang_a, self.supplier_1)
        with self.assertRaises(UserError):
            po.terimaBarang()

    def test_terima_barang_dua_kali_ditolak(self):
        po = self._po(self.cabang_a, self.supplier_1)
        po.konfirmasiPO()
        po.terimaBarang()
        with self.assertRaises(UserError):
            po.terimaBarang()

    # --- riwayat harga
    def _riwayat_contoh(self):
        t1, t2, t3 = (
            datetime(2026, 10, 5, 3, 0),
            datetime(2026, 11, 2, 3, 0),
            datetime(2026, 11, 10, 3, 0),
        )
        po1 = self._po(self.cabang_a, self.supplier_1, harga=21000, tanggal=t1)
        po2 = self._po(self.cabang_a, self.supplier_1, harga=22500, tanggal=t2)
        po3 = self._po(self.cabang_a, self.supplier_2, harga=21500, tanggal=t3)
        draf = self._po(self.cabang_a, self.supplier_1, harga=99999, tanggal=t3)
        (po1 | po2 | po3).konfirmasiPO()
        return po1, po2, po3, draf

    def test_riwayat_harga_terbaru_dulu_tanpa_draf(self):
        po1, po2, po3, draf = self._riwayat_contoh()
        Item = self.env["purchase.order.line"]
        semua = Item.riwayatHarga(self.bahan)
        self.assertEqual(semua.mapped("price_unit"), [21500, 22500, 21000])
        self.assertNotIn(draf.order_line, semua)

    def test_riwayat_harga_per_supplier(self):
        self._riwayat_contoh()
        Item = self.env["purchase.order.line"]
        riwayat = Item.riwayatHarga(self.bahan, self.supplier_1)
        self.assertEqual(riwayat.mapped("price_unit"), [22500, 21000])
        self.assertEqual(
            Item.riwayatHarga(self.bahan, self.supplier_2).mapped("price_unit"), [21500]
        )

    def test_harga_acuan_dari_pesanan_terakhir_supplier(self):
        self._riwayat_contoh()
        self.assertEqual(
            self._po(self.cabang_a, self.supplier_1).order_line.price_unit, 22500
        )
        self.assertEqual(
            self._po(self.cabang_a, self.supplier_2).order_line.price_unit, 21500
        )
        # Supplier tanpa riwayat memakai harga acuan bahan.
        self.assertEqual(
            self._po(self.cabang_a, self.supplier_3).order_line.price_unit, 20000
        )

    # --- rekap
    def test_rekap_pembelian_per_cabang(self):
        dalam = datetime(2026, 11, 10, 3, 0)
        luar = datetime(2026, 12, 2, 3, 0)
        a = self._po(self.cabang_a, self.supplier_1, jumlah=10, harga=1000, tanggal=dalam)
        b = self._po(self.cabang_b, self.supplier_1, jumlah=5, harga=2000, tanggal=dalam)
        diluar = self._po(self.cabang_a, self.supplier_1, jumlah=1, harga=500, tanggal=luar)
        draf = self._po(self.cabang_a, self.supplier_1, jumlah=1, harga=700, tanggal=dalam)
        (a | b | diluar).konfirmasiPO()
        rekap = self.PO.rekapPembelian(date(2026, 11, 1), date(2026, 11, 30))
        per_cabang = {
            baris["cabang"][0]: baris
            for baris in rekap
            if baris["cabang"] and baris["cabang"][0] in (self.cabang_a.id, self.cabang_b.id)
        }
        self.assertEqual(per_cabang[self.cabang_a.id]["total"], 10000)
        self.assertEqual(per_cabang[self.cabang_a.id]["jumlah_po"], 1)
        self.assertEqual(per_cabang[self.cabang_b.id]["total"], 10000)
        self.assertEqual(draf.x_status_pembelian, "draf")
        satu_cabang = self.PO.rekapPembelian(
            date(2026, 11, 1), date(2026, 11, 30), self.cabang_b
        )
        self.assertEqual([b_["total"] for b_ in satu_cabang], [10000])

    # --- hak akses
    def test_hanya_finance_boleh_memesan(self):
        po = self._po(self.cabang_a, self.supplier_1)
        finance = self._buat_user("finance_beli_uji", "cloudlaundry.group_cloudlaundry_finance")
        kepala = self._buat_user("kepala_beli_uji", "cloudlaundry.group_cloudlaundry_kepala_store")
        po.with_user(finance)._cek_hak_pesan()
        with self.assertRaises(AccessError):
            po.with_user(kepala)._cek_hak_pesan()

    def test_kepala_store_hanya_terima_untuk_cabang_sendiri(self):
        po_a = self._po(self.cabang_a, self.supplier_1)
        po_b = self._po(self.cabang_b, self.supplier_1)
        kepala = self._buat_user("kepala_terima_uji", "cloudlaundry.group_cloudlaundry_kepala_store")
        self._pasang_karyawan(kepala, self.cabang_a)
        po_a.with_user(kepala)._cek_hak_terima()
        with self.assertRaises(AccessError):
            po_b.with_user(kepala)._cek_hak_terima()

    def test_staf_operasional_tidak_boleh_terima(self):
        po = self._po(self.cabang_a, self.supplier_1)
        staf = self._buat_user("staf_beli_uji", "cloudlaundry.group_cloudlaundry_staf_operasional")
        with self.assertRaises(AccessError):
            po.with_user(staf)._cek_hak_terima()