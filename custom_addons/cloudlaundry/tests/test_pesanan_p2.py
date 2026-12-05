import base64
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

from odoo.exceptions import ValidationError
from odoo.tests.common import HttpCase, TransactionCase, tagged

PNG_1X1_B64 = base64.b64encode(
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
).decode("ascii")

JPEG_BYTES_B64 = base64.b64encode(
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
).decode("ascii")

WEBP_BYTES_B64 = base64.b64encode(
    b"RIFF\x18\x00\x00\x00WEBPVP8 \x0c\x00\x00\x000\x01\x00\x9d\x01* \x00 \x00\x00\x00"
).decode("ascii")

TEXT_BYTES_B64 = base64.b64encode(b"ini bukan berkas gambar").decode("ascii")


@tagged("post_install", "-at_install")
class TestPesananP2(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group_user = cls.env.ref("base.group_user")
        cls.cabang_a = cls.env["stock.warehouse"].create(
            {
                "name": "Cabang Test Dipatiukur",
                "code": "TDPU",
                "x_alamat": "Jl. Dipatiukur No. 68B Test",
            }
        )
        cls.pelanggan = cls.env["res.partner"].create(
            {
                "name": "Pelanggan Uji P2",
                "customer_rank": 1,
                "x_no_whatsapp": "089900112233",
                "x_alamat_jemput": "Jl. Pengujian No. 42, Bandung",
                "phone": "089900112233",
                "email": "pelanggan.p2@example.com",
            }
        )

        uom_kg = cls.env.ref("uom.product_uom_kgm")
        uom_pcs = cls.env.ref("uom.product_uom_unit")

        cls.layanan_reguler = cls.env["product.template"].create(
            {
                "name": "Cuci Reguler Uji Kg",
                "detailed_type": "service",
                "uom_id": uom_kg.id,
                "uom_po_id": uom_kg.id,
                "list_price": 7000.0,
                "taxes_id": [(5, 0, 0)],
                "x_jenis_layanan": "reguler",
                "x_satuan_harga": "kg",
                "x_durasi_jam": 48.0,
            }
        )
        cls.layanan_kilat = cls.env["product.template"].create(
            {
                "name": "Cuci Kilat Uji Kg",
                "detailed_type": "service",
                "uom_id": uom_kg.id,
                "uom_po_id": uom_kg.id,
                "list_price": 18000.0,
                "taxes_id": [(5, 0, 0)],
                "x_jenis_layanan": "kilat",
                "x_satuan_harga": "kg",
                "x_durasi_jam": 6.0,
            }
        )
        cls.layanan_setrika = cls.env["product.template"].create(
            {
                "name": "Setrika Uji Pcs",
                "detailed_type": "service",
                "uom_id": uom_pcs.id,
                "uom_po_id": uom_pcs.id,
                "list_price": 5000.0,
                "taxes_id": [(5, 0, 0)],
                "x_jenis_layanan": "satuan",
                "x_satuan_harga": "pcs",
                "x_durasi_jam": 24.0,
            }
        )

        cls.karyawan_admin = cls.env["hr.employee"].create(
            {"name": "Karyawan Admin P2", "x_id_cabang": cls.cabang_a.id}
        )
        cls.user_admin = cls.env["res.users"].create(
            {
                "name": "Admin Uji P2",
                "login": "p2_admin_uji",
                "x_peran": "admin",
                "x_id_karyawan": cls.karyawan_admin.id,
                "groups_id": [(6, 0, [cls.group_user.id])],
            }
        )
        cls.karyawan_admin.user_id = cls.user_admin

        cls.karyawan_staf = cls.env["hr.employee"].create(
            {"name": "Karyawan Staf P2", "x_id_cabang": cls.cabang_a.id}
        )
        cls.user_staf = cls.env["res.users"].create(
            {
                "name": "Staf Uji P2",
                "login": "p2_staf_uji",
                "x_peran": "staf_operasional",
                "x_id_karyawan": cls.karyawan_staf.id,
                "groups_id": [(6, 0, [cls.group_user.id])],
            }
        )
        cls.karyawan_staf.user_id = cls.user_staf

        cls.karyawan_kepala = cls.env["hr.employee"].create(
            {"name": "Karyawan Kepala P2", "x_id_cabang": cls.cabang_a.id}
        )
        cls.user_kepala = cls.env["res.users"].create(
            {
                "name": "Kepala Store Uji P2",
                "login": "p2_kepala_uji",
                "x_peran": "kepala_store",
                "x_id_karyawan": cls.karyawan_kepala.id,
                "groups_id": [(6, 0, [cls.group_user.id])],
            }
        )
        cls.karyawan_kepala.user_id = cls.user_kepala

    def _buat_pesanan_uji(self, user=None, waktu_diterima=None):
        user = user or self.user_admin
        vals = {
            "partner_id": self.pelanggan.id,
            "x_tipe": "pickup",
        }
        if waktu_diterima is not None:
            vals["x_waktu_diterima"] = waktu_diterima
        return self.env["sale.order"].with_user(user).buatPesanan(vals)

    def test_01_buat_pesanan_defaults_kalkulasi_dan_acl_staf(self):
        waktu_masuk = datetime(2026, 11, 15, 9, 0, 0)
        order1 = self._buat_pesanan_uji(waktu_diterima=waktu_masuk)
        order2 = self._buat_pesanan_uji(waktu_diterima=waktu_masuk)

        self.assertEqual(order1.x_id_admin, self.user_admin)
        self.assertEqual(order1.warehouse_id, self.cabang_a)
        self.assertEqual(order1.x_tahap, "diterima")
        self.assertEqual(order1.x_status_bayar, "belum_lunas")
        self.assertEqual(order1.x_waktu_diterima, waktu_masuk)
        self.assertTrue(order1.x_token_portal)
        self.assertNotEqual(order1.x_token_portal, order2.x_token_portal)
        self.assertIn(order1.x_token_portal, order1.x_url_portal)

        # Riwayat tahap awal tercatat otomatis
        self.assertEqual(len(order1.x_riwayat_status_ids), 1)
        self.assertEqual(order1.x_riwayat_status_ids[0].x_tahap, "diterima")
        self.assertEqual(order1.x_riwayat_status_ids[0].x_id_karyawan, self.karyawan_admin)

        # Tambah layanan oleh Staf Operasional (kg + pcs) dan cek total & estimasi selesai
        line_model_staf = self.env["sale.order.line"].with_user(self.user_staf)
        line_kilat = line_model_staf.tambahItem(order1, self.layanan_kilat, qty=2.0)
        line_reguler = line_model_staf.tambahItem(order1, self.layanan_reguler, qty=3.5)
        line_pcs = line_model_staf.tambahItem(order1, self.layanan_setrika, qty=4.0)

        # Ubah berat sebagai Staf Operasional (verifikasi ACL write pada sale.order.line)
        line_reguler.write({"product_uom_qty": 4.0})
        self.assertAlmostEqual(line_kilat.hitungSubtotal(), 36000.0)
        self.assertAlmostEqual(line_reguler.hitungSubtotal(), 28000.0)
        self.assertAlmostEqual(line_pcs.hitungSubtotal(), 20000.0)
        self.assertAlmostEqual(order1.with_user(self.user_staf).hitungTagihan(), 84000.0)
        self.assertEqual(
            order1.x_perkiraan_selesai,
            waktu_masuk + timedelta(hours=48),
        )

        # Kuantitas negatif ditolak
        with self.assertRaises(ValidationError):
            line_reguler.write({"product_uom_qty": -1.0})

    def test_02_nota_digital_pdf_dan_konten_fr07(self):
        waktu_masuk = datetime(2026, 11, 15, 10, 0, 0)
        order = self._buat_pesanan_uji(waktu_diterima=waktu_masuk)
        line_model = self.env["sale.order.line"].with_user(self.user_admin)
        line_model.tambahItem(order, self.layanan_reguler, qty=3.0)
        line_model.tambahItem(order, self.layanan_setrika, qty=2.0)

        action = order.terbitkanNota()
        self.assertEqual(action["type"], "ir.actions.report")
        self.assertEqual(action["report_name"], "cloudlaundry.report_order_receipt")

        report_model = self.env["ir.actions.report"]
        html_bytes, _ = report_model._render_qweb_html(
            "cloudlaundry.report_order_receipt", [order.id]
        )
        html_text = html_bytes.decode("utf-8")
        self.assertIn(order.name, html_text)
        self.assertIn(self.pelanggan.name, html_text)
        self.assertIn(self.cabang_a.name, html_text)
        self.assertIn("Pickup", html_text)
        self.assertIn("Cuci Reguler Uji Kg", html_text)
        self.assertIn("kg", html_text)
        self.assertIn("Setrika Uji Pcs", html_text)
        self.assertIn("pcs", html_text)
        self.assertIn("Belum Lunas", html_text)
        self.assertIn(order.x_url_portal, html_text)

        pdf_bytes, report_type = report_model.with_context(
            force_report_rendering=True
        )._render_qweb_pdf("cloudlaundry.report_order_receipt", [order.id])
        self.assertEqual(report_type, "pdf")
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

        # Pastikan tree & form view P-01/P-02 dapat dimuat oleh Admin & Staf tanpa error
        tree_view_id = self.env.ref("cloudlaundry.view_cloudlaundry_order_tree").id
        for user in (self.user_admin, self.user_staf):
            views_data = self.env["sale.order"].with_user(user).get_views(
                [(tree_view_id, "tree"), (False, "form")]
            )
            self.assertIn("tree", views_data["views"])
            self.assertIn("form", views_data["views"])

    def test_03_foto_barang_unggah_tampil_dan_validasi_format(self):
        order = self._buat_pesanan_uji()
        foto_staf = self.env["ir.attachment"].with_user(self.user_staf)

        att_png = foto_staf.unggahFoto(order, "baju_masuk.png", PNG_1X1_B64)
        att_png_multiline = foto_staf.unggahFoto(
            order,
            "baju_multiline.png",
            PNG_1X1_B64[:20] + "\n" + PNG_1X1_B64[20:],
        )
        att_jpg = foto_staf.unggahFoto(order, "jaket_masuk.jpg", JPEG_BYTES_B64)
        att_webp = self.env["ir.attachment"].with_user(self.user_admin).unggahFoto(
            order, "selimut.webp", WEBP_BYTES_B64
        )

        self.assertEqual(att_png.x_id_pesanan, order)
        self.assertEqual(att_png.res_model, "sale.order")
        self.assertEqual(att_png.res_id, order.id)
        self.assertEqual(att_png.create_uid, self.user_staf)
        self.assertTrue(att_png.create_date)
        self.assertTrue(att_png.x_foto_preview)
        self.assertTrue(att_png_multiline.x_foto_preview)
        self.assertTrue(att_jpg.x_foto_preview)
        self.assertTrue(att_webp.x_foto_preview)

        # Kepala Store / modul komplain dapat membaca via relasi x_foto_barang_ids
        order_kepala = order.with_user(self.user_kepala)
        self.assertEqual(len(order_kepala.x_foto_barang_ids), 4)
        self.assertEqual(len(foto_staf.tampilkanFoto(order)), 4)

        # Berkas .txt ditolak
        with self.assertRaises(ValidationError):
            foto_staf.unggahFoto(order, "catatan.txt", TEXT_BYTES_B64)

        # Berkas non-gambar memakai ekstensi .jpg tetap ditolak (cek header byte)
        with self.assertRaises(ValidationError):
            foto_staf.unggahFoto(order, "palsu.jpg", TEXT_BYTES_B64)

        # Gambar valid memakai ekstensi .txt ditolak
        with self.assertRaises(ValidationError):
            foto_staf.unggahFoto(order, "salah_ekstensi.txt", PNG_1X1_B64)

        # Attachment Odoo biasa tanpa x_id_pesanan tidak terblokir
        normal_att = self.env["ir.attachment"].create(
            {"name": "dokumen_biasa.txt", "datas": TEXT_BYTES_B64, "type": "binary"}
        )
        self.assertFalse(normal_att.x_id_pesanan)

    def test_04_state_machine_tahapan_disumbangkan_dan_cuci_ulang(self):
        order = self._buat_pesanan_uji()
        order_staf = order.with_user(self.user_staf)

        # Tolak lompat tahap dan mundur tahap
        with self.assertRaises(ValidationError):
            order_staf.perbaruiTahap("dikemas")
        with self.assertRaises(ValidationError):
            order_staf.write({"x_tahap": "disetrika"})
        with self.assertRaises(ValidationError):
            order_staf.write({"x_tahap": "disumbangkan"})

        expected_stages = [
            "dicuci",
            "dikeringkan",
            "disetrika",
            "dikemas",
            "siap_antar",
            "selesai",
        ]
        for stage in expected_stages:
            order_staf.action_tahap_berikutnya()
            self.assertEqual(order_staf.x_tahap, stage)

        # Tahap akhir tidak bisa maju lagi atau langsung ke tahap lain
        with self.assertRaises(ValidationError):
            order_staf.action_tahap_berikutnya()
        with self.assertRaises(ValidationError):
            order_staf.write({"x_tahap": "dicuci"})
        with self.assertRaises(ValidationError):
            order_staf.action_tandai_disumbangkan()

        # Cuci ulang resmi (P5 / F-11) dari selesai -> dicuci
        order.with_user(self.user_kepala).action_cuci_ulang()
        self.assertEqual(order.x_tahap, "dicuci")

        # Setelah cuci ulang dapat berlanjut normal
        order_staf.action_tahap_berikutnya()
        self.assertEqual(order.x_tahap, "dikeringkan")

        # Cek riwayat status berurutan (1 diterima + 6 + 1 dicuci + 1 dikeringkan = 9)
        riwayat = self.env["cloudlaundry.riwayat_status"].riwayatPesanan(order)
        self.assertEqual(
            riwayat.mapped("x_tahap"),
            [
                "diterima",
                "dicuci",
                "dikeringkan",
                "disetrika",
                "dikemas",
                "siap_antar",
                "selesai",
                "dicuci",
                "dikeringkan",
            ],
        )

        # Pesanan kedua untuk uji Disumbangkan dari siap_antar
        order_donasi = self._buat_pesanan_uji()
        with self.assertRaises(ValidationError):
            order_donasi.action_tandai_disumbangkan()
        for _step in range(5):
            order_donasi.with_user(self.user_staf).action_tahap_berikutnya()
        self.assertEqual(order_donasi.x_tahap, "siap_antar")

        order_donasi.with_user(self.user_kepala).action_tandai_disumbangkan()
        self.assertEqual(order_donasi.x_tahap, "disumbangkan")
        with self.assertRaises(ValidationError):
            order_donasi.action_tahap_berikutnya()
        with self.assertRaises(ValidationError):
            order_donasi.action_cuci_ulang()

        riwayat_donasi = self.env["cloudlaundry.riwayat_status"].riwayatPesanan(
            order_donasi
        )
        self.assertEqual(riwayat_donasi[-1].x_tahap, "disumbangkan")

    def _build_form_spec(self, model_name, element):
        model = self.env[model_name]
        spec = {}
        for child in element:
            if child.tag == "field":
                fname = child.attrib.get("name")
                if fname not in model._fields:
                    continue
                fld = model._fields[fname]
                if fld.type == "many2one":
                    spec[fname] = {"fields": {"display_name": {}}}
                elif fld.type in ("one2many", "many2many"):
                    sub_el = child.find("tree") or child.find("form")
                    if sub_el is not None:
                        spec[fname] = {
                            "fields": self._build_form_spec(fld.comodel_name, sub_el)
                        }
                    else:
                        spec[fname] = {"fields": {"display_name": {}}}
                else:
                    spec[fname] = {}
            else:
                sub_spec = self._build_form_spec(model_name, child)
                for key, val in sub_spec.items():
                    if key not in spec:
                        spec[key] = val
        return spec

    def test_05_web_save_form_admin_staf_dan_currency_rupiah(self):
        so_admin = self.env["sale.order"].with_user(self.user_admin)
        form_view = so_admin.get_view(view_type="form")
        full_spec = self._build_form_spec(
            "sale.order", ET.fromstring(form_view["arch"])
        )

        # Pastikan semua field relasional pada form termasuk dalam full_spec
        for field_name in (
            "sale_order_option_ids",
            "authorized_transaction_ids",
            "tag_ids",
            "order_line",
            "x_foto_barang_ids",
            "x_riwayat_status_ids",
        ):
            self.assertIn(field_name, full_spec)

        # Simulasi buka form baru (onchange) & simpan (web_save) sebagai Admin
        so_admin.onchange({}, [], full_spec)
        saved_admin = so_admin.web_save(
            {
                "partner_id": self.pelanggan.id,
                "x_tipe": "walk_in",
                "order_line": [
                    [
                        0,
                        "virtual_1",
                        {
                            "product_id": self.layanan_reguler.product_variant_id.id,
                            "product_uom_qty": 3.0,
                        },
                    ],
                    [
                        0,
                        "virtual_2",
                        {
                            "product_id": self.layanan_setrika.product_variant_id.id,
                            "product_uom_qty": 2.0,
                        },
                    ],
                ],
            },
            full_spec,
        )
        order = self.env["sale.order"].browse(saved_admin[0]["id"])
        self.assertEqual(len(order.order_line), 2)
        self.assertAlmostEqual(order.amount_total, 31000.0)

        # Simulasi baca & simpan (ubah qty + unggah foto) oleh Staf Operasional
        order_staf = order.with_user(self.user_staf)
        order_staf.web_read(full_spec)
        line_kg = order.order_line.filtered(
            lambda l: l.product_id == self.layanan_reguler.product_variant_id
        )
        saved_staf = order_staf.web_save(
            {
                "order_line": [[1, line_kg.id, {"product_uom_qty": 4.5}]],
                "x_foto_barang_ids": [
                    [
                        0,
                        "virtual_foto_1",
                        {"name": "foto_form.png", "datas": PNG_1X1_B64},
                    ]
                ],
            },
            full_spec,
        )
        self.assertEqual(saved_staf[0]["id"], order.id)
        self.assertAlmostEqual(order.amount_total, 41500.0)
        self.assertEqual(len(order.x_foto_barang_ids), 1)

        # Simulasi baca oleh Kepala Store
        order.with_user(self.user_kepala).web_read(full_spec)

        # Verifikasi mata uang Rupiah (IDR, Rp.)
        idr = self.env.ref("base.IDR")
        self.assertTrue(idr.active)
        self.assertEqual(idr.symbol, "Rp.")
        self.assertEqual(idr.full_name, "Rupiah")
        self.assertEqual(idr.currency_unit_label, "Rupiah")
        self.assertEqual(self.env.company.currency_id, idr)
        self.assertEqual(order.currency_id, idr)

        html_bytes, _ = self.env["ir.actions.report"]._render_qweb_html(
            "cloudlaundry.report_order_receipt", [order.id]
        )
        self.assertIn("Rp.", html_bytes.decode("utf-8"))

    def test_06_onchange_partner_pertahankan_cabang_dan_simpan_draf(self):
        self.assertEqual(self.user_admin._get_default_warehouse_id(), self.cabang_a)

        so_admin = self.env["sale.order"].with_user(self.user_admin)
        form_view = so_admin.get_view(view_type="form")
        full_spec = self._build_form_spec(
            "sale.order", ET.fromstring(form_view["arch"])
        )

        init_res = so_admin.onchange({}, [], full_spec)
        form_vals = {}
        for key, val in init_res.get("value", {}).items():
            if isinstance(val, dict) and "id" in val:
                form_vals[key] = val["id"]
            elif val is not None:
                form_vals[key] = val
        self.assertEqual(form_vals.get("warehouse_id"), self.cabang_a.id)

        form_vals["partner_id"] = self.pelanggan.id
        partner_res = so_admin.onchange(form_vals, ["partner_id"], full_spec)
        changed_warehouse = partner_res.get("value", {}).get("warehouse_id")
        if changed_warehouse is not None:
            warehouse_id = (
                changed_warehouse["id"]
                if isinstance(changed_warehouse, dict)
                else changed_warehouse
            )
            self.assertEqual(warehouse_id, self.cabang_a.id)
            form_vals["warehouse_id"] = warehouse_id

        saved = so_admin.web_save(
            {
                "partner_id": self.pelanggan.id,
                "warehouse_id": form_vals["warehouse_id"],
                "x_tipe": "walk_in",
                "order_line": [
                    [
                        0,
                        "virtual_1",
                        {
                            "product_id": self.layanan_reguler.product_variant_id.id,
                            "product_uom_qty": 2.0,
                        },
                    ],
                ],
            },
            full_spec,
        )
        order = self.env["sale.order"].browse(saved[0]["id"])
        self.assertEqual(order.warehouse_id, self.cabang_a)
        self.assertEqual(len(order.order_line), 1)


@tagged("post_install", "-at_install")
class TestPortalStatusP2(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.group_user = cls.env.ref("base.group_user")
        cls.cabang = cls.env["stock.warehouse"].create(
            {
                "name": "Cabang Portal Ciumbuleuit",
                "code": "PCBL",
                "x_alamat": "Jl. Ciumbuleuit Portal",
            }
        )
        cls.pelanggan = cls.env["res.partner"].create(
            {
                "name": "Pelanggan Rahasia Portal",
                "customer_rank": 1,
                "x_no_whatsapp": "089977665544",
                "x_alamat_jemput": "Jl. Rahasia Portal No. 7",
                "phone": "089977665544",
                "email": "rahasia.portal@example.com",
            }
        )
        uom_kg = cls.env.ref("uom.product_uom_kgm")
        cls.layanan = cls.env["product.template"].create(
            {
                "name": "Cuci Portal Uji",
                "detailed_type": "service",
                "uom_id": uom_kg.id,
                "uom_po_id": uom_kg.id,
                "list_price": 7000.0,
                "taxes_id": [(5, 0, 0)],
                "x_jenis_layanan": "reguler",
                "x_satuan_harga": "kg",
                "x_durasi_jam": 48.0,
            }
        )
        cls.karyawan_staf = cls.env["hr.employee"].create(
            {"name": "Staf Portal P2", "x_id_cabang": cls.cabang.id}
        )
        cls.user_staf = cls.env["res.users"].create(
            {
                "name": "Staf Portal Uji",
                "login": "p2_staf_portal",
                "x_peran": "staf_operasional",
                "x_id_karyawan": cls.karyawan_staf.id,
                "groups_id": [(6, 0, [cls.group_user.id])],
            }
        )
        cls.karyawan_staf.user_id = cls.user_staf

    def test_01_portal_status_publik_tanpa_pii_dan_404(self):
        order = self.env["sale.order"].create(
            {
                "partner_id": self.pelanggan.id,
                "warehouse_id": self.cabang.id,
                "x_tipe": "walk_in",
                "x_waktu_diterima": datetime(2026, 11, 15, 8, 0, 0),
            }
        )
        self.env["sale.order.line"].tambahItem(order, self.layanan, qty=4.0)
        self.env["ir.attachment"].unggahFoto(order, "foto_rahasia.png", PNG_1X1_B64)

        resp = self.url_open(f"/cloudlaundry/status/{order.x_token_portal}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(order.name, resp.text)
        self.assertIn(self.cabang.name, resp.text)
        self.assertIn("Diterima", resp.text)

        # Pastikan nol PII pada HTML publik
        for secret in (
            "Pelanggan Rahasia Portal",
            "089977665544",
            "Jl. Rahasia Portal",
            "rahasia.portal@example.com",
            "foto_rahasia.png",
            "28.000",
            "28,000",
            "28000",
        ):
            self.assertNotIn(secret, resp.text)

        # Perbarui tahap dan verifikasi portal langsung menampilkan tahap terbaru
        order.with_user(self.user_staf).action_tahap_berikutnya()
        resp_updated = self.url_open(f"/cloudlaundry/status/{order.x_token_portal}")
        self.assertEqual(resp_updated.status_code, 200)
        self.assertIn("Dicuci", resp_updated.text)

        # Token tidak valid mengembalikan 404 ramah
        resp_404 = self.url_open("/cloudlaundry/status/token-tidak-valid-999")
        self.assertEqual(resp_404.status_code, 404)
        self.assertIn("Pesanan Tidak Ditemukan", resp_404.text)

    def test_02_portal_status_disumbangkan(self):
        order = self.env["sale.order"].create(
            {
                "partner_id": self.pelanggan.id,
                "warehouse_id": self.cabang.id,
                "x_tipe": "walk_in",
            }
        )
        for _step in range(5):
            order.with_user(self.user_staf).action_tahap_berikutnya()
        order.action_tandai_disumbangkan()

        resp = self.url_open(f"/cloudlaundry/status/{order.x_token_portal}")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Disumbangkan", resp.text)
        self.assertNotIn("Pelanggan Rahasia Portal", resp.text)
