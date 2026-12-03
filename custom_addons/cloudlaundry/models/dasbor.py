from odoo import api, fields, models, tools

from .master_data import ZONA_WAKTU_DEFAULT

# Field persentase -> (pembilang, penyebut). Persentase gabungan beberapa baris
# tidak boleh dijumlah atau dirata-rata, tetapi dihitung ulang dari totalnya.
RASIO_KPI = {
    "x_persen_tepat_janji": ("x_pesanan_tepat_janji", "x_pesanan_dinilai"),
    "x_persen_antar_tepat_waktu": ("x_antar_tepat_waktu", "x_antar_selesai"),
    "x_persen_kurir_internal": ("x_pengantaran_kurir_internal", "x_jumlah_pengantaran"),
}


class KpiBulanan(models.Model):
    # Dasbor KPI (FR-15, FR-20): satu baris per bulan per cabang, dihitung dari
    # pesanan, riwayat tahap, pengantaran, dan kasus komplain.
    _name = "cloudlaundry.kpi_bulanan"
    _description = "KPI Bulanan CloudLaundry"
    _auto = False
    _order = "x_bulan desc, x_id_cabang"

    x_bulan = fields.Date(string="Bulan", readonly=True)
    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang", readonly=True)
    x_omzet = fields.Float(string="Omzet (Rp)", readonly=True)
    x_jumlah_pesanan = fields.Integer(string="Jumlah Pesanan", readonly=True)
    x_volume_kg = fields.Float(string="Volume Kiloan (Kg)", readonly=True)
    x_pesanan_dinilai = fields.Integer(string="Pesanan Siap (Ada Janji)", readonly=True)
    x_pesanan_tepat_janji = fields.Integer(string="Pesanan Tepat Janji", readonly=True)
    x_persen_tepat_janji = fields.Float(
        string="% Tepat Janji", readonly=True, group_operator="avg"
    )
    x_antar_selesai = fields.Integer(string="Antar Diterima", readonly=True)
    x_antar_tepat_waktu = fields.Integer(string="Antar Tepat Waktu", readonly=True)
    x_persen_antar_tepat_waktu = fields.Float(
        string="% Antar Tepat Waktu", readonly=True, group_operator="avg"
    )
    x_jumlah_pengantaran = fields.Integer(string="Jemput dan Antar", readonly=True)
    x_pengantaran_kurir_internal = fields.Integer(
        string="Oleh Kurir Internal", readonly=True
    )
    x_persen_kurir_internal = fields.Float(
        string="% Kurir Internal", readonly=True, group_operator="avg"
    )
    x_jumlah_komplain = fields.Integer(string="Jumlah Komplain", readonly=True)
    x_jumlah_cuci_ulang = fields.Integer(string="Cuci Ulang", readonly=True)
    x_komplain_terlambat = fields.Integer(string="Komplain Terlambat", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                WITH sumber AS (
                    -- Pesanan: omzet, volume kiloan, dan ketepatan janji.
                    -- Waktu siap = pertama kali pesanan tercatat Siap Antar/Selesai.
                    SELECT
                        DATE_TRUNC('month', COALESCE(so.x_waktu_diterima, so.date_order)
                            AT TIME ZONE 'UTC' AT TIME ZONE %(zona)s)::date AS bulan,
                        so.warehouse_id AS cabang_id,
                        so.amount_total AS omzet,
                        1 AS pesanan,
                        COALESCE(kg.volume, 0) AS volume_kg,
                        CASE WHEN siap.waktu IS NOT NULL
                              AND so.x_perkiraan_selesai IS NOT NULL
                             THEN 1 ELSE 0 END AS pesanan_dinilai,
                        CASE WHEN siap.waktu <= so.x_perkiraan_selesai
                             THEN 1 ELSE 0 END AS pesanan_tepat_janji,
                        0 AS antar_selesai,
                        0 AS antar_tepat_waktu,
                        0 AS pengantaran,
                        0 AS kurir_internal,
                        0 AS komplain,
                        0 AS cuci_ulang,
                        0 AS komplain_terlambat
                    FROM sale_order so
                    LEFT JOIN LATERAL (
                        SELECT SUM(l.product_uom_qty) AS volume
                        FROM sale_order_line l
                        JOIN product_product pp ON pp.id = l.product_id
                        JOIN product_template pt ON pt.id = pp.product_tmpl_id
                        WHERE l.order_id = so.id AND pt.x_satuan_harga = 'kg'
                    ) kg ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT MIN(r.x_waktu) AS waktu
                        FROM cloudlaundry_riwayat_status r
                        WHERE r.x_id_pesanan = so.id
                          AND r.x_tahap IN ('siap_antar', 'selesai')
                    ) siap ON TRUE
                    WHERE so.state != 'cancel'

                    UNION ALL

                    -- Jemput dan antar: ketepatan antar dan porsi kurir internal.
                    -- Tanpa kurir internal berarti memakai kurir pihak ketiga.
                    SELECT
                        DATE_TRUNC('month', p.x_jadwal
                            AT TIME ZONE 'UTC' AT TIME ZONE %(zona)s)::date,
                        so.warehouse_id,
                        0, 0, 0, 0, 0,
                        CASE WHEN p.x_jenis = 'antar' AND p.x_status = 'diterima'
                             THEN 1 ELSE 0 END,
                        CASE WHEN p.x_jenis = 'antar' AND p.x_status = 'diterima'
                              AND p.x_waktu_update <= p.x_jadwal
                             THEN 1 ELSE 0 END,
                        1,
                        CASE WHEN p.x_id_kurir IS NOT NULL THEN 1 ELSE 0 END,
                        0, 0, 0
                    FROM cloudlaundry_pengantaran p
                    JOIN sale_order so ON so.id = p.x_id_pesanan
                    WHERE p.x_jadwal IS NOT NULL

                    UNION ALL

                    -- Kasus komplain, cuci ulang, dan yang terlambat ditangani.
                    SELECT
                        DATE_TRUNC('month', COALESCE(t.x_waktu_dicatat, t.create_date)
                            AT TIME ZONE 'UTC' AT TIME ZONE %(zona)s)::date,
                        COALESCE(t.x_id_cabang, so.warehouse_id),
                        0, 0, 0, 0, 0, 0, 0, 0, 0,
                        1,
                        CASE WHEN t.x_pernah_cuci_ulang
                               OR t.x_status_komplain = 'cuci_ulang'
                             THEN 1 ELSE 0 END,
                        CASE WHEN t.x_terlambat THEN 1 ELSE 0 END
                    FROM project_task t
                    LEFT JOIN sale_order so ON so.id = t.x_id_pesanan
                    WHERE t.x_jenis_cloudlaundry = 'komplain' AND t.active
                )
                SELECT
                    ROW_NUMBER() OVER (ORDER BY bulan, cabang_id) AS id,
                    bulan AS x_bulan,
                    cabang_id AS x_id_cabang,
                    SUM(omzet) AS x_omzet,
                    SUM(pesanan) AS x_jumlah_pesanan,
                    SUM(volume_kg) AS x_volume_kg,
                    SUM(pesanan_dinilai) AS x_pesanan_dinilai,
                    SUM(pesanan_tepat_janji) AS x_pesanan_tepat_janji,
                    COALESCE(100.0 * SUM(pesanan_tepat_janji)
                        / NULLIF(SUM(pesanan_dinilai), 0), 0) AS x_persen_tepat_janji,
                    SUM(antar_selesai) AS x_antar_selesai,
                    SUM(antar_tepat_waktu) AS x_antar_tepat_waktu,
                    COALESCE(100.0 * SUM(antar_tepat_waktu)
                        / NULLIF(SUM(antar_selesai), 0), 0) AS x_persen_antar_tepat_waktu,
                    SUM(pengantaran) AS x_jumlah_pengantaran,
                    SUM(kurir_internal) AS x_pengantaran_kurir_internal,
                    COALESCE(100.0 * SUM(kurir_internal)
                        / NULLIF(SUM(pengantaran), 0), 0) AS x_persen_kurir_internal,
                    SUM(komplain) AS x_jumlah_komplain,
                    SUM(cuci_ulang) AS x_jumlah_cuci_ulang,
                    SUM(komplain_terlambat) AS x_komplain_terlambat
                FROM sumber
                GROUP BY bulan, cabang_id
            )
            """,
            {"zona": ZONA_WAKTU_DEFAULT},
        )

    @api.model
    def read_group(
        self, domain, fields, groupby, offset=0, limit=None, orderby=False, lazy=True
    ):
        # Pivot dan grafik memanggil read_group. Pastikan pembilang dan penyebut
        # ikut diambil, lalu hitung ulang persentase dari total per kelompok.
        diminta = {spec.split(":")[0] for spec in fields}
        tambahan = []
        for persen, pasangan in RASIO_KPI.items():
            if persen not in diminta:
                continue
            for nama in pasangan:
                if nama not in diminta:
                    tambahan.append(f"{nama}:sum")
                    diminta.add(nama)
        hasil = super().read_group(
            domain,
            list(fields) + tambahan,
            groupby,
            offset=offset,
            limit=limit,
            orderby=orderby,
            lazy=lazy,
        )
        for baris in hasil:
            for persen, (pembilang, penyebut) in RASIO_KPI.items():
                if persen in baris:
                    total = baris.get(penyebut) or 0
                    baris[persen] = (
                        100.0 * (baris.get(pembilang) or 0) / total if total else 0.0
                    )
        return hasil
