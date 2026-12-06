from odoo import SUPERUSER_ID, _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_is_zero

from .master_data import hari_ini_lokal


class Bahan(models.Model):
    _inherit = "product.template"

    x_kritis = fields.Boolean(string="Bahan Kritis")
    x_stok_minimum = fields.Float(string="Stok Minimum")
    x_stok_cabang_ids = fields.One2many(
        "cloudlaundry.stok_cabang",
        "x_id_template",
        string="Saldo per Cabang",
        readonly=True,
    )

    def tambahBahan(self):
        pass

    @api.constrains("x_stok_minimum")
    def _check_stok_minimum(self):
        for bahan in self:
            if bahan.x_stok_minimum < 0:
                raise ValidationError(_("Stok minimum tidak boleh negatif."))

    def aturStokMinimum(self, nilai):
        self.write({"x_stok_minimum": nilai})
        return True


class StokCabang(models.Model):
    _inherit = "stock.quant"

    # Cabang diturunkan dari lokasi stok, jadi saldo selalu terhitung per cabang.
    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        related="location_id.warehouse_id",
        readonly=True,
    )

    @api.model
    def saldoCabang(self, produk, cabang):
        # Saldo = jumlah stok di lokasi stok cabang beserta turunannya.
        quants = self.sudo().search(
            [
                ("product_id", "=", produk.id),
                ("location_id", "child_of", cabang.lot_stock_id.id),
            ]
        )
        return sum(quants.mapped("quantity"))

    @api.model
    def _is_inventory_mode(self):
        # Penyesuaian dari layar CloudLaundry berjalan untuk Kepala Store dan
        # Finance yang bukan anggota grup Inventory Odoo. Penanda konteks ini
        # hanya dipasang oleh perbaruiSaldo().
        if self.env.context.get("cloudlaundry_hitung_fisik"):
            return bool(self.env.context.get("inventory_mode"))
        return super()._is_inventory_mode()

    @api.model
    def perbaruiSaldo(self, produk, cabang, stok_fisik):
        # Menyamakan saldo cabang dengan hasil hitung fisik lewat penyesuaian
        # inventori Odoo, sehingga saldo berubah dan gerakan stok tercatat.
        Gerakan = self.env["stock.move"].sudo()
        batas = Gerakan.search([], order="id desc", limit=1).id or 0
        quant = (
            self.sudo()
            .with_context(inventory_mode=True, cloudlaundry_hitung_fisik=True)
            .create(
                {
                    "product_id": produk.id,
                    "location_id": cabang.lot_stock_id.id,
                    "inventory_quantity": stok_fisik,
                }
            )
        )
        quant.with_user(SUPERUSER_ID)._apply_inventory()
        gerakan = Gerakan.search(
            [
                ("id", ">", batas),
                ("is_inventory", "=", True),
                ("product_id", "=", produk.id),
            ]
        )
        if not gerakan:
            raise UserError(
                _(
                    "Penyesuaian stok %(bahan)s di %(cabang)s gagal dicatat.",
                    bahan=produk.display_name,
                    cabang=cabang.name,
                )
            )
        return gerakan

    @api.model
    def cekStokMinimum(self, cabang=None):
        # Bahan yang saldonya di bawah stok minimum, per cabang. Baris stok
        # dibaca dari SQL view, jadi perubahan yang belum ditulis dipaksa dulu.
        self.env.flush_all()
        domain = [("x_di_bawah_minimum", "=", True)]
        if cabang:
            domain.append(("x_id_cabang", "=", cabang.id))
        return self.env["cloudlaundry.stok_cabang"].search(domain)


class PenyesuaianStok(models.Model):
    _inherit = "stock.move"

    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang")
    x_id_pemeriksa = fields.Many2one("hr.employee", string="Pemeriksa")
    x_jenis_penyesuaian = fields.Selection(
        [("mingguan", "Mingguan"), ("bulanan", "Bulanan")],
        string="Jenis Penyesuaian",
    )
    x_stok_sistem = fields.Float(string="Stok Sistem")
    x_stok_fisik = fields.Float(string="Stok Fisik")
    x_selisih = fields.Float(string="Selisih")
    x_tanggal_penyesuaian = fields.Date(string="Tanggal Penyesuaian")

    @api.model
    def _cek_hak_catat(self, cabang):
        # Finance dan administrator sistem boleh semua cabang; Kepala Store
        # hanya cabangnya sendiri; peran lain tidak boleh menyesuaikan stok.
        if self.env.su:
            return
        user = self.env.user
        if user.has_group("cloudlaundry.group_cloudlaundry_finance") or user.has_group(
            "cloudlaundry.group_cloudlaundry_admin_sistem"
        ) or user.has_group("base.group_system"):
            return
        if user.has_group("cloudlaundry.group_cloudlaundry_kepala_store"):
            karyawan = (
                self.env["hr.employee"]
                .sudo()
                .search([("user_id", "=", user.id)], limit=1)
            )
            if karyawan.x_id_cabang == cabang:
                return
            raise AccessError(
                _("Kepala Store hanya dapat mencatat hitung fisik untuk cabangnya sendiri.")
            )
        raise AccessError(_("Anda tidak berwenang mencatat hitung fisik stok."))

    @api.model
    def catatHitungFisik(
        self, cabang, produk, stok_fisik, jenis, pemeriksa=None, tanggal=None
    ):
        # Mengembalikan gerakan stok penyesuaian; kosong bila stok fisik sama
        # dengan stok sistem (tidak ada yang perlu disesuaikan).
        self._cek_hak_catat(cabang)
        if jenis not in ("mingguan", "bulanan"):
            raise UserError(_("Jenis penyesuaian harus mingguan atau bulanan."))
        if stok_fisik < 0:
            raise ValidationError(_("Stok fisik tidak boleh negatif."))
        sistem = self.env["stock.quant"].saldoCabang(produk, cabang)
        selisih = self.hitungSelisih(sistem, stok_fisik)
        if float_is_zero(selisih, precision_rounding=produk.uom_id.rounding):
            return self.browse()
        gerakan = self.env["stock.quant"].perbaruiSaldo(produk, cabang, stok_fisik)
        gerakan.write(
            {
                "x_id_cabang": cabang.id,
                "x_id_pemeriksa": pemeriksa.id if pemeriksa else False,
                "x_jenis_penyesuaian": jenis,
                "x_stok_sistem": sistem,
                "x_stok_fisik": stok_fisik,
                "x_selisih": selisih,
                "x_tanggal_penyesuaian": tanggal or hari_ini_lokal(self.env),
            }
        )
        return gerakan

    @api.model
    def muatHitungFisikDemo(self, baris):
        # Memuat data demo hitung fisik. Hanya berjalan sekali, jadi upgrade
        # modul tidak menumpuk penyesuaian ganda.
        if self.sudo().search_count([("x_jenis_penyesuaian", "!=", False)]):
            return False
        for xml_bahan, xml_cabang, xml_pemeriksa, jenis, stok_fisik in baris:
            self.catatHitungFisik(
                self.env.ref(xml_cabang),
                self.env.ref(xml_bahan).product_variant_id,
                stok_fisik,
                jenis,
                self.env.ref(xml_pemeriksa),
            )
        return True

    @api.model
    def hitungSelisih(self, stok_sistem, stok_fisik):
        # Positif = fisik lebih banyak dari sistem, negatif = fisik kurang.
        return round(stok_fisik - stok_sistem, 6)


class HitungFisik(models.TransientModel):
    # Layar pencatatan hitung fisik mingguan/bulanan per cabang (L-10).
    _name = "cloudlaundry.hitung_fisik"
    _description = "Hitung Fisik Stok Bahan"

    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        required=True,
        default=lambda self: self._default_cabang(),
    )
    x_jenis = fields.Selection(
        [("mingguan", "Mingguan"), ("bulanan", "Bulanan")],
        string="Jenis Penyesuaian",
        required=True,
        default="mingguan",
    )
    x_tanggal = fields.Date(
        string="Tanggal Hitung",
        required=True,
        default=lambda self: hari_ini_lokal(self.env),
    )
    x_id_pemeriksa = fields.Many2one(
        "hr.employee",
        string="Pemeriksa",
        default=lambda self: self._default_karyawan(),
    )
    x_baris_ids = fields.One2many(
        "cloudlaundry.hitung_fisik.baris", "x_id_hitung", string="Bahan"
    )

    def _default_karyawan(self):
        return (
            self.env["hr.employee"]
            .sudo()
            .search([("user_id", "=", self.env.uid)], limit=1)
        )

    def _default_cabang(self):
        return self._default_karyawan().x_id_cabang

    @api.model
    def _baris_awal(self, cabang):
        # Satu baris per bahan; stok fisik diisi sama dengan stok sistem, jadi
        # pemeriksa hanya mengubah bahan yang jumlahnya berbeda.
        perintah = [(5, 0, 0)]
        if not cabang:
            return perintah
        Quant = self.env["stock.quant"]
        bahan = self.env["product.product"].search(
            [("detailed_type", "=", "product")]
        )
        for produk in bahan:
            perintah.append(
                (
                    0,
                    0,
                    {
                        "x_id_bahan": produk.id,
                        "x_stok_fisik": Quant.saldoCabang(produk, cabang),
                    },
                )
            )
        return perintah

    @api.model
    def default_get(self, fields_list):
        nilai = super().default_get(fields_list)
        if "x_baris_ids" in fields_list and nilai.get("x_id_cabang"):
            cabang = self.env["stock.warehouse"].browse(nilai["x_id_cabang"])
            nilai["x_baris_ids"] = self._baris_awal(cabang)
        return nilai

    @api.onchange("x_id_cabang")
    def _onchange_x_id_cabang(self):
        self.x_baris_ids = self._baris_awal(self.x_id_cabang)

    def action_catat(self):
        self.ensure_one()
        if not self.x_baris_ids:
            raise UserError(_("Tidak ada bahan yang dihitung."))
        Gerakan = self.env["stock.move"]
        dicatat = Gerakan
        for baris in self.x_baris_ids:
            dicatat |= Gerakan.catatHitungFisik(
                self.x_id_cabang,
                baris.x_id_bahan,
                baris.x_stok_fisik,
                self.x_jenis,
                self.x_id_pemeriksa,
                self.x_tanggal,
            )
        if not dicatat:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Hitung fisik"),
                    "message": _(
                        "Stok fisik sama dengan stok sistem untuk semua bahan, "
                        "tidak ada penyesuaian."
                    ),
                    "type": "info",
                    "next": {"type": "ir.actions.act_window_close"},
                },
            }
        return {
            "type": "ir.actions.act_window",
            "name": _("Penyesuaian Stok"),
            "res_model": "stock.move",
            "view_mode": "tree,form",
            "views": [
                (self.env.ref("cloudlaundry.view_cloudlaundry_stock_adjustment_tree").id, "tree"),
                (False, "form"),
            ],
            "domain": [("id", "in", dicatat.ids)],
        }


class HitungFisikBaris(models.TransientModel):
    _name = "cloudlaundry.hitung_fisik.baris"
    _description = "Baris Hitung Fisik Stok Bahan"

    x_id_hitung = fields.Many2one(
        "cloudlaundry.hitung_fisik", required=True, ondelete="cascade"
    )
    x_id_cabang = fields.Many2one(related="x_id_hitung.x_id_cabang")
    x_id_bahan = fields.Many2one(
        "product.product",
        string="Bahan",
        required=True,
        domain=[("detailed_type", "=", "product")],
    )
    x_id_satuan = fields.Many2one(related="x_id_bahan.uom_id", string="Satuan")
    x_stok_sistem = fields.Float(
        string="Stok Sistem", compute="_compute_x_stok_sistem"
    )
    x_stok_fisik = fields.Float(string="Stok Fisik")
    x_selisih = fields.Float(string="Selisih", compute="_compute_x_selisih")

    @api.depends("x_id_hitung.x_id_cabang", "x_id_bahan")
    def _compute_x_stok_sistem(self):
        Quant = self.env["stock.quant"]
        for baris in self:
            if baris.x_id_cabang and baris.x_id_bahan:
                baris.x_stok_sistem = Quant.saldoCabang(
                    baris.x_id_bahan, baris.x_id_cabang
                )
            else:
                baris.x_stok_sistem = 0.0

    @api.depends("x_stok_sistem", "x_stok_fisik")
    def _compute_x_selisih(self):
        Gerakan = self.env["stock.move"]
        for baris in self:
            baris.x_selisih = Gerakan.hitungSelisih(
                baris.x_stok_sistem, baris.x_stok_fisik
            )

    @api.constrains("x_stok_fisik")
    def _check_stok_fisik(self):
        for baris in self:
            if baris.x_stok_fisik < 0:
                raise ValidationError(_("Stok fisik tidak boleh negatif."))


class StokBahanCabang(models.Model):
    # Satu baris per bahan per cabang (FR-16). Baris tetap ada walau bahan
    # belum punya saldo di cabang itu, jadi stok kosong tidak hilang dari daftar.
    _name = "cloudlaundry.stok_cabang"
    _description = "Stok Bahan per Cabang"
    _auto = False
    _order = "x_id_cabang, x_id_bahan"

    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang", readonly=True)
    x_id_bahan = fields.Many2one("product.product", string="Bahan", readonly=True)
    x_id_template = fields.Many2one(
        "product.template", string="Template Bahan", readonly=True
    )
    x_id_satuan = fields.Many2one("uom.uom", string="Satuan", readonly=True)
    x_kritis = fields.Boolean(string="Bahan Kritis", readonly=True)
    x_saldo = fields.Float(string="Stok Sistem", readonly=True)
    x_stok_minimum = fields.Float(string="Stok Minimum", readonly=True)
    x_di_bawah_minimum = fields.Boolean(string="Di Bawah Minimum", readonly=True)
    x_kekurangan = fields.Float(string="Kekurangan", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                SELECT
                    ROW_NUMBER() OVER (ORDER BY w.id, pp.id) AS id,
                    w.id AS x_id_cabang,
                    pp.id AS x_id_bahan,
                    pt.id AS x_id_template,
                    pt.uom_id AS x_id_satuan,
                    COALESCE(pt.x_kritis, FALSE) AS x_kritis,
                    COALESCE(SUM(q.quantity), 0) AS x_saldo,
                    COALESCE(pt.x_stok_minimum, 0) AS x_stok_minimum,
                    COALESCE(SUM(q.quantity), 0) < COALESCE(pt.x_stok_minimum, 0)
                        AS x_di_bawah_minimum,
                    GREATEST(
                        COALESCE(pt.x_stok_minimum, 0) - COALESCE(SUM(q.quantity), 0),
                        0
                    ) AS x_kekurangan
                FROM stock_warehouse w
                CROSS JOIN product_product pp
                JOIN product_template pt ON pt.id = pp.product_tmpl_id
                JOIN stock_location ls ON ls.id = w.lot_stock_id
                LEFT JOIN stock_location l
                    ON l.parent_path LIKE ls.parent_path || '%'
                LEFT JOIN stock_quant q
                    ON q.location_id = l.id AND q.product_id = pp.id
                WHERE pt.detailed_type = 'product'
                    AND pp.active AND pt.active AND w.active
                GROUP BY w.id, pp.id, pt.id
            )
            """
        )