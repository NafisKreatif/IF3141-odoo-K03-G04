from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError, ValidationError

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

    def aturStokMinimum(self):
        pass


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

    def perbaruiSaldo(self):
        pass

    def cekStokMinimum(self):
        pass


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

    def catatHitungFisik(self):
        pass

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
                    COALESCE(pt.x_stok_minimum, 0) AS x_stok_minimum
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
