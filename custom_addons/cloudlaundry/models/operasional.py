import csv
import io
from datetime import timedelta

from odoo import _, api, fields, models, tools
from odoo.exceptions import UserError, ValidationError

from .master_data import ZONA_WAKTU_DEFAULT, hari_ini_lokal, waktu_lokal

# Urutan status tugas yang sah: belum_mulai -> dikerjakan -> selesai.
TRANSISI_STATUS_TUGAS = {
    "dikerjakan": "belum_mulai",
    "selesai": "dikerjakan",
}


# Tenggat kasus komplain dihitung dari waktu dicatat (FR-14).
TENGGAT_TANGGAPAN = timedelta(hours=24)
TENGGAT_SELESAI = timedelta(hours=72)

# Urutan status kasus: baru -> ditanggapi -> dalam_penanganan ->
# (cuci_ulang) -> selesai. Kunci = status tujuan, nilai = status asal yang sah.
TRANSISI_STATUS_KOMPLAIN = {
    "ditanggapi": ("baru",),
    "dalam_penanganan": ("ditanggapi",),
    "cuci_ulang": ("dalam_penanganan",),
    "selesai": ("dalam_penanganan", "cuci_ulang"),
}

# Nilai nama yang dianggap "belum bernomor" pada kasus komplain baru.
NAMA_KASUS_SEMENTARA = ("/", "Baru")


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
    # Sengaja tanpa @api.model: tombol di header list selalu mengirim daftar
    # id terpilih (boleh kosong), yang Odoo jadikan self untuk method biasa.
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

    @api.model
    def rekapPeriode(self, tanggal_awal, tanggal_akhir, cabang=None):
        # Ringkasan per karyawan dari rekap harian (FR-19).
        self.env.flush_all()
        domain = [("x_tanggal", ">=", tanggal_awal), ("x_tanggal", "<=", tanggal_akhir)]
        if cabang:
            domain.append(("x_id_cabang", "=", cabang.id))
        grup = self.env["cloudlaundry.rekap_kehadiran"]._read_group(
            domain,
            groupby=["x_id_karyawan"],
            aggregates=[
                "x_hari_hadir:sum",
                "x_jam_kerja:sum",
                "x_jumlah_terlambat:sum",
                "x_menit_terlambat:sum",
            ],
            order="x_id_karyawan",
        )
        return [
            {
                "karyawan": karyawan,
                "hari_hadir": hari_hadir,
                "jam_kerja": jam_kerja,
                "jumlah_terlambat": jumlah_terlambat,
                "menit_terlambat": menit_terlambat,
            }
            for karyawan, hari_hadir, jam_kerja, jumlah_terlambat, menit_terlambat in grup
        ]

    @api.model
    def eksporRekap(self, tanggal_awal, tanggal_akhir, cabang=None):
        # Buat file CSV dari rekapPeriode lalu kembalikan aksi unduh.
        berkas = io.StringIO()
        penulis = csv.writer(berkas)
        penulis.writerow(
            [
                "Karyawan",
                "Cabang",
                "Hari Hadir",
                "Jam Kerja",
                "Jumlah Terlambat",
                "Total Menit Terlambat",
            ]
        )
        for baris in self.rekapPeriode(tanggal_awal, tanggal_akhir, cabang):
            karyawan = baris["karyawan"]
            penulis.writerow(
                [
                    karyawan.name,
                    karyawan.x_id_cabang.name or "",
                    baris["hari_hadir"],
                    f"{baris['jam_kerja']:.2f}",
                    baris["jumlah_terlambat"],
                    baris["menit_terlambat"],
                ]
            )
        nama_berkas = "rekap_kehadiran_%s_%s%s.csv" % (
            tanggal_awal,
            tanggal_akhir,
            f"_{cabang.code}" if cabang else "",
        )
        # utf-8-sig menambahkan BOM agar Excel membaca huruf dengan benar.
        lampiran = self.env["ir.attachment"].create(
            {
                "name": nama_berkas,
                "raw": berkas.getvalue().encode("utf-8-sig"),
                "mimetype": "text/csv",
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{lampiran.id}?download=true",
            "target": "self",
        }


class RekapKehadiran(models.Model):
    # Laporan baca-saja berbasis SQL view: satu baris per karyawan per hari.
    # Check-in berulang di hari yang sama digabung; keterlambatan dihitung dari
    # check-in pertama dibandingkan jam masuk cabang.
    _name = "cloudlaundry.rekap_kehadiran"
    _description = "Rekap Kehadiran Harian"
    _auto = False
    _order = "x_tanggal desc, x_id_karyawan"

    x_id_karyawan = fields.Many2one("hr.employee", string="Karyawan", readonly=True)
    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang", readonly=True)
    x_tanggal = fields.Date(string="Tanggal", readonly=True)
    x_check_in_pertama = fields.Datetime(string="Check In Pertama", readonly=True)
    x_check_out_terakhir = fields.Datetime(string="Check Out Terakhir", readonly=True)
    x_hari_hadir = fields.Integer(string="Hari Hadir", readonly=True)
    x_jam_kerja = fields.Float(string="Jam Kerja", readonly=True)
    x_terlambat = fields.Boolean(string="Terlambat", readonly=True)
    x_jumlah_terlambat = fields.Integer(string="Jumlah Terlambat", readonly=True)
    x_menit_terlambat = fields.Integer(string="Menit Terlambat", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(
            f"""
            CREATE OR REPLACE VIEW {self._table} AS (
                WITH harian AS (
                    SELECT
                        MIN(a.id) AS id,
                        a.employee_id,
                        (a.check_in AT TIME ZONE 'UTC' AT TIME ZONE %(zona)s)::date AS tanggal,
                        (ARRAY_AGG(a.x_id_cabang ORDER BY a.check_in))[1] AS cabang_id,
                        MIN(a.check_in) AS check_in_pertama,
                        MAX(a.check_out) AS check_out_terakhir,
                        SUM(COALESCE(a.worked_hours, 0)) AS jam_kerja
                    FROM hr_attendance a
                    GROUP BY a.employee_id, tanggal
                )
                SELECT
                    h.id,
                    h.employee_id AS x_id_karyawan,
                    h.cabang_id AS x_id_cabang,
                    h.tanggal AS x_tanggal,
                    h.check_in_pertama AS x_check_in_pertama,
                    h.check_out_terakhir AS x_check_out_terakhir,
                    1 AS x_hari_hadir,
                    h.jam_kerja AS x_jam_kerja,
                    telat.menit > 0 AS x_terlambat,
                    CASE WHEN telat.menit > 0 THEN 1 ELSE 0 END AS x_jumlah_terlambat,
                    telat.menit AS x_menit_terlambat
                FROM harian h
                LEFT JOIN stock_warehouse w ON w.id = h.cabang_id
                CROSS JOIN LATERAL (
                    SELECT GREATEST(0, FLOOR(EXTRACT(EPOCH FROM (
                        (h.check_in_pertama AT TIME ZONE 'UTC' AT TIME ZONE %(zona)s)
                        - (h.tanggal + make_interval(
                            mins => ROUND(COALESCE(w.x_jam_masuk, 8.0) * 60)::int))
                    )) / 60))::int AS menit
                ) telat
            )
            """,
            {"zona": ZONA_WAKTU_DEFAULT},
        )


class EksporRekapKehadiran(models.TransientModel):
    # Wizard HR: pilih periode dan cabang, lalu unduh CSV rekap.
    _name = "cloudlaundry.ekspor_rekap_kehadiran"
    _description = "Ekspor Rekap Kehadiran"

    x_tanggal_awal = fields.Date(
        string="Dari Tanggal",
        required=True,
        default=lambda self: hari_ini_lokal(self.env).replace(day=1),
    )
    x_tanggal_akhir = fields.Date(
        string="Sampai Tanggal",
        required=True,
        default=lambda self: hari_ini_lokal(self.env),
    )
    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang")

    @api.constrains("x_tanggal_awal", "x_tanggal_akhir")
    def _check_periode(self):
        for wizard in self:
            if wizard.x_tanggal_akhir < wizard.x_tanggal_awal:
                raise ValidationError(
                    _("Tanggal akhir tidak boleh lebih awal dari tanggal awal.")
                )

    def eksporCsv(self):
        self.ensure_one()
        return self.env["hr.attendance"].eksporRekap(
            self.x_tanggal_awal, self.x_tanggal_akhir, self.x_id_cabang
        )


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
        tracking=True,
        group_expand="_expand_x_status_komplain",
    )
    x_id_pesanan = fields.Many2one(
        "sale.order",
        string="Pesanan Komplain",
        ondelete="set null",
        index=True,
    )
    x_id_pic_komplain = fields.Many2one(
        "hr.employee", string="PIC Komplain", tracking=True
    )
    x_id_pencatat = fields.Many2one("res.users", string="Pencatat")
    x_lampiran_ids = fields.Many2many(
        "ir.attachment",
        "cloudlaundry_komplain_attachment_rel",
        "task_id",
        "attachment_id",
        string="Lampiran Komplain",
    )
    x_foto_pesanan_ids = fields.One2many(
        related="x_id_pesanan.x_foto_barang_ids",
        string="Foto Barang Pesanan",
        readonly=True,
    )
    x_waktu_dicatat = fields.Datetime(string="Waktu Dicatat")
    x_tenggat_tanggapan = fields.Datetime(string="Tenggat Tanggapan")
    x_tenggat_selesai = fields.Datetime(string="Tenggat Selesai")
    x_hasil_penyelesaian = fields.Text(string="Hasil Penyelesaian")
    x_terlambat = fields.Boolean(string="Terlambat", tracking=True)
    # Tetap True walau status sudah Selesai, agar rekap cuci ulang (FR-15)
    # tidak hilang setelah kasus ditutup.
    x_pernah_cuci_ulang = fields.Boolean(
        string="Pernah Cuci Ulang", readonly=True, copy=False
    )

    def _expand_x_status_komplain(self, values, domain, order):
        # Kolom kanban untuk kelima status selalu tampil walau kosong.
        return [kunci for kunci, _label in self._fields["x_status_komplain"].selection]

    @api.model
    def _nomor_kasus_baru(self):
        # Nomor diambil dari sequence tahunan. Nomor yang sudah dipakai (mis.
        # data demo KMP-2026-001 s.d. 006) dilewati agar nomor kasus tetap unik.
        urutan = self.env["ir.sequence"].sudo()
        tugas = self.env["project.task"].sudo().with_context(active_test=False)
        tanggal = hari_ini_lokal(self.env)
        while True:
            nomor = urutan.next_by_code(
                "cloudlaundry.komplain", sequence_date=tanggal
            )
            if not nomor:
                raise UserError(
                    _("Urutan nomor kasus komplain belum terpasang.")
                )
            if not tugas.search_count([("name", "=", nomor)]):
                return nomor

    @api.model
    def _hitung_tenggat(self, waktu_dicatat):
        waktu = fields.Datetime.to_datetime(waktu_dicatat)
        return waktu + TENGGAT_TANGGAPAN, waktu + TENGGAT_SELESAI

    @api.model_create_multi
    def create(self, vals_list):
        jenis_bawaan = self.env.context.get("default_x_jenis_cloudlaundry")
        proyek = self.env.ref(
            "cloudlaundry.project_komplain", raise_if_not_found=False
        )
        for vals in vals_list:
            jenis = vals.get("x_jenis_cloudlaundry", jenis_bawaan)
            if jenis == "komplain":
                nama = vals.get("name")
                if not nama or nama in NAMA_KASUS_SEMENTARA:
                    vals["name"] = self._nomor_kasus_baru()
                if not vals.get("x_waktu_dicatat"):
                    vals["x_waktu_dicatat"] = fields.Datetime.now()
                if not vals.get("x_id_pencatat"):
                    vals["x_id_pencatat"] = self.env.uid
                if proyek and not vals.get("project_id"):
                    vals["project_id"] = proyek.id
                if not vals.get("x_id_cabang") and vals.get("x_id_pesanan"):
                    cabang_pesanan = (
                        self.env["sale.order"]
                        .sudo()
                        .browse(vals["x_id_pesanan"])
                        .warehouse_id
                    )
                    if cabang_pesanan:
                        vals["x_id_cabang"] = cabang_pesanan.id
                tanggapan, selesai = self._hitung_tenggat(vals["x_waktu_dicatat"])
                if not vals.get("x_tenggat_tanggapan"):
                    vals["x_tenggat_tanggapan"] = tanggapan
                if not vals.get("x_tenggat_selesai"):
                    vals["x_tenggat_selesai"] = selesai
            if vals.get("x_status_komplain") == "cuci_ulang":
                vals["x_pernah_cuci_ulang"] = True
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("x_status_komplain") == "cuci_ulang":
            vals = dict(vals, x_pernah_cuci_ulang=True)
        return super().write(vals)

    @api.constrains("x_jenis_cloudlaundry", "x_id_pesanan")
    def _check_pesanan_komplain(self):
        for kasus in self:
            if kasus.x_jenis_cloudlaundry == "komplain" and not kasus.x_id_pesanan:
                raise ValidationError(
                    _(
                        "Kasus komplain %(nomor)s harus ditautkan ke pesanan.",
                        nomor=kasus.name,
                    )
                )

    @api.model
    def buatKasus(self, vals):
        return self.create(dict(vals, x_jenis_cloudlaundry="komplain"))

    def tetapkanPIC(self, karyawan=None):
        if not karyawan:
            raise UserError(_("Pilih karyawan yang menjadi PIC komplain."))
        for kasus in self:
            if kasus.x_status_komplain == "selesai":
                raise UserError(
                    _(
                        "Kasus %(nomor)s sudah selesai, PIC tidak dapat diubah.",
                        nomor=kasus.name,
                    )
                )
        self.write({"x_id_pic_komplain": karyawan.id})
        return True

    def perbaruiStatus(self, status_baru=None):
        label = dict(self._fields["x_status_komplain"].selection)
        if status_baru not in label:
            raise UserError(_("Status komplain tidak valid."))
        for kasus in self:
            if kasus.x_status_komplain not in TRANSISI_STATUS_KOMPLAIN.get(
                status_baru, ()
            ):
                raise UserError(
                    _(
                        "Kasus %(nomor)s tidak dapat diubah dari %(dari)s ke %(ke)s.",
                        nomor=kasus.name,
                        dari=label.get(kasus.x_status_komplain),
                        ke=label[status_baru],
                    )
                )
            if not kasus.x_id_pic_komplain:
                raise UserError(
                    _("Tetapkan PIC sebelum memproses kasus %(nomor)s.", nomor=kasus.name)
                )
            if status_baru == "selesai" and not (kasus.x_hasil_penyelesaian or "").strip():
                raise UserError(
                    _(
                        "Isi hasil penyelesaian sebelum kasus %(nomor)s diselesaikan.",
                        nomor=kasus.name,
                    )
                )
        self.cekTerlambat()
        self.write({"x_status_komplain": status_baru})
        if status_baru == "cuci_ulang":
            self._kembalikan_pesanan_ke_dicuci()
        return True

    def _kembalikan_pesanan_ke_dicuci(self):
        # Pesanan yang sudah Selesai kembali ke tahap Dicuci lewat aksi cuci
        # ulang milik pesanan (urutan tahap dan riwayat tahap tetap terjaga).
        for kasus in self:
            pesanan = kasus.x_id_pesanan.sudo()
            if pesanan.x_tahap == "selesai":
                pesanan.action_cuci_ulang()
                pesanan.message_post(
                    body=_(
                        "Pesanan dikembalikan ke tahap Dicuci karena kasus "
                        "komplain %(nomor)s berstatus Cuci Ulang.",
                        nomor=kasus.name,
                    )
                )
            else:
                kasus.message_post(
                    body=_(
                        "Pesanan %(pesanan)s sedang berada di tahap %(tahap)s, "
                        "jadi tahapnya tidak diubah.",
                        pesanan=pesanan.name,
                        tahap=dict(pesanan._fields["x_tahap"].selection).get(
                            pesanan.x_tahap, pesanan.x_tahap
                        ),
                    )
                )

    def action_tanggapi(self):
        return self.perbaruiStatus("ditanggapi")

    def action_tangani(self):
        return self.perbaruiStatus("dalam_penanganan")

    def action_cuci_ulang(self):
        return self.perbaruiStatus("cuci_ulang")

    def action_selesaikan(self):
        return self.perbaruiStatus("selesai")

    def _terlambat_pada(self, waktu):
        # Terlambat bila belum ditanggapi melewati tenggat tanggapan, atau
        # belum selesai melewati tenggat penyelesaian.
        self.ensure_one()
        if (
            self.x_status_komplain == "baru"
            and self.x_tenggat_tanggapan
            and waktu > self.x_tenggat_tanggapan
        ):
            return True
        return bool(
            self.x_status_komplain != "selesai"
            and self.x_tenggat_selesai
            and waktu > self.x_tenggat_selesai
        )

    def cekTerlambat(self):
        # Penanda bersifat tetap: sekali True tidak kembali False walau kasus
        # kemudian ditanggapi atau diselesaikan, agar rekap tidak hilang.
        sekarang = fields.Datetime.now()
        terlambat = self.filtered(
            lambda k: k.x_jenis_cloudlaundry == "komplain"
            and (k.x_terlambat or k._terlambat_pada(sekarang))
        )
        baru_terlambat = terlambat.filtered(lambda k: not k.x_terlambat)
        if baru_terlambat:
            baru_terlambat.write({"x_terlambat": True})
        return terlambat

    @api.model
    def cron_cek_terlambat(self):
        self.search(
            [
                ("x_jenis_cloudlaundry", "=", "komplain"),
                ("x_terlambat", "=", False),
                ("x_status_komplain", "!=", "selesai"),
            ]
        ).cekTerlambat()

    def rekapKomplain(self):
        pass