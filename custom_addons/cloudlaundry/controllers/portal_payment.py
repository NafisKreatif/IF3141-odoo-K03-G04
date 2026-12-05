from pathlib import Path

from odoo import http
from odoo.http import request
from odoo.tools.misc import format_amount


class PortalPaymentController(http.Controller):
    def _get_order(self, token):
        return request.env["sale.order"].sudo().search(
            [("x_token_portal", "=", token)],
            limit=1,
        )

    def _get_qris_payment(self, order):
        return request.env["cloudlaundry.pembayaran"].sudo().search(
            [
                ("x_id_pesanan", "=", order.id),
                ("x_metode", "=", "qris"),
                ("x_status", "in", ["menunggu", "berhasil"]),
            ],
            order="id desc",
            limit=1,
        )

    @http.route(
        "/cloudlaundry/pembayaran/<string:token>",
        type="http",
        auth="public",
        website=True,
        sitemap=False,
        methods=["GET"],
    )
    def portal_tagihan_qris(self, token, **kwargs):
        order = self._get_order(token)
        payment = self._get_qris_payment(order) if order else False
        if not order or not payment:
            return request.render(
                "cloudlaundry.portal_payment_not_found",
                {},
                status=404,
            )

        return request.render(
            "cloudlaundry.portal_payment_page",
            {
                "token": token,
                "order_name": order.name,
                "amount_display": format_amount(
                    request.env,
                    payment.x_nominal,
                    payment.x_mata_uang_id,
                ),
                "currency_name": payment.x_mata_uang_id.name,
                "payment_status": payment.x_status,
                "order_paid": order.x_status_bayar == "lunas",
            },
        )

    @http.route(
        "/cloudlaundry/pembayaran/<string:token>/qris.png",
        type="http",
        auth="public",
        website=True,
        sitemap=False,
        methods=["GET"],
    )
    def unduh_qris(self, token, **kwargs):
        order = self._get_order(token)
        payment = self._get_qris_payment(order) if order else False
        if not order or not payment:
            return request.not_found()

        image_path = (
            Path(__file__).resolve().parent.parent / "static" / "img" / "qr.png"
        )
        with image_path.open("rb") as image_file:
            image_data = image_file.read()
        return request.make_response(
            image_data,
            headers=[
                ("Content-Type", "image/png"),
                (
                    "Content-Disposition",
                    'attachment; filename="qris-demonstrasi.png"',
                ),
                ("Content-Length", str(len(image_data))),
                ("Cache-Control", "no-store"),
            ],
        )

    @http.route(
        "/cloudlaundry/pembayaran/<string:token>/verifikasi",
        type="http",
        auth="public",
        website=True,
        sitemap=False,
        methods=["POST"],
    )
    def verifikasi_pembayaran(self, token, **kwargs):
        order = self._get_order(token)
        payment = self._get_qris_payment(order) if order else False
        if not order or not payment:
            return request.not_found()

        if order.x_status_bayar != "lunas":
            payment.verifikasiNotifikasi()
        return request.redirect(f"/cloudlaundry/pembayaran/{token}", code=303)
