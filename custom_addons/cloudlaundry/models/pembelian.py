from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

# Kolom supplier yang boleh diubah lewat ubahSupplier().
KOLOM_SUPPLIER = {"name", "x_narahubung", "phone", "mobile", "email", "street", "city"}


class Supplier(models.Model):
    _inherit = "res.partner"

    x_narahubung = fields.Char(string="Narahubung")

    @api.constrains("name", "supplier_rank", "parent_id")
    def _check_nama_supplier_unik(self):
        for supplier in self.filtered(
            lambda p: p.supplier_rank > 0 and not p.parent_id and p.name
        ):
            serupa = self.search_count(
                [
                    ("id", "!=", supplier.id),
                    ("supplier_rank", ">", 0),
                    ("parent_id", "=", False),
                    ("name", "=ilike", supplier.name.strip()),
                ]
            )
            if serupa:
                raise ValidationError(
                    _("Supplier %(nama)s sudah terdaftar.", nama=supplier.name)
                )

    @api.model
    def tambahSupplier(self, nama, narahubung, telepon=None, email=None, alamat=None):
        nama = (nama or "").strip()
        narahubung = (narahubung or "").strip()
        if not nama:
            raise ValidationError(_("Nama supplier wajib diisi."))
        if not narahubung:
            raise ValidationError(_("Narahubung supplier wajib diisi."))
        return self.create(
            {
                "name": nama,
                "supplier_rank": 1,
                "x_narahubung": narahubung,
                "phone": telepon,
                "email": email,
                "street": alamat,
            }
        )

    def ubahSupplier(self, **nilai):
        tidak_sah = set(nilai) - KOLOM_SUPPLIER
        if tidak_sah:
            raise UserError(
                _("Kolom supplier tidak dapat diubah: %(kolom)s.", kolom=", ".join(sorted(tidak_sah)))
            )
        if "name" in nilai and not (nilai["name"] or "").strip():
            raise ValidationError(_("Nama supplier wajib diisi."))
        self.write(nilai)
        return True


class PesananPembelian(models.Model):
    _inherit = "purchase.order"

    x_id_cabang = fields.Many2one("stock.warehouse", string="Cabang")

    def buatPO(self):
        pass

    def konfirmasiPO(self):
        pass

    def terimaBarang(self):
        pass

    def rekapPembelian(self):
        pass


class DetailPembelian(models.Model):
    _inherit = "purchase.order.line"

    def tambahItem(self):
        pass

    def riwayatHarga(self):
        pass
