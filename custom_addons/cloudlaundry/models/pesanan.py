import base64
import logging
import math
import os
import secrets
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .master_data import hari_ini_lokal, rentang_hari_utc

_logger = logging.getLogger(__name__)

TAHAP_URUTAN = [
    "diterima",
    "dicuci",
    "dikeringkan",
    "disetrika",
    "dikemas",
    "siap_antar",
    "selesai",
]

TAHAP_SELECTION = [
    ("diterima", "Diterima"),
    ("dicuci", "Dicuci"),
    ("dikeringkan", "Dikeringkan"),
    ("disetrika", "Disetrika"),
    ("dikemas", "Dikemas"),
    ("siap_antar", "Siap Antar"),
    ("selesai", "Selesai"),
    ("disumbangkan", "Disumbangkan"),
]

TAHAP_NEXT = {
    TAHAP_URUTAN[idx]: TAHAP_URUTAN[idx + 1]
    for idx in range(len(TAHAP_URUTAN) - 1)
}
TAHAP_LABELS = dict(TAHAP_SELECTION)

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_IMAGE_MIMETYPES = {"image/jpeg", "image/png", "image/webp"}


def _detect_image_mimetype(raw_bytes):
    if not raw_bytes:
        return None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "image/webp"
    return None


class Pesanan(models.Model):
    _inherit = "sale.order"

    x_id_admin = fields.Many2one(
        "res.users",
        string="Admin Pencatat",
        default=lambda self: self.env.user,
    )
    x_tipe = fields.Selection(
        [("pickup", "Pickup"), ("walk_in", "Walk-in")],
        string="Tipe Pesanan",
        default="walk_in",
        required=True,
    )
    x_tahap = fields.Selection(
        TAHAP_SELECTION,
        string="Tahap Pesanan",
        default="diterima",
        required=True,
        tracking=True,
    )
    x_status_bayar = fields.Selection(
        [("belum_lunas", "Belum Lunas"), ("lunas", "Lunas")],
        string="Status Pembayaran",
        default="belum_lunas",
        required=True,
        tracking=True,
    )
    x_lama_tunggakan = fields.Char(
        string="Lama Tunggakan",
        compute="_compute_x_lama_tunggakan",
    )
    x_waktu_diterima = fields.Datetime(
        string="Waktu Diterima",
        default=fields.Datetime.now,
    )
    x_perkiraan_selesai = fields.Datetime(
        string="Perkiraan Selesai",
        compute="_compute_x_perkiraan_selesai",
        store=True,
        readonly=False,
    )
    x_token_portal = fields.Char(string="Token Portal", copy=False, index=True)
    x_url_portal = fields.Char(
        string="Tautan Portal Status",
        compute="_compute_x_url_portal",
    )
    x_foto_barang_ids = fields.One2many(
        "ir.attachment",
        "x_id_pesanan",
        string="Foto Barang",
    )
    x_riwayat_status_ids = fields.One2many(
        "cloudlaundry.riwayat_status",
        "x_id_pesanan",
        string="Riwayat Tahapan",
        readonly=True,
    )

    _sql_constraints = [
        (
            "x_pesanan_token_portal_uniq",
            "unique(x_token_portal)",
            "Token portal pesanan harus unik.",
        ),
    ]

    def _generate_portal_token(self, excluded_tokens=None):
        excluded = excluded_tokens or set()
        while True:
            token = secrets.token_urlsafe(24)
            if token in excluded:
                continue
            if not self.sudo().search_count([("x_token_portal", "=", token)]):
                return token

    def _get_current_karyawan(self):
        user = self.env.user.sudo()
        if user.x_id_karyawan:
            return user.x_id_karyawan
        return self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)

    def _format_portal_datetime(self, dt):
        if not dt:
            return False
        tz_name = self.company_id.partner_id.tz or "Asia/Jakarta"
        local_dt = fields.Datetime.context_timestamp(
            self.with_context(tz=tz_name), dt
        )
        formatted = local_dt.strftime("%d/%m/%Y %H:%M")
        if tz_name == "Asia/Jakarta":
            return f"{formatted} WIB"
        return formatted

    @api.depends(
        "x_waktu_diterima",
        "order_line",
        "order_line.product_id",
        "order_line.product_id.product_tmpl_id.x_durasi_jam",
    )
    def _compute_x_perkiraan_selesai(self):
        for order in self:
            durations = [
                line.product_id.product_tmpl_id.x_durasi_jam
                for line in order.order_line
                if line.product_id
                and not line.display_type
                and line.product_id.product_tmpl_id.x_durasi_jam
                and line.product_id.product_tmpl_id.x_durasi_jam > 0
            ]
            if order.x_waktu_diterima and durations:
                order.x_perkiraan_selesai = order.x_waktu_diterima + timedelta(
                    hours=max(durations)
                )
            else:
                order.x_perkiraan_selesai = False

    @api.depends("x_status_bayar", "x_waktu_diterima")
    def _compute_x_lama_tunggakan(self):
        sekarang = fields.Datetime.now()
        for order in self:
            if order.x_status_bayar != "belum_lunas" or not order.x_waktu_diterima:
                order.x_lama_tunggakan = False
                continue

            total_menit = max(
                int((sekarang - order.x_waktu_diterima).total_seconds() // 60),
                0,
            )
            hari, sisa_menit = divmod(total_menit, 24 * 60)
            jam, menit = divmod(sisa_menit, 60)
            bagian = []
            if hari:
                bagian.append(f"{hari} hari")
            if jam:
                bagian.append(f"{jam} jam")
            if menit or not bagian:
                bagian.append(f"{menit} menit")
            order.x_lama_tunggakan = " ".join(bagian)

    @api.depends("x_token_portal")
    def _compute_x_url_portal(self):
        base_url = (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("web.base.url", "")
            .rstrip("/")
        )
        for order in self:
            if order.x_token_portal:
                path = f"/cloudlaundry/status/{order.x_token_portal}"
                order.x_url_portal = f"{base_url}{path}" if base_url else path
            else:
                order.x_url_portal = False

    def _cabang_default_untuk_company(self, company_id=None, cabang=None):
        """Kembalikan cabang bila sesuai dengan perusahaan aktif/pesanan."""
        cabang = cabang if cabang is not None else self._get_current_karyawan().x_id_cabang
        if not cabang:
            return self.env["stock.warehouse"]
        target_company_id = company_id or self.env.company.id
        if not cabang.company_id or cabang.company_id.id == target_company_id:
            return cabang
        return self.env["stock.warehouse"]

    @api.depends("user_id", "company_id")
    def _compute_warehouse_id(self):
        """Pertahankan cabang pesanan agar onchange pelanggan tidak meresetnya."""
        cabang_user = self._get_current_karyawan().x_id_cabang
        to_super = self.browse()
        for order in self:
            if order.state not in ("draft", "sent") and order.ids:
                continue
            if order.warehouse_id and (
                not order.warehouse_id.company_id
                or order.warehouse_id.company_id == order.company_id
            ):
                continue
            cabang = self._cabang_default_untuk_company(
                company_id=order.company_id.id,
                cabang=cabang_user,
            )
            if cabang:
                order.warehouse_id = cabang
            else:
                to_super |= order
        if to_super:
            super(Pesanan, to_super)._compute_warehouse_id()

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        if "warehouse_id" in fields_list:
            company_id = defaults.get("company_id") or self.env.company.id
            cabang = self._cabang_default_untuk_company(company_id=company_id)
            if cabang:
                defaults["warehouse_id"] = cabang.id
        return defaults

    @api.model_create_multi
    def create(self, vals_list):
        karyawan = self._get_current_karyawan()
        cabang = karyawan.x_id_cabang
        now = fields.Datetime.now()
        seen_tokens = set()
        prepared_vals = []

        for vals in vals_list:
            vals = dict(vals)
            if not vals.get("x_id_admin"):
                vals["x_id_admin"] = self.env.user.id
            if not vals.get("x_waktu_diterima"):
                vals["x_waktu_diterima"] = now
            if not vals.get("x_tahap"):
                vals["x_tahap"] = "diterima"
            if not vals.get("x_status_bayar"):
                vals["x_status_bayar"] = "belum_lunas"
            if not vals.get("x_token_portal"):
                token = self._generate_portal_token(excluded_tokens=seen_tokens)
                seen_tokens.add(token)
                vals["x_token_portal"] = token
            if not vals.get("warehouse_id"):
                cabang_company = self._cabang_default_untuk_company(
                    company_id=vals.get("company_id"),
                    cabang=cabang,
                )
                if cabang_company:
                    vals["warehouse_id"] = cabang_company.id
            prepared_vals.append(vals)

        orders = super().create(prepared_vals)
        if not self.env.context.get("install_mode"):
            riwayat_model = self.env["cloudlaundry.riwayat_status"].sudo()
            for order in orders:
                if order.x_tahap == "diterima":
                    riwayat_model.catatPerubahan(
                        order,
                        order.x_tahap,
                        karyawan=karyawan,
                        waktu=order.x_waktu_diterima or now,
                    )
        return orders

    def write(self, vals):
        if "x_status_bayar" in vals:
            payment_model = self.env["cloudlaundry.pembayaran"]
            status_baru = vals["x_status_bayar"]
            for order in self:
                if order.x_status_bayar == "lunas" and status_baru != "lunas":
                    raise ValidationError(
                        _(
                            "Status pembayaran pesanan %(name)s sudah Lunas dan tidak dapat dibatalkan tanpa proses pengembalian dana.",
                            name=order.name,
                        )
                    )
                if status_baru == "lunas" and order.x_status_bayar != "lunas":
                    total_tagihan = order.hitungTagihan()
                    if order.currency_id.is_zero(total_tagihan):
                        raise ValidationError(
                            _(
                                "Tagihan pesanan %(name)s harus lebih dari nol.",
                                name=order.name,
                            )
                        )
                    sisa_tagihan = payment_model._hitung_sisa_tagihan(order)
                    if not order.currency_id.is_zero(sisa_tagihan):
                        raise ValidationError(
                            _(
                                "Pesanan %(name)s hanya dapat ditandai Lunas setelah seluruh sisa tagihan dibayar.",
                                name=order.name,
                            )
                        )

        if "x_tahap" not in vals:
            return super().write(vals)

        new_tahap = vals["x_tahap"]
        if new_tahap not in TAHAP_LABELS:
            raise ValidationError(
                _("Tahap pesanan '%(tahap)s' tidak valid.", tahap=new_tahap)
            )

        allow_cuci_ulang = bool(self.env.context.get("cloudlaundry_allow_cuci_ulang"))
        allow_disumbangkan = bool(
            self.env.context.get("cloudlaundry_allow_disumbangkan")
        )
        changed_orders = self.browse()

        for order in self:
            old_tahap = order.x_tahap
            if old_tahap == new_tahap:
                continue
            is_next = TAHAP_NEXT.get(old_tahap) == new_tahap
            is_cuci_ulang = (
                allow_cuci_ulang
                and old_tahap == "selesai"
                and new_tahap == "dicuci"
            )
            is_disumbangkan = (
                allow_disumbangkan
                and old_tahap == "siap_antar"
                and new_tahap == "disumbangkan"
            )
            if not (is_next or is_cuci_ulang or is_disumbangkan):
                if new_tahap == "disumbangkan" and not allow_disumbangkan:
                    raise ValidationError(
                        _(
                            "Status Disumbangkan hanya dapat ditetapkan melalui aksi Tandai Disumbangkan dari tahap Siap Antar."
                        )
                    )
                if old_tahap in ("selesai", "disumbangkan"):
                    raise ValidationError(
                        _(
                            "Pesanan %(name)s sudah berada pada tahap akhir (%(tahap)s) dan tidak dapat diubah langsung.",
                            name=order.name,
                            tahap=TAHAP_LABELS.get(old_tahap, old_tahap),
                        )
                    )
                expected_next = TAHAP_NEXT.get(old_tahap)
                expected_label = TAHAP_LABELS.get(expected_next, "-")
                raise ValidationError(
                    _(
                        "Transisi tahap tidak valid untuk pesanan %(name)s: dari %(old)s ke %(new)s. Tahap berikutnya yang sah adalah %(expected)s.",
                        name=order.name,
                        old=TAHAP_LABELS.get(old_tahap, old_tahap),
                        new=TAHAP_LABELS.get(new_tahap, new_tahap),
                        expected=expected_label,
                    )
                )
            changed_orders |= order

        res = super().write(vals)
        if changed_orders:
            karyawan = self._get_current_karyawan()
            riwayat_model = self.env["cloudlaundry.riwayat_status"].sudo()
            for order in changed_orders:
                riwayat_model.catatPerubahan(order, new_tahap, karyawan=karyawan)
        return res

    @api.model
    def buatPesanan(self, vals):
        return self.create(vals)

    def hitungTagihan(self):
        if not self:
            return 0.0
        self.mapped("order_line")._compute_amount()
        self._compute_amounts()
        self._compute_x_perkiraan_selesai()
        if len(self) == 1:
            return self.amount_total
        return sum(self.mapped("amount_total"))

    def action_catat_pembayaran_tunai(self):
        self.ensure_one()
        self.env["cloudlaundry.pembayaran"].catatTunai(self)
        return {"type": "ir.actions.client", "tag": "reload"}

    def perbaruiTahap(self, tahap_baru=None):
        if tahap_baru is None:
            for order in self:
                next_stage = TAHAP_NEXT.get(order.x_tahap)
                if not next_stage:
                    raise ValidationError(
                        _(
                            "Pesanan %(name)s berada pada tahap %(tahap)s dan tidak memiliki tahap berikutnya.",
                            name=order.name,
                            tahap=TAHAP_LABELS.get(order.x_tahap, order.x_tahap),
                        )
                    )
                order.write({"x_tahap": next_stage})
            return True

        if tahap_baru not in TAHAP_LABELS:
            raise ValidationError(
                _("Tahap pesanan '%(tahap)s' tidak valid.", tahap=tahap_baru)
            )
        for order in self:
            if order.x_tahap == tahap_baru:
                raise ValidationError(
                    _(
                        "Pesanan %(name)s sudah berada pada tahap %(tahap)s.",
                        name=order.name,
                        tahap=TAHAP_LABELS.get(tahap_baru, tahap_baru),
                    )
                )
        self.write({"x_tahap": tahap_baru})
        return True

    def action_tahap_berikutnya(self):
        return self.perbaruiTahap()

    def action_tandai_disumbangkan(self):
        for order in self:
            if order.x_tahap != "siap_antar":
                raise ValidationError(
                    _(
                        "Pesanan %(name)s hanya dapat ditandai Disumbangkan dari tahap Siap Antar (tahap saat ini: %(tahap)s).",
                        name=order.name,
                        tahap=TAHAP_LABELS.get(order.x_tahap, order.x_tahap),
                    )
                )
        self.with_context(cloudlaundry_allow_disumbangkan=True).write(
            {"x_tahap": "disumbangkan"}
        )
        return True

    def action_cuci_ulang(self):
        for order in self:
            if order.x_tahap != "selesai":
                raise ValidationError(
                    _(
                        "Cuci ulang hanya dapat dilakukan pada pesanan yang berada di tahap Selesai (tahap saat ini: %(tahap)s).",
                        tahap=TAHAP_LABELS.get(order.x_tahap, order.x_tahap),
                    )
                )
        self.with_context(cloudlaundry_allow_cuci_ulang=True).write(
            {"x_tahap": "dicuci"}
        )
        return True

    def terbitkanNota(self):
        self.ensure_one()
        if not self.x_token_portal:
            self.sudo().buatTautanStatus()
        return self.env.ref("cloudlaundry.action_report_cloudlaundry_receipt").report_action(
            self
        )

    def buatTautanStatus(self):
        seen_tokens = set()
        for order in self:
            if not order.x_token_portal:
                token = order._generate_portal_token(excluded_tokens=seen_tokens)
                seen_tokens.add(token)
                order.x_token_portal = token
        if len(self) == 1:
            return self.x_url_portal
        return self.mapped("x_url_portal")

    def action_buka_portal(self):
        self.ensure_one()
        if not self.x_token_portal:
            self.sudo().buatTautanStatus()
        return {
            "type": "ir.actions.act_url",
            "url": f"/cloudlaundry/status/{self.x_token_portal}",
            "target": "new",
        }

    def action_buka_tagihan_qris(self):
        self.ensure_one()
        if not self.env.user.has_group("cloudlaundry.group_cloudlaundry_admin"):
            raise AccessError(_("Hanya Admin yang dapat membuka tagihan QRIS."))
        if self.x_status_bayar != "belum_lunas":
            raise ValidationError(
                _("Tagihan QRIS hanya tersedia untuk pesanan yang belum lunas.")
            )
        if not self.x_token_portal:
            self.sudo().buatTautanStatus()
        self.env["cloudlaundry.pembayaran"].buatTagihanQRIS(self)
        return {
            "type": "ir.actions.act_url",
            "url": f"/cloudlaundry/pembayaran/{self.x_token_portal}",
            "target": "new",
        }

    def tampilkanStatusPortal(self):
        self.ensure_one()
        riwayat_records = (
            self.env["cloudlaundry.riwayat_status"]
            .sudo()
            .riwayatPesanan(self)
        )
        stage_times = {}
        history = []
        for rec in riwayat_records:
            formatted_time = self._format_portal_datetime(rec.x_waktu)
            stage_times[rec.x_tahap] = formatted_time
            history.append(
                {
                    "stage_code": rec.x_tahap,
                    "stage_label": TAHAP_LABELS.get(rec.x_tahap, rec.x_tahap),
                    "timestamp": formatted_time,
                }
            )

        received_at = self._format_portal_datetime(self.x_waktu_diterima)
        if "diterima" not in stage_times and received_at:
            stage_times["diterima"] = received_at

        is_donated = self.x_tahap == "disumbangkan"
        current_index = (
            TAHAP_URUTAN.index(self.x_tahap)
            if self.x_tahap in TAHAP_URUTAN
            else -1
        )
        steps = []
        for idx, code in enumerate(TAHAP_URUTAN):
            if is_donated:
                state = "pending" if code == "selesai" else "done"
            elif idx < current_index:
                state = "done"
            elif idx == current_index:
                state = "current"
            else:
                state = "pending"
            steps.append(
                {
                    "code": code,
                    "label": TAHAP_LABELS[code],
                    "state": state,
                    "timestamp": stage_times.get(code),
                }
            )

        return {
            "order_name": self.name,
            "branch_name": self.warehouse_id.name or "-",
            "current_stage": self.x_tahap,
            "current_stage_label": TAHAP_LABELS.get(self.x_tahap, self.x_tahap),
            "is_donated": is_donated,
            "received_at": received_at,
            "estimated_completion": self._format_portal_datetime(
                self.x_perkiraan_selesai
            ),
            "steps": steps,
            "history": history,
        }

    @api.model
    def _konfigurasi_mata_uang_rupiah(self):
        idr = self.env.ref("base.IDR", raise_if_not_found=False)
        if not idr:
            return
        idr.sudo().write(
            {
                "active": True,
                "symbol": "Rp.",
                "full_name": "Rupiah",
                "currency_unit_label": "Rupiah",
                "currency_subunit_label": "Sen",
                "position": "before",
            }
        )
        company = (
            self.env.ref("base.main_company", raise_if_not_found=False)
            or self.env.company
        )
        if company.currency_id != idr:
            jumlah_jurnal = (
                self.env["account.move.line"]
                .sudo()
                .search_count([("company_id", "=", company.id)])
            )
            if jumlah_jurnal:
                # Odoo menolak mengganti mata uang company bila sudah ada jurnal.
                # Jangan gagal diam-diam: tarif layanan akan tetap dikonversi
                # dari mata uang company sampai database dibuat ulang.
                _logger.warning(
                    "CloudLaundry: mata uang company %s tetap %s karena sudah ada "
                    "%s baris jurnal. Buat database baru lalu instal ulang modul "
                    "agar tarif layanan dibaca sebagai Rupiah.",
                    company.name,
                    company.currency_id.name,
                    jumlah_jurnal,
                )
            else:
                company.sudo().write({"currency_id": idr.id})

        Pricelist = self.env["product.pricelist"].sudo().with_context(active_test=False)
        usd_pricelists = Pricelist.search([("name", "ilike", "Default USD")])
        if usd_pricelists:
            usd_pricelists.write({"name": "Daftar Harga Rupiah", "currency_id": idr.id})

        idr_pricelist = Pricelist.search(
            [
                ("active", "=", True),
                ("currency_id", "=", idr.id),
                ("company_id", "in", [False, company.id]),
            ],
            limit=1,
        )
        if not idr_pricelist and company.currency_id == idr:
            other_non_idr = Pricelist.search(
                [
                    ("active", "=", True),
                    ("currency_id", "!=", idr.id),
                    ("company_id", "in", [False, company.id]),
                ],
                limit=1,
            )
            if other_non_idr:
                other_non_idr.write({"currency_id": idr.id})
                idr_pricelist = other_non_idr

        draft_orders = self.sudo().search(
            [("state", "=", "draft"), ("currency_id", "!=", idr.id)]
        )
        for order in draft_orders:
            vals = {"currency_id": idr.id}
            if order.pricelist_id and order.pricelist_id.currency_id != idr:
                vals["pricelist_id"] = idr_pricelist.id if idr_pricelist else False
            order.write(vals)
        if draft_orders:
            draft_orders._compute_amounts()

        draft_pos = (
            self.env["purchase.order"]
            .sudo()
            .search([("state", "=", "draft"), ("currency_id", "!=", idr.id)])
        )
        if draft_pos:
            draft_pos.write({"currency_id": idr.id})

    def daftarBelumLunas(self):
        pass

    def tandaiLunas(self):
        pass

    def rekapPenjualan(self):
        pass


class TemplateBaganAkun(models.AbstractModel):
    _inherit = "account.chart.template"

    def try_loading(self, template_code, company, install_demo=True):
        hasil = super().try_loading(template_code, company, install_demo=install_demo)
        self.env["sale.order"]._konfigurasi_mata_uang_rupiah()
        self.env["product.template"]._konfigurasi_layanan_tanpa_pajak()
        return hasil


class DetailPesanan(models.Model):
    _inherit = "sale.order.line"

    x_satuan_harga = fields.Selection(
        related="product_id.product_tmpl_id.x_satuan_harga",
        string="Satuan",
        readonly=True,
    )

    @api.constrains("product_uom_qty")
    def _check_product_uom_qty_non_negative(self):
        for line in self:
            if line.product_id and not line.display_type and line.product_uom_qty < 0:
                raise ValidationError(
                    _("Berat atau jumlah layanan tidak boleh bernilai negatif.")
                )

    def _get_satuan_label(self):
        self.ensure_one()
        if self.x_satuan_harga == "kg":
            return "kg"
        if self.x_satuan_harga == "pcs":
            return "pcs"
        return self.product_uom.name or ""

    @api.model
    def tambahItem(self, order, product, qty=1.0):
        variant = (
            product.product_variant_id
            if product._name == "product.template"
            else product
        )
        order_id = order.id if hasattr(order, "id") else order
        return self.create(
            {
                "order_id": order_id,
                "product_id": variant.id,
                "product_uom_qty": qty,
                "product_uom": variant.uom_id.id,
            }
        )

    def hitungSubtotal(self):
        if not self:
            return 0.0
        self._compute_amount()
        if len(self) == 1:
            return self.price_subtotal
        return sum(self.mapped("price_subtotal"))


class FotoBarang(models.Model):
    _inherit = "ir.attachment"

    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan",
        ondelete="cascade",
        index=True,
    )
    x_foto_preview = fields.Binary(
        string="Pratinjau Foto",
        compute="_compute_x_foto_preview",
    )

    @api.depends("datas", "mimetype")
    def _compute_x_foto_preview(self):
        for attachment in self:
            if not attachment.datas:
                attachment.x_foto_preview = False
                continue
            if attachment.mimetype in ALLOWED_IMAGE_MIMETYPES:
                attachment.x_foto_preview = attachment.datas
                continue
            try:
                raw_bytes = base64.b64decode(attachment.datas, validate=False)
            except Exception:
                raw_bytes = b""
            if _detect_image_mimetype(raw_bytes) in ALLOWED_IMAGE_MIMETYPES:
                attachment.x_foto_preview = attachment.datas
            else:
                attachment.x_foto_preview = False

    @api.model_create_multi
    def create(self, vals_list):
        prepared = []
        for vals in vals_list:
            vals = dict(vals)
            if vals.get("x_id_pesanan"):
                vals["res_model"] = "sale.order"
                vals["res_id"] = vals["x_id_pesanan"]
                vals.setdefault("type", "binary")
                if not vals.get("name"):
                    vals["name"] = "foto_barang.jpg"
            prepared.append(vals)
        return super().create(prepared)

    def write(self, vals):
        if vals.get("x_id_pesanan"):
            vals = dict(
                vals,
                res_model="sale.order",
                res_id=vals["x_id_pesanan"],
            )
        return super().write(vals)

    @api.constrains("x_id_pesanan", "name", "datas", "mimetype")
    def _check_foto_barang_format(self):
        for attachment in self:
            if not attachment.x_id_pesanan:
                continue
            if not attachment.datas:
                raise ValidationError(_("Berkas foto barang tidak boleh kosong."))
            filename = attachment.name or ""
            _root, ext = os.path.splitext(filename.lower())
            if ext and ext not in ALLOWED_IMAGE_EXTENSIONS:
                raise ValidationError(
                    _(
                        "Format foto barang '%(name)s' tidak didukung. Gunakan berkas gambar JPG, PNG, atau WEBP.",
                        name=filename,
                    )
                )
            try:
                raw_bytes = base64.b64decode(attachment.datas)
            except Exception as err:
                raise ValidationError(
                    _(
                        "Berkas '%(name)s' bukan berkas gambar yang valid (JPG, PNG, atau WEBP).",
                        name=filename or "tanpa nama",
                    )
                ) from err
            if _detect_image_mimetype(raw_bytes) not in ALLOWED_IMAGE_MIMETYPES:
                raise ValidationError(
                    _(
                        "Berkas '%(name)s' bukan gambar yang valid. Hanya format JPG, PNG, dan WEBP yang diizinkan.",
                        name=filename or "tanpa nama",
                    )
                )

    @api.model
    def unggahFoto(self, pesanan, nama_berkas, data_base64):
        order_id = pesanan.id if hasattr(pesanan, "id") else pesanan
        return self.create(
            {
                "name": nama_berkas,
                "datas": data_base64,
                "type": "binary",
                "x_id_pesanan": order_id,
                "res_model": "sale.order",
                "res_id": order_id,
            }
        )

    def tampilkanFoto(self, pesanan=None):
        if pesanan is not None:
            order_id = pesanan.id if hasattr(pesanan, "id") else pesanan
            return self.search(
                [("x_id_pesanan", "=", order_id)],
                order="create_date asc, id asc",
            )
        if self:
            return self.filtered("x_id_pesanan")
        return self.browse()


class RiwayatStatus(models.Model):
    _name = "cloudlaundry.riwayat_status"
    _description = "Riwayat Status Pesanan"
    _order = "x_waktu desc, id desc"

    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan",
        required=True,
        ondelete="cascade",
        index=True,
        auto_join=True,
    )
    x_tahap = fields.Selection(
        TAHAP_SELECTION,
        string="Tahap",
        required=True,
    )
    x_id_karyawan = fields.Many2one("hr.employee", string="Karyawan")
    x_waktu = fields.Datetime(
        string="Waktu",
        required=True,
        default=fields.Datetime.now,
    )

    @api.model
    def catatPerubahan(self, pesanan, tahap, karyawan=None, waktu=None):
        order_id = pesanan.id if hasattr(pesanan, "id") else pesanan
        if karyawan is None:
            karyawan = self.env["sale.order"]._get_current_karyawan()
        karyawan_id = karyawan.id if hasattr(karyawan, "id") else karyawan
        return self.create(
            {
                "x_id_pesanan": order_id,
                "x_tahap": tahap,
                "x_id_karyawan": karyawan_id or False,
                "x_waktu": waktu or fields.Datetime.now(),
            }
        )

    @api.model
    def riwayatPesanan(self, pesanan):
        order_id = pesanan.id if hasattr(pesanan, "id") else pesanan
        return self.search(
            [("x_id_pesanan", "=", order_id)],
            order="x_waktu asc, id asc",
        )


class Pengantaran(models.Model):
    _name = "cloudlaundry.pengantaran"
    _description = "Pengantaran Pesanan"
    _order = "x_jadwal, id"

    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan",
        required=True,
        ondelete="cascade",
        index=True,
        auto_join=True,
    )
    x_id_kurir = fields.Many2one("hr.employee", string="Kurir")
    x_jenis = fields.Selection(
        [("jemput", "Jemput"), ("antar", "Antar")],
        string="Jenis",
        required=True,
    )
    x_alamat = fields.Char(string="Alamat")
    x_jadwal = fields.Datetime(string="Jadwal")
    x_status = fields.Selection(
        [
            ("dijadwalkan", "Dijadwalkan"),
            ("dijemput", "Dijemput"),
            ("dalam_perjalanan", "Dalam Perjalanan"),
            ("diterima", "Diterima Pelanggan"),
        ],
        string="Status",
        default="dijadwalkan",
        required=True,
    )
    x_waktu_update = fields.Datetime(string="Waktu Update")

    _STATUS_BERIKUTNYA = {
        "dijadwalkan": "dijemput",
        "dijemput": "dalam_perjalanan",
        "dalam_perjalanan": "diterima",
    }

    def _pengguna_pengelola_jadwal(self):
        return self.env.user.has_group(
            "cloudlaundry.group_cloudlaundry_admin"
        ) or self.env.user.has_group("cloudlaundry.group_cloudlaundry_kepala_store")

    def jadwalkan(self):
        self.ensure_one()
        if not self._pengguna_pengelola_jadwal():
            raise AccessError(
                _("Hanya Admin atau Kepala Store yang dapat menjadwalkan kurir.")
            )
        if self.x_status != "dijadwalkan":
            raise ValidationError(
                _("Jadwal hanya dapat dikonfirmasi sebelum kurir mulai bertugas.")
            )
        if not self.x_id_kurir or not self.x_jadwal:
            raise ValidationError(
                _("Pilih kurir dan waktu jadwal sebelum mengonfirmasi pengantaran.")
            )

        pesanan = self.x_id_pesanan
        if self.x_jenis == "jemput" and pesanan.x_tipe != "pickup":
            raise ValidationError(
                _("Penjemputan hanya dapat dijadwalkan untuk pesanan bertipe Pickup.")
            )
        if self.x_jenis == "antar":
            if pesanan.x_tahap != "siap_antar":
                raise ValidationError(
                    _("Pengantaran hanya dapat dijadwalkan untuk pesanan Siap Antar.")
                )
            if pesanan.x_status_bayar != "lunas":
                raise ValidationError(
                    _("Pengantaran hanya dapat dijadwalkan setelah pesanan Lunas.")
                )

        duplikat = self.search(
            [
                ("id", "!=", self.id),
                ("x_id_pesanan", "=", pesanan.id),
                ("x_jenis", "=", self.x_jenis),
                ("x_status", "!=", "diterima"),
            ],
            limit=1,
        )
        if duplikat:
            raise ValidationError(
                _(
                    "Masih ada jadwal %(jenis)s aktif untuk pesanan %(pesanan)s.",
                    jenis=self.x_jenis,
                    pesanan=pesanan.name,
                )
            )

        alamat = (
            self.x_alamat
            or pesanan.partner_id.x_alamat_jemput
            or pesanan.partner_id.contact_address
        )
        if not alamat:
            raise ValidationError(
                _("Alamat harus diisi sebelum jadwal dikonfirmasi.")
            )
        self.write(
            {
                "x_alamat": alamat,
                "x_waktu_update": fields.Datetime.now(),
            }
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Jadwal dikonfirmasi"),
                "message": _(
                    "Jadwal kurir untuk %(pesanan)s siap dijalankan.",
                    pesanan=pesanan.name,
                ),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def write(self, vals):
        field_jadwal = {
            "x_id_pesanan",
            "x_id_kurir",
            "x_jenis",
            "x_alamat",
            "x_jadwal",
        }
        # Saat modul di-install/di-upgrade, Odoo menulis ulang data demo sebagai
        # OdooBot (bukan Admin/Kepala Store), jadi pemeriksaan hak akses dan
        # status di bawah dilewati.
        if field_jadwal.intersection(vals) and not self.env.context.get(
            "install_mode"
        ):
            if not self._pengguna_pengelola_jadwal():
                raise AccessError(
                    _("Hanya Admin atau Kepala Store yang dapat mengubah jadwal kurir.")
                )
            if any(delivery.x_status != "dijadwalkan" for delivery in self):
                raise ValidationError(
                    _("Jadwal tidak dapat diubah setelah kurir mulai bertugas.")
                )

        if "x_status" in vals:
            status_baru = vals["x_status"]
            for delivery in self:
                status_berikutnya = self._STATUS_BERIKUTNYA.get(delivery.x_status)
                if (
                    status_baru != delivery.x_status
                    and status_baru != status_berikutnya
                ):
                    raise ValidationError(
                        _(
                            "Transisi status pengantaran dari %(lama)s ke %(baru)s tidak valid.",
                            lama=delivery.x_status,
                            baru=status_baru,
                        )
                    )
            vals = dict(vals, x_waktu_update=fields.Datetime.now())

        return super().write(vals)

    def perbaruiStatus(self):
        self.ensure_one()
        if not self._pengguna_pengelola_jadwal():
            karyawan = self.env.user.x_id_karyawan
            if (
                not self.env.user.has_group("cloudlaundry.group_cloudlaundry_kurir")
                or not karyawan
                or self.x_id_kurir != karyawan
            ):
                raise AccessError(
                    _(
                        "Hanya kurir yang ditugaskan atau pengelola yang dapat memperbarui status."
                    )
                )
        if not self.x_waktu_update:
            raise ValidationError(
                _("Konfirmasi jadwal terlebih dahulu sebelum memperbarui status.")
            )

        status_baru = self._STATUS_BERIKUTNYA.get(self.x_status)
        if not status_baru:
            raise ValidationError(
                _(
                    "Pengantaran %(pesanan)s sudah diterima dan tidak memiliki status berikutnya.",
                    pesanan=self.x_id_pesanan.name,
                )
            )
        self.write({"x_status": status_baru})
        label_status = dict(self._fields["x_status"].selection).get(status_baru)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Status pengantaran diperbarui"),
                "message": _(
                    "Status %(pesanan)s sekarang: %(status)s.",
                    pesanan=self.x_id_pesanan.name,
                    status=label_status,
                ),
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    @api.model
    def daftarHarian(self, tanggal=None, kurir=None):
        tanggal = fields.Date.to_date(tanggal) if tanggal else hari_ini_lokal(self.env)
        if not tanggal:
            raise ValidationError(_("Tanggal daftar kurir tidak valid."))

        awal, akhir = rentang_hari_utc(self.env, tanggal)
        is_manager = self._pengguna_pengelola_jadwal()
        is_kurir = self.env.user.has_group("cloudlaundry.group_cloudlaundry_kurir")
        if is_kurir and not is_manager:
            karyawan = self.env.user.x_id_karyawan
            if not karyawan:
                raise ValidationError(
                    _("Akun kurir belum terhubung ke data karyawan.")
                )
            if kurir:
                if getattr(kurir, "_name", None) == "hr.employee":
                    kurir.ensure_one()
                    kurir_id_diminta = kurir.id
                else:
                    try:
                        kurir_id_diminta = int(kurir)
                    except (TypeError, ValueError):
                        raise ValidationError(_("Kurir yang dipilih tidak valid."))
                if kurir_id_diminta != karyawan.id:
                    raise AccessError(
                        _("Kurir hanya dapat melihat jadwal miliknya sendiri.")
                    )
            kurir_id = karyawan.id
        elif kurir:
            if getattr(kurir, "_name", None) == "hr.employee":
                kurir.ensure_one()
                kurir_id = kurir.id
            else:
                try:
                    kurir_id = int(kurir)
                except (TypeError, ValueError):
                    raise ValidationError(_("Kurir yang dipilih tidak valid."))
            if not self.env["hr.employee"].browse(kurir_id).exists():
                raise ValidationError(_("Kurir yang dipilih tidak ditemukan."))
        else:
            kurir_id = False

        domain = [
            ("x_jadwal", ">=", fields.Datetime.to_string(awal)),
            ("x_jadwal", "<", fields.Datetime.to_string(akhir)),
        ]

        if kurir_id:
            domain.append(("x_id_kurir", "=", kurir_id))

        return {
            "type": "ir.actions.act_window",
            "name": _("Jemput dan Antar Hari Ini"),
            "res_model": self._name,
            "view_mode": "tree,form",
            "search_view_id": self.env.ref(
                "cloudlaundry.view_cloudlaundry_delivery_search"
            ).id,
            "domain": domain,
            "context": {
                "search_default_group_delivery_courier": 1,
            },
        }


class Pembayaran(models.Model):
    _name = "cloudlaundry.pembayaran"
    _description = "Pembayaran Pesanan"
    _order = "x_waktu desc, id desc"

    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan",
        required=True,
        ondelete="cascade",
        index=True,
        auto_join=True,
    )
    x_metode = fields.Selection(
        [("qris", "QRIS"), ("tunai", "Tunai")],
        string="Metode",
        required=True,
    )
    x_nominal = fields.Monetary(
        string="Nominal",
        required=True,
        currency_field="x_mata_uang_id",
    )
    x_mata_uang_id = fields.Many2one(
        "res.currency",
        string="Mata Uang",
        required=True,
        default=lambda self: self.env.company.currency_id,
    )
    x_ref_gateway = fields.Char(string="Referensi Gateway", index=True)
    x_status = fields.Selection(
        [
            ("menunggu", "Menunggu"),
            ("berhasil", "Berhasil"),
            ("ditolak", "Ditolak"),
        ],
        string="Status",
        default="menunggu",
        required=True,
    )
    x_waktu = fields.Datetime(string="Waktu")

    _sql_constraints = [
        (
            "x_pembayaran_ref_gateway_uniq",
            "unique(x_ref_gateway)",
            "Referensi gateway harus unik.",
        ),
    ]

    @api.model
    def buatTagihanQRIS(self, pesanan):
        pesanan.ensure_one()
        if not self.env.user.has_group("cloudlaundry.group_cloudlaundry_admin"):
            raise AccessError(_("Hanya Admin yang dapat membuat tagihan QRIS."))
        if pesanan.x_status_bayar != "belum_lunas":
            raise ValidationError(
                _("Tagihan QRIS hanya dapat dibuat untuk pesanan yang belum lunas.")
            )

        mata_uang = pesanan.currency_id
        sisa_tagihan = mata_uang.round(self._hitung_sisa_tagihan(pesanan))
        if mata_uang.is_zero(sisa_tagihan):
            raise ValidationError(
                _("Pesanan %(name)s tidak memiliki sisa tagihan.", name=pesanan.name)
            )

        pembayaran = self.search(
            [
                ("x_id_pesanan", "=", pesanan.id),
                ("x_metode", "=", "qris"),
                ("x_status", "=", "menunggu"),
            ],
            order="id desc",
            limit=1,
        )
        if pembayaran:
            pembayaran.write(
                {
                    "x_nominal": sisa_tagihan,
                    "x_mata_uang_id": mata_uang.id,
                }
            )
            return pembayaran

        return self.create(
            {
                "x_id_pesanan": pesanan.id,
                "x_metode": "qris",
                "x_nominal": sisa_tagihan,
                "x_mata_uang_id": mata_uang.id,
                "x_ref_gateway": f"SIM-QRIS-{secrets.token_hex(12).upper()}",
                "x_status": "menunggu",
            }
        )

    def verifikasiNotifikasi(self):
        self.ensure_one()
        if self.x_metode != "qris":
            raise ValidationError(_("Pembayaran ini bukan tagihan QRIS."))
        if self.x_status == "berhasil":
            return True
        if self.x_status != "menunggu":
            raise ValidationError(
                _("Hanya pembayaran QRIS yang menunggu dapat diverifikasi.")
            )

        pesanan = self.x_id_pesanan
        if pesanan.x_status_bayar != "belum_lunas":
            raise ValidationError(
                _("Pesanan %(name)s sudah lunas.", name=pesanan.name)
            )
        if self.x_mata_uang_id != pesanan.currency_id:
            raise ValidationError(
                _("Mata uang tagihan QRIS tidak sesuai dengan mata uang pesanan.")
            )

        sisa_tagihan = self._hitung_sisa_tagihan(pesanan)
        if (
            self.x_mata_uang_id.compare_amounts(self.x_nominal, 0) <= 0
            or self.x_mata_uang_id.compare_amounts(self.x_nominal, sisa_tagihan)
            != 0
        ):
            raise ValidationError(
                _("Nominal QRIS harus sama dengan sisa tagihan pesanan.")
            )

        self.write(
            {
                "x_status": "berhasil",
                "x_waktu": fields.Datetime.now(),
            }
        )
        pesanan.write({"x_status_bayar": "lunas"})
        return True

    def _hitung_sisa_tagihan(self, pesanan):
        pesanan.ensure_one()
        mata_uang = pesanan.currency_id
        total_tagihan = mata_uang.round(pesanan.hitungTagihan())
        pembayaran_berhasil = self.search(
            [
                ("x_id_pesanan", "=", pesanan.id),
                ("x_status", "=", "berhasil"),
            ]
        )
        if any(p.x_mata_uang_id != mata_uang for p in pembayaran_berhasil):
            raise ValidationError(
                _(
                    "Mata uang pembayaran berhasil untuk pesanan %(name)s tidak sesuai dengan mata uang tagihannya.",
                    name=pesanan.name,
                )
            )
        if any(
            mata_uang.compare_amounts(p.x_nominal, 0) <= 0
            for p in pembayaran_berhasil
        ):
            raise ValidationError(
                _(
                    "Nominal pembayaran berhasil untuk pesanan %(name)s harus positif.",
                    name=pesanan.name,
                )
            )

        total_dibayar = mata_uang.round(
            sum(pembayaran_berhasil.mapped("x_nominal"))
        )
        if mata_uang.compare_amounts(total_dibayar, total_tagihan) > 0:
            raise ValidationError(
                _(
                    "Total pembayaran berhasil untuk pesanan %(name)s melebihi tagihannya.",
                    name=pesanan.name,
                )
            )
        return mata_uang.round(total_tagihan - total_dibayar)

    @api.model
    def catatTunai(self, pesanan, nominal=None):
        pesanan.ensure_one()
        if pesanan.x_status_bayar != "belum_lunas":
            raise ValidationError(
                _(
                    "Pembayaran pesanan %(name)s tidak dapat dicatat karena sudah lunas.",
                    name=pesanan.name,
                )
            )

        mata_uang = pesanan.currency_id
        sisa_tagihan = self._hitung_sisa_tagihan(pesanan)
        if mata_uang.is_zero(sisa_tagihan):
            raise ValidationError(
                _("Pesanan %(name)s tidak memiliki sisa tagihan.", name=pesanan.name)
            )
        if nominal is None:
            nominal = sisa_tagihan
        elif isinstance(nominal, bool):
            raise ValidationError(_("Nominal pembayaran tunai tidak valid."))
        else:
            try:
                nominal = float(nominal)
            except (TypeError, ValueError, OverflowError):
                raise ValidationError(_("Nominal pembayaran tunai tidak valid."))

        if not math.isfinite(nominal):
            raise ValidationError(_("Nominal pembayaran tunai tidak valid."))
        nominal = mata_uang.round(nominal)
        if mata_uang.is_zero(nominal):
            raise ValidationError(_("Nominal pembayaran tunai harus lebih dari nol."))
        if mata_uang.compare_amounts(nominal, sisa_tagihan) != 0:
            raise ValidationError(
                _(
                    "Nominal pembayaran tunai harus sama dengan sisa tagihan pesanan %(name)s.",
                    name=pesanan.name,
                )
            )

        pembayaran = self.create(
            {
                "x_id_pesanan": pesanan.id,
                "x_metode": "tunai",
                "x_nominal": nominal,
                "x_mata_uang_id": pesanan.currency_id.id,
                "x_status": "berhasil",
                "x_waktu": fields.Datetime.now(),
            }
        )
        pesanan.write({"x_status_bayar": "lunas"})
        return pembayaran