from datetime import datetime, time

from odoo import _, fields, models
from odoo.exceptions import UserError


class MrpProductionImportLine(models.Model):
    _name = "mrp.production.import.line"
    _description = "Manufacturing Order Excel Import Line"
    _order = "date, id"

    import_id = fields.Many2one(
        comodel_name="mrp.production.import",
        string="Import",
        required=True,
        ondelete="cascade",
    )
    sheet_name = fields.Char(
        string="Sheet",
        readonly=True,
        help="Excel sheet name, corresponds to the production site.",
    )
    date = fields.Date(
        string="Date",
        readonly=True,
    )
    default_code = fields.Char(
        string="Reference",
        readonly=True,
        help="Internal reference of the product as written in the file.",
    )
    qty = fields.Float(
        string="Quantity",
        readonly=True,
    )
    product_id = fields.Many2one(
        comodel_name="product.product",
        string="Product",
        readonly=True,
    )
    workcenter_id = fields.Many2one(
        comodel_name="mrp.workcenter",
        string="Work Center",
        readonly=True,
    )
    production_id = fields.Many2one(
        comodel_name="mrp.production",
        string="Manufacturing Order",
        readonly=True,
    )
    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("done", "Done"),
            ("error", "Error"),
            ("skipped", "Skipped"),
        ],
        string="Status",
        default="pending",
        readonly=True,
    )
    error_text = fields.Text(
        string="Error",
        readonly=True,
        help="Error text, or the skip reason for skipped lines.",
    )

    # ------------------------------------------------------------------
    # Processing (called from the import batch job)
    # ------------------------------------------------------------------

    def _process(self) -> None:
        """
        Method: Process pending lines: find data and create draft orders.
        """
        for line_id in self:
            line_id._process_single()

    def _process_single(self) -> None:
        """
        Method: Process a single line: product, work center, BoM, draft MO.
        """
        self.ensure_one()
        product_id = self._find_product()
        workcenter_id = self._find_workcenter()
        bom_id = self._find_bom(product_id)
        production_id = self._create_production(product_id, workcenter_id, bom_id)
        self.write({
            "product_id": product_id.id,
            "workcenter_id": workcenter_id.id,
            "production_id": production_id.id,
            "state": "done",
            "error_text": False,
        })

    def _find_product(self):
        """
        Method: Find the product by the internal reference from the file.
        """
        self.ensure_one()
        product_ids = self.env["product.product"].search([
            ("default_code", "=", self.default_code),
        ])
        if not product_ids:
            raise UserError(
                _("Product with reference %s was not found.") % self.default_code
            )
        if len(product_ids) > 1:
            raise UserError(
                _("Reference %s matches several products.") % self.default_code
            )
        return product_ids[0]

    def _find_workcenter(self):
        """
        Method: Find the work center whose name matches the sheet name.
        """
        self.ensure_one()
        workcenter_ids = self.env["mrp.workcenter"].search([
            ("name", "=", self.sheet_name),
        ])
        if not workcenter_ids:
            raise UserError(
                _("Unknown production site (sheet %s).") % self.sheet_name
            )
        return workcenter_ids[0]

    def _find_bom(self, product_id):
        """
        Method: Find the bill of materials for the product.
        """
        self.ensure_one()
        bom_by_product = self.env["mrp.bom"]._bom_find(
            product_id,
            company_id=self.import_id.company_id.id,
        )
        bom_id = bom_by_product[product_id]
        if not bom_id:
            raise UserError(
                _("No bill of materials for product %s.") % product_id.display_name
            )
        return bom_id

    def _create_production(self, product_id, workcenter_id, bom_id):
        """
        Method: Create a draft manufacturing order with the manual date preset.

        The order stays in draft: the user confirms and finishes it manually.
        The manual production date (rewise_mrp) is preset, so finishing posts
        the whole document chain with the date from the file.
        """
        self.ensure_one()
        production_date = datetime.combine(self.date, time.min)
        return self.env["mrp.production"].create({
            "product_id": product_id.id,
            "product_qty": self.qty,
            "bom_id": bom_id.id,
            "date_start": production_date,
            "origin": self.import_id.name,
            "company_id": self.import_id.company_id.id,
            "production_workcenter_id": workcenter_id.id,
            "is_manual_date": True,
            "actual_production_date": production_date,
        })
