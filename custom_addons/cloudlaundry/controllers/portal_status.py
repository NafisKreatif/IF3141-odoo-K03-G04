from odoo import http
from odoo.http import request


class PortalStatusController(http.Controller):
    @http.route(
        "/cloudlaundry/status/<string:token>",
        type="http",
        auth="public",
        website=True,
        sitemap=False,
        methods=["GET"],
    )
    def status_pesanan(self, token, **kwargs):
        order = (
            request.env["sale.order"]
            .sudo()
            .search([("x_token_portal", "=", token)], limit=1)
        )
        if not order:
            return request.render(
                "cloudlaundry.portal_status_not_found",
                {},
                status=404,
            )
        status_data = order.tampilkanStatusPortal()
        return request.render(
            "cloudlaundry.portal_status_page",
            {"status": status_data},
        )
