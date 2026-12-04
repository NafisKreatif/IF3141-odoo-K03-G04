from odoo import api, fields, models, tools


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

    def hitungSelisih(self):
        pass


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
