from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .master_data import zona_waktu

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

    x_id_cabang = fields.Many2one(
        "stock.warehouse",
        string="Cabang",
        default=lambda self: self._default_cabang(),
    )
    x_status_pembelian = fields.Selection(
        [
            ("draf", "Draf"),
            ("dipesan", "Dipesan"),
            ("diterima", "Diterima"),
            ("batal", "Dibatalkan"),
        ],
        string="Status Pembelian",
        compute="_compute_x_status_pembelian",
        store=True,
    )

    @api.model
    def _default_cabang(self):
        return (
            self.env["hr.employee"]
            .sudo()
            .search([("user_id", "=", self.env.uid)], limit=1)
            .x_id_cabang
        )

    @api.depends("state", "picking_ids.state")
    def _compute_x_status_pembelian(self):
        for po in self:
            if po.state == "cancel":
                po.x_status_pembelian = "batal"
            elif po.state in ("draft", "sent", "to approve"):
                po.x_status_pembelian = "draf"
            else:
                penerimaan = po.picking_ids.filtered(lambda p: p.state != "cancel")
                if penerimaan and all(p.state == "done" for p in penerimaan):
                    po.x_status_pembelian = "diterima"
                else:
                    po.x_status_pembelian = "dipesan"

    @api.onchange("x_id_cabang")
    def _onchange_x_id_cabang(self):
        if self.x_id_cabang:
            self.picking_type_id = self.x_id_cabang.in_type_id

    @api.model_create_multi
    def create(self, vals_list):
        Gudang = self.env["stock.warehouse"]
        Tipe = self.env["stock.picking.type"]
        for vals in vals_list:
            if not vals.get("x_id_cabang"):
                if vals.get("picking_type_id"):
                    vals["x_id_cabang"] = Tipe.browse(vals["picking_type_id"]).warehouse_id.id
                else:
                    vals["x_id_cabang"] = self._default_cabang().id or False
            if vals.get("x_id_cabang"):
                # Barang diterima di gudang cabang tujuan.
                vals["picking_type_id"] = Gudang.browse(vals["x_id_cabang"]).in_type_id.id
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("x_id_cabang"):
            for po in self:
                if po.state not in ("draft", "sent") and po.x_id_cabang.id != vals["x_id_cabang"]:
                    raise UserError(
                        _("Cabang PO %(nomor)s tidak dapat diubah setelah dipesan.", nomor=po.name)
                    )
            vals = dict(
                vals,
                picking_type_id=self.env["stock.warehouse"].browse(vals["x_id_cabang"]).in_type_id.id,
            )
        return super().write(vals)

    def _punya_peran_pusat(self):
        user = self.env.user
        return (
            self.env.su
            or user.has_group("cloudlaundry.group_cloudlaundry_finance")
            or user.has_group("cloudlaundry.group_cloudlaundry_admin_sistem")
            or user.has_group("base.group_system")
        )

    def _cek_hak_pesan(self):
        # Memesan ke supplier = tugas Finance (atau administrator sistem).
        if not self._punya_peran_pusat():
            raise AccessError(_("Hanya Finance yang dapat memesan ke supplier."))

    def _cek_hak_terima(self):
        # Finance dan administrator sistem semua cabang; Kepala Store hanya
        # cabangnya sendiri.
        if self._punya_peran_pusat():
            return
        user = self.env.user
        if user.has_group("cloudlaundry.group_cloudlaundry_kepala_store"):
            karyawan = (
                self.env["hr.employee"].sudo().search([("user_id", "=", user.id)], limit=1)
            )
            for po in self:
                if po.x_id_cabang != karyawan.x_id_cabang:
                    raise AccessError(
                        _("Kepala Store hanya dapat menerima barang untuk cabangnya sendiri.")
                    )
            return
        raise AccessError(_("Anda tidak berwenang menerima barang pembelian."))

    def button_confirm(self):
        # Berlaku juga untuk tombol Confirm Order bawaan Odoo.
        self._cek_hak_pesan()
        for po in self:
            if po.state in ("purchase", "done"):
                raise UserError(_("PO %(nomor)s sudah dipesan.", nomor=po.name))
            if not po.x_id_cabang:
                raise UserError(
                    _("Pilih cabang tujuan untuk PO %(nomor)s.", nomor=po.name)
                )
            item = po.order_line.filtered(lambda l: not l.display_type)
            if not item:
                raise UserError(
                    _("PO %(nomor)s belum memiliki item.", nomor=po.name)
                )
            if any(l.product_qty <= 0 for l in item):
                raise UserError(
                    _("Jumlah semua item PO %(nomor)s harus lebih dari nol.", nomor=po.name)
                )
        return super(PesananPembelian, self.sudo()).button_confirm()

    def konfirmasiPO(self):
        self.button_confirm()
        return True

    @api.model
    def buatPO(self, cabang, supplier, baris, tanggal=None):
        # baris: daftar (produk, jumlah, harga); harga None = harga acuan bahan.
        if not baris:
            raise ValidationError(_("PO harus memiliki minimal satu item."))
        Item = self.env["purchase.order.line"]
        vals = {
            "partner_id": supplier.id,
            "x_id_cabang": cabang.id,
            "order_line": [
                (0, 0, Item._nilai_item(produk, jumlah, harga, supplier))
                for produk, jumlah, harga in baris
            ],
        }
        if tanggal:
            vals["date_order"] = tanggal
        return self.create(vals)

    def terimaBarang(self):
        # Menerima seluruh barang PO: stok bertambah di lokasi stok cabang tujuan.
        self._cek_hak_terima()
        for po in self:
            if po.state not in ("purchase", "done"):
                raise UserError(_("PO %(nomor)s belum dipesan.", nomor=po.name))
            penerimaan = po.picking_ids.filtered(
                lambda p: p.state not in ("done", "cancel")
            )
            if not penerimaan:
                raise UserError(
                    _("Tidak ada barang yang menunggu diterima untuk PO %(nomor)s.", nomor=po.name)
                )
            for picking in penerimaan.sudo():
                for gerakan in picking.move_ids.filtered(
                    lambda m: m.state not in ("done", "cancel")
                ):
                    gerakan.quantity = gerakan.product_uom_qty
                    gerakan.picked = True
                hasil = picking.button_validate()
                if isinstance(hasil, dict) or picking.state != "done":
                    raise UserError(
                        _("Penerimaan %(nomor)s perlu dikonfirmasi manual di Inventory.", nomor=picking.name)
                    )
        return True

    @api.model
    def muatPembelianDemo(self, konfirmasi, diterima, tambahan):
        # Memuat data demo pembelian. Hanya berjalan sekali, jadi upgrade modul
        # tidak mengulang pemesanan dan penerimaan.
        if self.sudo().search_count([("state", "in", ("purchase", "done"))]):
            return False
        ref = self.env.ref
        for xml_id in konfirmasi + diterima:
            ref(xml_id).konfirmasiPO()
        for xml_id in diterima:
            ref(xml_id).terimaBarang()
        for xml_supplier, xml_cabang, xml_bahan, jumlah, harga, tanggal in tambahan:
            po = self.buatPO(
                ref(xml_cabang),
                ref(xml_supplier),
                [(ref(xml_bahan).product_variant_id, jumlah, harga)],
                fields.Datetime.to_datetime(tanggal),
            )
            po.konfirmasiPO()
        return True

    @api.model
    def rekapPembelian(self, tanggal_awal, tanggal_akhir, cabang=None):
        # Rekap PO yang sudah dipesan per cabang dan supplier. Tanggal (date)
        # inklusif dan dihitung menurut zona waktu lokal.
        zona = zona_waktu(self.env)

        def ke_utc(tanggal):
            lokal = zona.localize(datetime.combine(tanggal, time.min))
            return lokal.astimezone(pytz.utc).replace(tzinfo=None)

        domain = [
            ("state", "in", ("purchase", "done")),
            ("date_order", ">=", ke_utc(tanggal_awal)),
            ("date_order", "<", ke_utc(tanggal_akhir + timedelta(days=1))),
        ]
        if cabang:
            domain.append(("x_id_cabang", "=", cabang.id))
        kelompok = self.read_group(
            domain, ["amount_total:sum"], ["x_id_cabang", "partner_id"], lazy=False
        )
        return [
            {
                "cabang": baris["x_id_cabang"],
                "supplier": baris["partner_id"],
                "jumlah_po": baris["__count"],
                "total": baris["amount_total"],
            }
            for baris in kelompok
        ]


class DetailPembelian(models.Model):
    _inherit = "purchase.order.line"

    @api.model
    def _nilai_item(self, produk, jumlah, harga, supplier):
        if jumlah <= 0:
            raise ValidationError(_("Jumlah item harus lebih dari nol."))
        if harga is None:
            # Harga acuan: harga terakhir dari supplier yang sama, bila ada.
            terakhir = self.riwayatHarga(produk, supplier)[:1]
            harga = terakhir.price_unit if terakhir else produk.standard_price
        return {
            "product_id": produk.id,
            "name": produk.display_name,
            "product_qty": jumlah,
            "product_uom": produk.uom_po_id.id,
            "price_unit": harga,
            "date_planned": fields.Datetime.now(),
        }

    @api.model
    def tambahItem(self, pesanan, produk, jumlah, harga=None):
        if pesanan.state not in ("draft", "sent"):
            raise UserError(_("Item hanya dapat ditambah pada PO draf."))
        nilai = self._nilai_item(produk, jumlah, harga, pesanan.partner_id)
        return self.create(dict(nilai, order_id=pesanan.id))

    @api.model
    def riwayatHarga(self, produk, supplier=None):
        # Harga dari PO yang sudah dipesan, terbaru lebih dulu.
        domain = [
            ("product_id", "=", produk.id),
            ("order_id.state", "in", ("purchase", "done")),
        ]
        if supplier:
            domain.append(("partner_id", "=", supplier.id))
        return self.search(domain).sorted(
            key=lambda baris: (baris.order_id.date_order, baris.id), reverse=True
        )
