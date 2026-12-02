from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .master_data import hari_ini_lokal, waktu_lokal

# Urutan status tugas yang sah: belum_mulai -> dikerjakan -> selesai.
TRANSISI_STATUS_TUGAS = {
    "dikerjakan": "belum_mulai",
    "selesai": "dikerjakan",
}


class Tugas(models.Model):
    _inherit = "project.task"

    x_jenis_cloudlaundry = fields.Selection(
        [("operasional", "Operasional"), ("komplain", "Komplain")],
        string="Jenis Tugas CloudLaundry",
        index=True,
    )
    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        default=lambda self: self._default_cabang(),
    )
    x_id_pic = fields.Many2one("hr.employee", string="PIC", tracking=True)
    x_id_pesanan = fields.Many2one("sale.order", string="Pesanan")
    x_tanggal = fields.Date(
        string="Tanggal",
        default=lambda self: hari_ini_lokal(self.env),
    )
    x_tahap = fields.Selection(
        [
            ("cuci", "Cuci"),
            ("kering", "Kering"),
            ("setrika", "Setrika"),
            ("kemas", "Kemas"),
        ],
        string="Tahap Tugas",
        group_expand="_expand_x_tahap",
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
        tracking=True,
    )
    # Pilihan PIC: karyawan yang check-in pada tanggal dan cabang tugas (FR-11).
    x_pic_tersedia_ids = fields.Many2many(
        "hr.employee",
        string="Staf Hadir",
        compute="_compute_x_pic_tersedia_ids",
    )
    # Dua penanda FR-12. Tidak disimpan karena "tertunda" bergantung pada jam
    # sekarang dan "dobel" bergantung pada tugas lain; search= membuat keduanya
    # tetap bisa dipakai sebagai filter.
    x_tertunda = fields.Boolean(
        string="Tertunda",
        compute="_compute_x_tertunda",
        search="_search_x_tertunda",
    )
    x_dobel = fields.Boolean(
        string="Berpotensi Dobel",
        compute="_compute_x_dobel",
        search="_search_x_dobel",
    )

    def _default_cabang(self):
        karyawan = self.env["hr.employee"].search(
            [("user_id", "=", self.env.uid)], limit=1
        )
        return karyawan.x_id_cabang

    def _expand_x_tahap(self, values, domain, order):
        # Kolom kanban Cuci, Kering, Setrika, Kemas selalu tampil walau kosong.
        return [kunci for kunci, _label in self._fields["x_tahap"].selection]

    @api.depends("x_tanggal", "x_id_cabang")
    def _compute_x_pic_tersedia_ids(self):
        Karyawan = self.env["hr.employee"]
        for tugas in self:
            if tugas.x_tanggal:
                tugas.x_pic_tersedia_ids = Karyawan.daftarHadirHariIni(
                    tugas.x_tanggal, tugas.x_id_cabang
                )
            else:
                tugas.x_pic_tersedia_ids = Karyawan

    @api.depends("x_jenis_cloudlaundry", "x_status", "x_jadwal_selesai")
    def _compute_x_tertunda(self):
        sekarang = fields.Datetime.now()
        for tugas in self:
            tugas.x_tertunda = bool(
                tugas.x_jenis_cloudlaundry == "operasional"
                and tugas.x_status != "selesai"
                and tugas.x_jadwal_selesai
                and tugas.x_jadwal_selesai < sekarang
            )

    def _search_x_tertunda(self, operator, value):
        tertunda = self.search(
            [
                ("x_jenis_cloudlaundry", "=", "operasional"),
                ("x_status", "!=", "selesai"),
                ("x_jadwal_selesai", "<", fields.Datetime.now()),
            ]
        )
        return self._domain_penanda(operator, value, tertunda)

    def _pasangan_dobel(self, pesanan_ids=None):
        # Pasangan (pesanan, tahap) yang dipegang lebih dari satu PIC di antara
        # tugas operasional yang belum selesai.
        domain = [
            ("x_jenis_cloudlaundry", "=", "operasional"),
            ("x_status", "!=", "selesai"),
            ("x_id_pesanan", "!=", False),
            ("x_tahap", "!=", False),
            ("x_id_pic", "!=", False),
        ]
        if pesanan_ids is not None:
            domain.append(("x_id_pesanan", "in", pesanan_ids))
        grup = self.sudo()._read_group(
            domain,
            groupby=["x_id_pesanan", "x_tahap"],
            aggregates=["x_id_pic:count_distinct"],
        )
        return {
            (pesanan.id, tahap)
            for pesanan, tahap, jumlah_pic in grup
            if jumlah_pic > 1
        }

    def _termasuk_dobel(self, pasangan):
        return bool(
            self.x_jenis_cloudlaundry == "operasional"
            and self.x_status != "selesai"
            and (self.x_id_pesanan.id, self.x_tahap) in pasangan
        )

    @api.depends(
        "x_jenis_cloudlaundry", "x_status", "x_id_pesanan", "x_tahap", "x_id_pic"
    )
    def _compute_x_dobel(self):
        pasangan = self._pasangan_dobel(self.x_id_pesanan.ids)
        for tugas in self:
            tugas.x_dobel = tugas._termasuk_dobel(pasangan)

    def _search_x_dobel(self, operator, value):
        pasangan = self._pasangan_dobel()
        kandidat = self.search(
            [
                ("x_jenis_cloudlaundry", "=", "operasional"),
                ("x_status", "!=", "selesai"),
                ("x_id_pesanan", "in", list({p for p, _tahap in pasangan})),
            ]
        )
        dobel = kandidat.filtered(lambda tugas: tugas._termasuk_dobel(pasangan))
        return self._domain_penanda(operator, value, dobel)

    def _domain_penanda(self, operator, value, records):
        if operator not in ("=", "!="):
            raise UserError(_("Operator %(op)s tidak didukung.", op=operator))
        cocok = (operator == "=") == bool(value)
        return [("id", "in" if cocok else "not in", records.ids)]

    @api.constrains("x_id_pic", "x_tanggal", "x_id_cabang", "x_jenis_cloudlaundry")
    def _check_pic_hadir(self):
        for tugas in self:
            if tugas.x_jenis_cloudlaundry != "operasional" or not tugas.x_id_pic:
                continue
            if tugas.x_id_pic not in tugas.x_pic_tersedia_ids:
                raise ValidationError(
                    _(
                        "%(pic)s tidak tercatat hadir di %(cabang)s pada %(tanggal)s, "
                        "jadi tidak dapat dijadikan PIC.",
                        pic=tugas.x_id_pic.name,
                        cabang=tugas.x_id_cabang.name or _("cabang mana pun"),
                        tanggal=tugas.x_tanggal or "-",
                    )
                )

    @api.constrains("x_jadwal_mulai", "x_jadwal_selesai")
    def _check_jadwal(self):
        for tugas in self:
            if (
                tugas.x_jadwal_mulai
                and tugas.x_jadwal_selesai
                and tugas.x_jadwal_selesai < tugas.x_jadwal_mulai
            ):
                raise ValidationError(
                    _("Jadwal selesai tidak boleh lebih awal dari jadwal mulai.")
                )

    @api.onchange("x_tahap", "x_id_pesanan")
    def _onchange_nama_tugas(self):
        if self.x_jenis_cloudlaundry == "operasional" and self.x_tahap and self.x_id_pesanan:
            tahap = dict(self._fields["x_tahap"].selection)[self.x_tahap]
            self.name = _(
                "%(tahap)s pesanan %(pesanan)s",
                tahap=tahap,
                pesanan=self.x_id_pesanan.name,
            )

    @api.model_create_multi
    def create(self, vals_list):
        # Tugas operasional selalu masuk proyek "Operasional CloudLaundry" agar
        # terlihat oleh semua karyawan (aturan visibilitas project.task).
        proyek = self.env.ref(
            "cloudlaundry.project_operasional", raise_if_not_found=False
        )
        for vals in vals_list:
            if (
                proyek
                and vals.get("x_jenis_cloudlaundry") == "operasional"
                and not vals.get("project_id")
            ):
                vals["project_id"] = proyek.id
        return super().create(vals_list)

    def buatTugas(self):
        pass

    def ubahStatus(self, status_baru):
        for tugas in self:
            asal = TRANSISI_STATUS_TUGAS.get(status_baru)
            if tugas.x_status != asal:
                label = dict(self._fields["x_status"].selection)
                raise UserError(
                    _(
                        "Tugas '%(nama)s' tidak dapat diubah dari %(dari)s ke %(ke)s.",
                        nama=tugas.name,
                        dari=label.get(tugas.x_status),
                        ke=label.get(status_baru),
                    )
                )
            if status_baru == "dikerjakan" and not tugas.x_id_pic:
                raise UserError(
                    _("Tentukan PIC sebelum tugas '%(nama)s' dikerjakan.", nama=tugas.name)
                )
        self.write({"x_status": status_baru})

    def mulaiKerjakan(self):
        self.ubahStatus("dikerjakan")

    def tandaiSelesai(self):
        self.ubahStatus("selesai")

    def cekTertunda(self):
        return self.filtered("x_tertunda")

    def cekDobel(self):
        return self.filtered("x_dobel")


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
