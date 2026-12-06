import re
from datetime import datetime, time, timedelta

import pytz

from odoo import Command, _, api, fields, models
from odoo.exceptions import ValidationError

# Semua cabang ada di Bandung. Dipakai jika akun belum mengatur zona waktu.
ZONA_WAKTU_DEFAULT = "Asia/Jakarta"

PERAN_KE_GRUP = {
    "owner": "cloudlaundry.group_cloudlaundry_owner",
    "area_manager": "cloudlaundry.group_cloudlaundry_area_manager",
    "kepala_store": "cloudlaundry.group_cloudlaundry_kepala_store",
    "hr": "cloudlaundry.group_cloudlaundry_hr",
    "finance": "cloudlaundry.group_cloudlaundry_finance",
    "admin": "cloudlaundry.group_cloudlaundry_admin",
    "staf_operasional": "cloudlaundry.group_cloudlaundry_staf_operasional",
    "kurir": "cloudlaundry.group_cloudlaundry_kurir",
    "administrator_sistem": "cloudlaundry.group_cloudlaundry_admin_sistem",
}

DURASI_DEFAULT_JAM = {"reguler": 72.0, "express": 24.0, "kilat": 4.0}


def zona_waktu(env):
    return pytz.timezone(env.user.tz or ZONA_WAKTU_DEFAULT)


def hari_ini_lokal(env):
    return datetime.now(zona_waktu(env)).date()


def rentang_hari_utc(env, tanggal=None):
    # Odoo menyimpan Datetime dalam UTC tanpa tzinfo. Satu tanggal lokal (WIB)
    # diubah menjadi rentang [awal, akhir) dalam UTC agar bisa dipakai di domain.
    zona = zona_waktu(env)
    tanggal = tanggal or hari_ini_lokal(env)
    awal = zona.localize(datetime.combine(tanggal, time.min))
    awal_utc = awal.astimezone(pytz.utc).replace(tzinfo=None)
    return awal_utc, awal_utc + timedelta(days=1)


def waktu_lokal(env, waktu):
    return pytz.utc.localize(waktu).astimezone(zona_waktu(env))


class Cabang(models.Model):
    _inherit = "stock.warehouse"

    x_alamat = fields.Char(string="Alamat")
    x_ukuran = fields.Char(string="Ukuran")
    # Acuan keterlambatan rekap kehadiran (FR-19), dalam jam lokal WIB.
    x_jam_masuk = fields.Float(string="Jam Masuk", default=8.0)

    def tambahCabang(self):
        pass

    def ubahCabang(self):
        pass


class Pelanggan(models.Model):
    _inherit = "res.partner"

    x_no_whatsapp = fields.Char(string="No. WhatsApp", index=True)
    x_alamat_jemput = fields.Char(string="Alamat Jemput")

    _sql_constraints = [
        (
            "x_pelanggan_no_whatsapp_uniq",
            "unique(x_no_whatsapp)",
            "Nomor WhatsApp pelanggan harus unik.",
        ),
    ]

    def tambahPelanggan(self):
        pass

    def ubahPelanggan(self):
        pass

    @api.model
    def _normalisasi_no_whatsapp(self, nomor):
        bersih = re.sub(r"[\s\-.()]", "", nomor or "")
        if not bersih:
            return False
        if bersih.startswith("+62"):
            bersih = "62" + bersih[3:]
        elif bersih.startswith("0"):
            bersih = "62" + bersih[1:]
        if not re.fullmatch(r"[0-9]{10,15}", bersih):
            raise ValidationError(
                _(
                    "Nomor WhatsApp %(nomor)s tidak valid. Gunakan 10 sampai 15 digit angka.",
                    nomor=nomor,
                )
            )
        return bersih

    def cekDuplikasi(self, nomor):
        nomor = self._normalisasi_no_whatsapp(nomor)
        if nomor:
            pemakai = (
                self.sudo()
                .with_context(active_test=False)
                .search(
                    [("x_no_whatsapp", "=", nomor), ("id", "not in", self.ids)],
                    limit=1,
                )
            )
            if pemakai:
                raise ValidationError(
                    _(
                        "Nomor WhatsApp %(nomor)s sudah dipakai oleh pelanggan %(nama)s.",
                        nomor=nomor,
                        nama=pemakai.name,
                    )
                )
        return nomor

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        dipakai = {}
        for vals in vals_list:
            if "x_no_whatsapp" not in vals:
                continue
            nomor = self.cekDuplikasi(vals["x_no_whatsapp"])
            if nomor in dipakai:
                raise ValidationError(
                    _(
                        "Nomor WhatsApp %(nomor)s sudah dipakai oleh pelanggan %(nama)s.",
                        nomor=nomor,
                        nama=dipakai[nomor],
                    )
                )
            if nomor:
                dipakai[nomor] = vals.get("name") or ""
            vals["x_no_whatsapp"] = nomor
        return super().create(vals_list)

    def write(self, vals):
        if "x_no_whatsapp" in vals:
            nomor = self.cekDuplikasi(vals["x_no_whatsapp"])
            if nomor and len(self) > 1:
                raise ValidationError(
                    _(
                        "Nomor WhatsApp %(nomor)s tidak dapat dipakai oleh lebih dari satu pelanggan.",
                        nomor=nomor,
                    )
                )
            vals = dict(vals, x_no_whatsapp=nomor)
        return super().write(vals)


class Layanan(models.Model):
    _inherit = "product.template"

    x_jenis_layanan = fields.Selection(
        [
            ("reguler", "Reguler"),
            ("express", "Express"),
            ("kilat", "Kilat"),
            ("satuan", "Satuan"),
            ("langganan", "Langganan"),
        ],
        string="Jenis Layanan",
    )
    x_satuan_harga = fields.Selection(
        [("kg", "Kg"), ("pcs", "Pcs")],
        string="Satuan Harga",
    )
    x_durasi_jam = fields.Float(string="Durasi (Jam)")

    @api.constrains("x_jenis_layanan", "list_price", "x_satuan_harga")
    def _check_layanan(self):
        for layanan in self:
            if not layanan.x_jenis_layanan:
                continue
            if layanan.list_price <= 0:
                raise ValidationError(
                    _(
                        "Tarif layanan %(nama)s harus lebih dari 0.",
                        nama=layanan.name,
                    )
                )
            if not layanan.x_satuan_harga:
                raise ValidationError(
                    _(
                        "Satuan harga layanan %(nama)s wajib diisi.",
                        nama=layanan.name,
                    )
                )

    @api.onchange("x_jenis_layanan")
    def _onchange_x_jenis_layanan(self):
        durasi = DURASI_DEFAULT_JAM.get(self.x_jenis_layanan)
        if durasi and not self.x_durasi_jam:
            self.x_durasi_jam = durasi

    def _isi_durasi_default(self):
        for jenis, durasi in DURASI_DEFAULT_JAM.items():
            kosong = self.filtered(
                lambda r: r.x_jenis_layanan == jenis and not r.x_durasi_jam
            )
            if kosong:
                kosong.write({"x_durasi_jam": durasi})

    @api.model_create_multi
    def create(self, vals_list):
        layanan = super().create(vals_list)
        layanan._isi_durasi_default()
        return layanan

    def write(self, vals):
        res = super().write(vals)
        if "x_jenis_layanan" in vals or "x_durasi_jam" in vals:
            self._isi_durasi_default()
        return res

    @api.model
    def _konfigurasi_layanan_tanpa_pajak(self):
        """Layanan CloudLaundry tidak dikenai pajak penjualan, sehingga total
        tagihan sama dengan jumlah subtotal."""
        company = (
            self.env.ref("base.main_company", raise_if_not_found=False)
            or self.env.company
        ).sudo()
        # Pajak penjualan default company menjadi nilai awal taxes_id produk baru.
        if company.account_sale_tax_id:
            company.account_sale_tax_id = False

        layanan = (
            self.sudo()
            .with_context(active_test=False)
            .search([("x_jenis_layanan", "!=", False), ("taxes_id", "!=", False)])
        )
        if layanan:
            layanan.write({"taxes_id": [Command.clear()]})

        # Baris pesanan seed (noupdate) sudah terlanjur membawa pajak dari
        # instalasi sebelumnya. Hanya baris seed milik modul ini pada pesanan
        # draft/sent yang dibersihkan; pesanan buatan pengguna tidak disentuh.
        xmlid_baris = (
            self.env["ir.model.data"]
            .sudo()
            .search([("module", "=", "cloudlaundry"), ("model", "=", "sale.order.line")])
        )
        baris_seed = (
            self.env["sale.order.line"]
            .sudo()
            .browse(xmlid_baris.mapped("res_id"))
            .exists()
            .filtered(
                lambda baris: baris.tax_id
                and baris.order_id.state in ("draft", "sent")
                and baris.product_id.product_tmpl_id.x_jenis_layanan
            )
        )
        if baris_seed:
            baris_seed.write({"tax_id": [Command.clear()]})

    def tambahLayanan(self):
        pass

    def ubahTarif(self):
        pass

    def ambilTarif(self):
        pass


class Karyawan(models.Model):
    _inherit = "hr.employee"

    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang")

    def write(self, vals):
        res = super().write(vals)
        if "x_id_cabang" in vals:
            self.env.registry.clear_cache()
        return res

    def tambahKaryawan(self):
        pass

    def ubahKaryawan(self):
        pass

    def daftarHadirHariIni(self, tanggal=None, cabang=None):
        # Karyawan yang check-in pada tanggal (default hari ini) dan, bila
        # diberikan, di cabang tersebut. Dipakai sebagai pilihan PIC (FR-11).
        awal, akhir = rentang_hari_utc(self.env, tanggal)
        domain = [("check_in", ">=", awal), ("check_in", "<", akhir)]
        if cabang:
            domain.append(("x_id_cabang", "=", cabang.id))
        kehadiran = self.env["hr.attendance"].sudo().search(domain)
        return self.browse(kehadiran.employee_id.ids)


class AkunPengguna(models.Model):
    _inherit = "res.users"

    x_id_karyawan = fields.Many2one(
        "hr.employee",
        string="Karyawan",
        ondelete="set null",
        index=True,
    )
    x_peran = fields.Selection(
        [
            ("owner", "Owner"),
            ("area_manager", "Area Manager"),
            ("kepala_store", "Kepala Store"),
            ("hr", "HR"),
            ("finance", "Finance"),
            ("admin", "Admin"),
            ("staf_operasional", "Staf Operasional"),
            ("kurir", "Kurir"),
            ("administrator_sistem", "Administrator Sistem"),
        ],
        string="Peran CloudLaundry",
    )
    x_terakhir_login = fields.Datetime(string="Terakhir Login")
    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        related="x_id_karyawan.x_id_cabang",
        readonly=True,
    )

    _sql_constraints = [
        (
            "x_akun_pengguna_karyawan_uniq",
            "unique(x_id_karyawan)",
            "Satu karyawan hanya dapat ditautkan ke satu akun pengguna.",
        ),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        dengan_peran = self.browse()
        for user, vals in zip(users, vals_list):
            if "x_peran" in vals:
                dengan_peran |= user
        dengan_peran.aturPeran()
        return users

    def write(self, vals):
        res = super().write(vals)
        if "x_peran" in vals:
            self.aturPeran()
        if "x_id_karyawan" in vals:
            self.env.registry.clear_cache()
        return res

    def _get_default_warehouse_id(self):
        """Gunakan cabang karyawan sebagai gudang bawaan bila belum diatur manual."""
        if self.property_warehouse_id:
            return self.property_warehouse_id
        cabang = self.sudo().x_id_cabang
        if cabang and (not cabang.company_id or cabang.company_id == self.env.company):
            return cabang
        return super()._get_default_warehouse_id()

    def buatAkun(self):
        pass

    def aturPeran(self):
        Groups = self.env["res.groups"]
        semua_grup = Groups.browse()
        for xmlid in PERAN_KE_GRUP.values():
            semua_grup |= self.env.ref(xmlid)
        for user in self:
            xmlid = PERAN_KE_GRUP.get(user.x_peran)
            target = self.env.ref(xmlid) if xmlid else Groups.browse()
            perintah = [Command.unlink(g.id) for g in semua_grup - target]
            if target:
                perintah.append(Command.link(target.id))
            user.write({"groups_id": perintah})

    def nonaktifkan(self):
        pass

    def resetSandi(self):
        pass

    def catatLog(self):
        pass
