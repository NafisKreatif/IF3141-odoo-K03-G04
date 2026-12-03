import base64
import csv
import io
import re

from odoo import Command, _, fields, models
from odoo.exceptions import UserError

KOLOM_HEADER = {
    "pelanggan": ["nama", "no_whatsapp", "alamat_jemput"],
    "layanan": ["nama_layanan", "jenis", "satuan", "tarif"],
}

KOLOM_WAJIB_ISI = {
    "pelanggan": ["nama", "no_whatsapp"],
    "layanan": ["nama_layanan", "jenis", "satuan", "tarif"],
}

UOM_SATUAN = {
    "kg": "uom.product_uom_kgm",
    "pcs": "uom.product_uom_unit",
}

PANJANG_RINGKASAN = 120


class ImporAturKuliner(models.TransientModel):
    _name = "cloudlaundry.impor_atur_kuliner"
    _description = "Impor Data Atur Kuliner"

    x_jenis_data = fields.Selection(
        [("pelanggan", "Pelanggan"), ("layanan", "Layanan")],
        string="Jenis Data",
        required=True,
        default="pelanggan",
    )
    x_berkas = fields.Binary(string="Berkas CSV", required=True, attachment=False)
    x_nama_berkas = fields.Char(string="Nama Berkas")
    x_status = fields.Selection(
        [("draf", "Unggah Berkas"), ("selesai", "Hasil Impor")],
        string="Status",
        default="draf",
        readonly=True,
    )
    x_jumlah_berhasil = fields.Integer(string="Baris Berhasil", readonly=True)
    x_jumlah_gagal = fields.Integer(string="Baris Gagal", readonly=True)
    x_baris_gagal_ids = fields.One2many(
        "cloudlaundry.impor_atur_kuliner_baris",
        "x_id_impor",
        string="Rincian Baris Gagal",
        readonly=True,
    )

    def prosesImpor(self):
        self.ensure_one()
        pemisah, daftar_baris = self._baca_csv()
        buat = (
            self._buat_pelanggan
            if self.x_jenis_data == "pelanggan"
            else self._buat_layanan
        )
        berhasil = 0
        gagal = []
        for nomor, sel, data in daftar_baris:
            if not any(nilai.strip() for nilai in sel):
                continue
            try:
                with self.env.cr.savepoint():
                    self._cek_isi_wajib(data)
                    buat(data)
            except UserError as galat:
                gagal.append(
                    Command.create(
                        {
                            "x_nomor_baris": nomor,
                            "x_isi": self._ringkas(sel, pemisah),
                            "x_alasan": galat.args[0],
                        }
                    )
                )
            else:
                berhasil += 1
        self.write(
            {
                "x_status": "selesai",
                "x_jumlah_berhasil": berhasil,
                "x_jumlah_gagal": len(gagal),
                "x_baris_gagal_ids": gagal,
            }
        )
        return True

    def imporLagi(self):
        aksi = self.env["ir.actions.act_window"]._for_xml_id(
            "cloudlaundry.action_cloudlaundry_import"
        )
        aksi["target"] = "main"
        return aksi

    def _baca_csv(self):
        try:
            teks = base64.b64decode(self.x_berkas or b"").decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UserError(
                _("Berkas harus berupa CSV dengan encoding UTF-8.")
            ) from None
        baris_pertama = teks.split("\n", 1)[0]
        pemisah = ";" if baris_pertama.count(";") > baris_pertama.count(",") else ","
        pembaca = csv.reader(io.StringIO(teks, newline=""), delimiter=pemisah)
        try:
            header = next(pembaca, [])
            indeks = {}
            for posisi, nama in enumerate(header):
                indeks.setdefault(nama.strip().lower(), posisi)
            semua = KOLOM_HEADER[self.x_jenis_data]
            hilang = [kolom for kolom in semua if kolom not in indeks]
            if hilang:
                raise UserError(
                    _(
                        "Impor dibatalkan. Kolom wajib tidak ditemukan: %(hilang)s. "
                        "Header yang diperlukan untuk data %(jenis)s: %(semua)s.",
                        hilang=", ".join(hilang),
                        jenis=self.x_jenis_data,
                        semua=", ".join(semua),
                    )
                )
            daftar_baris = []
            for sel in pembaca:
                data = {
                    kolom: sel[posisi].strip() if posisi < len(sel) else ""
                    for kolom, posisi in indeks.items()
                }
                daftar_baris.append((pembaca.line_num, sel, data))
        except csv.Error as galat:
            raise UserError(
                _("Format CSV tidak dapat dibaca: %(galat)s", galat=galat)
            ) from None
        return pemisah, daftar_baris

    def _cek_isi_wajib(self, data):
        kosong = [k for k in KOLOM_WAJIB_ISI[self.x_jenis_data] if not data.get(k)]
        if kosong:
            raise UserError(
                _("Kolom wajib kosong: %(kolom)s.", kolom=", ".join(kosong))
            )

    def _buat_pelanggan(self, data):
        self.env["res.partner"].create(
            {
                "name": data["nama"],
                "x_no_whatsapp": data["no_whatsapp"],
                "x_alamat_jemput": data["alamat_jemput"] or False,
                "customer_rank": 1,
            }
        )

    def _buat_layanan(self, data):
        Layanan = self.env["product.template"]
        nama = data["nama_layanan"]
        jenis = self._nilai_pilihan(Layanan, "x_jenis_layanan", data["jenis"], "jenis")
        satuan = self._nilai_pilihan(Layanan, "x_satuan_harga", data["satuan"], "satuan")
        tarif = self._angka(data["tarif"], "tarif")
        durasi = (
            self._angka(data["durasi_jam"], "durasi_jam")
            if data.get("durasi_jam")
            else 0.0
        )
        if durasi < 0:
            raise UserError(_("Nilai durasi_jam tidak boleh negatif."))
        sejenis = Layanan.with_context(active_test=False).search(
            [("name", "ilike", nama), ("x_jenis_layanan", "!=", False)]
        )
        if any(layanan.name.strip().lower() == nama.lower() for layanan in sejenis):
            raise UserError(_("Layanan %(nama)s sudah ada.", nama=nama))
        uom = self.env.ref(UOM_SATUAN[satuan])
        Layanan.create(
            {
                "name": nama,
                "detailed_type": "service",
                "uom_id": uom.id,
                "uom_po_id": uom.id,
                "list_price": tarif,
                "x_jenis_layanan": jenis,
                "x_satuan_harga": satuan,
                "x_durasi_jam": durasi,
            }
        )

    def _nilai_pilihan(self, model, nama_field, nilai, kolom):
        pilihan = model._fields[nama_field]._description_selection(self.env)
        peta = {}
        for kunci, label in pilihan:
            peta[kunci.lower()] = kunci
            peta[label.lower()] = kunci
        kunci = peta.get(nilai.lower())
        if not kunci:
            raise UserError(
                _(
                    "Nilai %(kolom)s '%(nilai)s' tidak dikenal. Pilihan: %(pilihan)s.",
                    kolom=kolom,
                    nilai=nilai,
                    pilihan=", ".join(k for k, _label in pilihan),
                )
            )
        return kunci

    def _angka(self, nilai, kolom):
        teks = re.sub(r"^rp\.?", "", nilai.strip(), flags=re.IGNORECASE)
        teks = teks.replace(" ", "")
        if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", teks):
            teks = teks.replace(".", "").replace(",", ".")
        else:
            teks = teks.replace(",", ".")
        if not re.fullmatch(r"-?\d+(\.\d+)?", teks):
            raise UserError(
                _(
                    "Nilai %(kolom)s '%(nilai)s' bukan angka yang valid.",
                    kolom=kolom,
                    nilai=nilai,
                )
            )
        return float(teks)

    @staticmethod
    def _ringkas(sel, pemisah):
        teks = pemisah.join(nilai.strip() for nilai in sel)
        if len(teks) > PANJANG_RINGKASAN:
            return teks[: PANJANG_RINGKASAN - 3] + "..."
        return teks


class BarisImporAturKuliner(models.TransientModel):
    _name = "cloudlaundry.impor_atur_kuliner_baris"
    _description = "Baris Gagal Impor Atur Kuliner"
    _order = "x_nomor_baris"

    x_id_impor = fields.Many2one(
        "cloudlaundry.impor_atur_kuliner", required=True, ondelete="cascade"
    )
    x_nomor_baris = fields.Integer(string="Baris")
    x_isi = fields.Char(string="Isi Baris")
    x_alasan = fields.Char(string="Alasan")
