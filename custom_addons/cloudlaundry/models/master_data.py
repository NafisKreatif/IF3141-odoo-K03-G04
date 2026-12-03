from odoo import Command, api, fields, models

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


class Cabang(models.Model):
    _inherit = "stock.warehouse"

    x_alamat = fields.Char(string="Alamat")
    x_ukuran = fields.Char(string="Ukuran")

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

    def cekDuplikasi(self):
        pass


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

    def daftarHadirHariIni(self):
        pass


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
