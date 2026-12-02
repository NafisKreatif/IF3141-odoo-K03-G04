from datetime import date, datetime

from odoo.tests.common import TransactionCase


class TestDasbor(TransactionCase):
    # Semua data di bulan Agustus 2026 agar tidak bercampur dengan data demo.
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cabang = cls.env.ref("stock.warehouse0")
        cls.cabang_lain = cls.env["stock.warehouse"].create(
            {"name": "Cabang Uji Dasbor", "code": "CUD"}
        )
        Produk = cls.env["product.product"]
        cls.layanan_kg = Produk.create(
            {"name": "Cuci Uji Kg", "detailed_type": "service", "x_satuan_harga": "kg"}
        )
        cls.layanan_pcs = Produk.create(
            {"name": "Bantal Uji", "detailed_type": "service", "x_satuan_harga": "pcs"}
        )
        cls.pelanggan = cls.env["res.partner"].create({"name": "Pelanggan Uji Dasbor"})
        cls.kurir = cls.env["hr.employee"].create({"name": "Kurir Uji Dasbor"})

        # Cabang utama: pesanan 1 tepat janji, pesanan 2 terlambat.
        cls.pesanan_1 = cls._buat_pesanan(
            cls.cabang, datetime(2026, 8, 3, 2), datetime(2026, 8, 5, 2), 4, 2
        )
        cls.pesanan_2 = cls._buat_pesanan(
            cls.cabang, datetime(2026, 8, 4, 2), datetime(2026, 8, 6, 2), 3, 0
        )
        cls._catat_siap(cls.pesanan_1, datetime(2026, 8, 4, 9))
        cls._catat_siap(cls.pesanan_2, datetime(2026, 8, 7, 9))
        # Cabang lain: pesanan 3 tepat janji.
        cls.pesanan_3 = cls._buat_pesanan(
            cls.cabang_lain, datetime(2026, 8, 3, 2), datetime(2026, 8, 5, 2), 2, 0
        )
        cls._catat_siap(cls.pesanan_3, datetime(2026, 8, 4, 9))

        Pengantaran = cls.env["cloudlaundry.pengantaran"]
        Pengantaran.create(
            {
                "x_id_pesanan": cls.pesanan_1.id,
                "x_id_kurir": cls.kurir.id,
                "x_jenis": "antar",
                "x_jadwal": datetime(2026, 8, 5, 3),
                "x_status": "diterima",
                "x_waktu_update": datetime(2026, 8, 5, 2, 30),
            }
        )
        Pengantaran.create(
            {
                "x_id_pesanan": cls.pesanan_2.id,
                "x_jenis": "antar",
                "x_jadwal": datetime(2026, 8, 7, 3),
                "x_status": "diterima",
                "x_waktu_update": datetime(2026, 8, 7, 5),
            }
        )
        Pengantaran.create(
            {
                "x_id_pesanan": cls.pesanan_2.id,
                "x_id_kurir": cls.kurir.id,
                "x_jenis": "jemput",
                "x_jadwal": datetime(2026, 8, 4, 1),
            }
        )

        cls.komplain = cls.env["project.task"].create(
            {
                "name": "KMP-UJI-001",
                "x_jenis_cloudlaundry": "komplain",
                "x_id_cabang": cls.cabang.id,
                "x_id_pesanan": cls.pesanan_2.id,
                "x_waktu_dicatat": datetime(2026, 8, 8, 2),
            }
        )
        cls.komplain.write({"x_status_komplain": "cuci_ulang"})
        cls.komplain.write({"x_status_komplain": "selesai"})
        cls.env.flush_all()

    @classmethod
    def _buat_pesanan(cls, cabang, diterima, janji, kg, pcs):
        baris = [
            (0, 0, {"product_id": cls.layanan_kg.id, "product_uom_qty": kg, "price_unit": 7000})
        ]
        if pcs:
            baris.append(
                (0, 0, {"product_id": cls.layanan_pcs.id, "product_uom_qty": pcs, "price_unit": 5000})
            )
        return cls.env["sale.order"].create(
            {
                "partner_id": cls.pelanggan.id,
                "warehouse_id": cabang.id,
                "date_order": diterima,
                "x_waktu_diterima": diterima,
                "x_perkiraan_selesai": janji,
                "order_line": baris,
            }
        )

    @classmethod
    def _catat_siap(cls, pesanan, waktu):
        cls.env["cloudlaundry.riwayat_status"].create(
            {"x_id_pesanan": pesanan.id, "x_tahap": "siap_antar", "x_waktu": waktu}
        )

    def _kpi(self, cabang):
        return self.env["cloudlaundry.kpi_bulanan"].search(
            [("x_bulan", "=", date(2026, 8, 1)), ("x_id_cabang", "=", cabang.id)]
        )

    def test_kpi_per_cabang(self):
        kpi = self._kpi(self.cabang)
        self.assertEqual(len(kpi), 1)
        self.assertAlmostEqual(
            kpi.x_omzet, self.pesanan_1.amount_total + self.pesanan_2.amount_total
        )
        self.assertEqual(kpi.x_jumlah_pesanan, 2)
        self.assertAlmostEqual(kpi.x_volume_kg, 7, msg="Hanya layanan per kg")
        self.assertEqual(kpi.x_pesanan_dinilai, 2)
        self.assertEqual(kpi.x_pesanan_tepat_janji, 1)
        self.assertAlmostEqual(kpi.x_persen_tepat_janji, 50.0)
        self.assertAlmostEqual(kpi.x_persen_antar_tepat_waktu, 50.0)
        self.assertEqual(kpi.x_jumlah_pengantaran, 3)
        self.assertAlmostEqual(kpi.x_persen_kurir_internal, 200.0 / 3)

    def test_komplain_cuci_ulang_tetap_tercatat(self):
        self.assertTrue(self.komplain.x_pernah_cuci_ulang)
        kpi = self._kpi(self.cabang)
        self.assertEqual(kpi.x_jumlah_komplain, 1)
        self.assertEqual(kpi.x_jumlah_cuci_ulang, 1)

    def test_persen_gabungan_dihitung_dari_total(self):
        self.assertAlmostEqual(self._kpi(self.cabang_lain).x_persen_tepat_janji, 100.0)
        # 50% dan 100% tidak dirata-rata menjadi 75%, tetapi 2 dari 3 = 66,67%.
        hasil = self.env["cloudlaundry.kpi_bulanan"].read_group(
            [
                ("x_bulan", "=", date(2026, 8, 1)),
                ("x_id_cabang", "in", (self.cabang | self.cabang_lain).ids),
            ],
            ["x_persen_tepat_janji:sum"],
            ["x_bulan:month"],
        )
        self.assertEqual(len(hasil), 1)
        self.assertAlmostEqual(hasil[0]["x_persen_tepat_janji"], 200.0 / 3)
