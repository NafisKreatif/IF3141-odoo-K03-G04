from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .master_data import waktu_lokal


class Tugas(models.Model):
    _inherit = "project.task"

    x_jenis_cloudlaundry = fields.Selection(
        [("operasional", "Operasional"), ("komplain", "Komplain")],
        string="Jenis Tugas CloudLaundry",
        index=True,
    )
    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang")
    x_id_pic = fields.Many2one("hr.employee", string="PIC")
    x_id_pesanan = fields.Many2one("sale.order", string="Pesanan")
    x_tanggal = fields.Date(string="Tanggal")
    x_tahap = fields.Selection(
        [
            ("cuci", "Cuci"),
            ("kering", "Kering"),
            ("setrika", "Setrika"),
            ("kemas", "Kemas"),
        ],
        string="Tahap Tugas",
    )
    x_jadwal_mulai = fields.Datetime(string="Jadwal Mulai")
    x_jadwal_selesai = fields.Datetime(string="Jadwal Selesai")
    x_status = fields.Selection(
        [
            ("belum_mulai", "Belum Mulai"),
            ("dikerjakan", "Dikerjakan"),
            ("selesai", "Selesai"),
        ],
        string="Status Tugas",
        default="belum_mulai",
    )

    def buatTugas(self):
        pass

    def ubahStatus(self):
        pass

    def cekTertunda(self):
        pass

    def cekDobel(self):
        pass


class Kehadiran(models.Model):
    _inherit = "hr.attendance"

    # Default-nya cabang tempat karyawan bertugas, tetapi tetap bisa diubah
    # jika karyawan hari itu ditempatkan di cabang lain.
    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        compute="_compute_x_id_cabang",
        store=True,
        readonly=False,
        precompute=True,
    )

    @api.depends("employee_id")
    def _compute_x_id_cabang(self):
        for kehadiran in self:
            kehadiran.x_id_cabang = kehadiran.employee_id.x_id_cabang

    def _karyawan_pengguna(self):
        karyawan = self.env["hr.employee"].search(
            [("user_id", "=", self.env.uid)], limit=1
        )
        if not karyawan:
            raise UserError(
                _(
                    "Akun Anda belum ditautkan ke data karyawan. "
                    "Hubungi Administrator Sistem."
                )
            )
        return karyawan

    def _kehadiran_terbuka(self, karyawan):
        return self.sudo().search(
            [("employee_id", "=", karyawan.id), ("check_out", "=", False)], limit=1
        )

    def _notifikasi(self, judul, pesan):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": judul,
                "message": pesan,
                "type": "success",
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    # checkIn dan checkOut selalu untuk karyawan milik akun yang login, jadi
    # aman memakai sudo() walaupun peran tersebut hanya punya hak baca.
    @api.model
    def checkIn(self):
        karyawan = self._karyawan_pengguna()
        terbuka = self._kehadiran_terbuka(karyawan)
        if terbuka:
            raise UserError(
                _(
                    "Check-in ganda ditolak: %(nama)s sudah check-in pada %(waktu)s "
                    "dan belum check-out.",
                    nama=karyawan.name,
                    waktu=waktu_lokal(self.env, terbuka.check_in).strftime(
                        "%d/%m/%Y %H:%M"
                    ),
                )
            )
        kehadiran = self.sudo().create(
            {"employee_id": karyawan.id, "check_in": fields.Datetime.now()}
        )
        return self._notifikasi(
            _("Check-in berhasil"),
            _(
                "%(nama)s tercatat hadir di %(cabang)s pukul %(jam)s.",
                nama=karyawan.name,
                cabang=kehadiran.x_id_cabang.name or _("cabang belum diatur"),
                jam=waktu_lokal(self.env, kehadiran.check_in).strftime("%H:%M"),
            ),
        )

    @api.model
    def checkOut(self):
        karyawan = self._karyawan_pengguna()
        terbuka = self._kehadiran_terbuka(karyawan)
        if not terbuka:
            raise UserError(
                _("%(nama)s belum check-in, jadi belum bisa check-out.", nama=karyawan.name)
            )
        terbuka.write({"check_out": fields.Datetime.now()})
        return self._notifikasi(
            _("Check-out berhasil"),
            _(
                "%(nama)s check-out pukul %(jam)s. Jam kerja: %(durasi).2f jam.",
                nama=karyawan.name,
                jam=waktu_lokal(self.env, terbuka.check_out).strftime("%H:%M"),
                durasi=terbuka.worked_hours,
            ),
        )

    def rekapPeriode(self):
        pass

    def eksporRekap(self):
        pass


class KasusKomplain(models.Model):
    _inherit = "project.task"

    x_status_komplain = fields.Selection(
        [
            ("baru", "Baru"),
            ("ditanggapi", "Ditanggapi"),
            ("dalam_penanganan", "Dalam Penanganan"),
            ("cuci_ulang", "Cuci Ulang"),
            ("selesai", "Selesai"),
        ],
        string="Status Komplain",
        default="baru",
    )
    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan Komplain",
        ondelete="set null",
        index=True,
    )
    x_id_pic_komplain = fields.Many2one("hr.employee", string="PIC Komplain")
    x_id_pencatat = fields.Many2one("res.users", string="Pencatat")
    x_lampiran_ids = fields.Many2many(
        "ir.attachment",
        "cloudlaundry_komplain_attachment_rel",
        "task_id",
        "attachment_id",
        string="Lampiran Komplain",
    )
    x_waktu_dicatat = fields.Datetime(string="Waktu Dicatat")
    x_tenggat_tanggapan = fields.Datetime(string="Tenggat Tanggapan")
    x_tenggat_selesai = fields.Datetime(string="Tenggat Selesai")
    x_hasil_penyelesaian = fields.Text(string="Hasil Penyelesaian")
    x_terlambat = fields.Boolean(string="Terlambat")

    def buatKasus(self):
        pass

    def tetapkanPIC(self):
        pass

    def perbaruiStatus(self):
        pass

    def cekTerlambat(self):
        pass

    def rekapKomplain(self):
        pass
