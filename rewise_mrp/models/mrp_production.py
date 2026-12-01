from odoo import _, api, fields, models
from odoo.exceptions import UserError


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    is_manual_date = fields.Boolean(
        string="Set Date Manually",
        default=False,
        copy=False,
        help="If enabled, the manufacturing order and all its related documents "
             "are posted with the Actual Production Date instead of the current date.",
    )
    actual_production_date = fields.Datetime(
        string="Actual Production Date",
        copy=False,
        help="Date used to post the manufacturing order, its stock moves, "
             "valuation and journal entries when Set Date Manually is enabled.",
    )

    @api.onchange("is_manual_date")
    def _onchange_is_manual_date(self) -> None:
        """
        Method: Prefill the actual production date with the current date when the option is enabled.
        """
        for production_id in self:
            if production_id.is_manual_date and not production_id.actual_production_date:
                production_id.actual_production_date = fields.Datetime.now()

    def button_mark_done(self):
        for production_id in self:
            if production_id.is_manual_date and not production_id.actual_production_date:
                raise UserError(
                    _("Please set the Actual Production Date before finishing %s.")
                    % production_id.name
                )

        action = None
        for production_id in self:
            if production_id.is_manual_date:
                result = production_id._button_mark_done_with_actual_date()
            else:
                result = super(MrpProduction, production_id).button_mark_done()
            if result is not True and action is None:
                action = result
        return action if action is not None else True

    def _button_mark_done_with_actual_date(self):
        """
        Method: Finish a single manufacturing order posting the whole chain with the actual date.

        The journal entries are created directly with the actual date through the
        standard "force_period_date" context key. Stock moves, move lines, quants
        and the manufacturing order dates are rewritten afterwards, because the
        standard flow hardcodes the current datetime on them.
        """
        self.ensure_one()
        operation_start = fields.Datetime.now()
        force_period_date = fields.Date.to_date(self.actual_production_date)
        result = super(
            MrpProduction,
            self.with_context(force_period_date=force_period_date),
        ).button_mark_done()
        if self.state == "done":
            self._apply_actual_production_date(operation_start)
        return result

    def _apply_actual_production_date(self, operation_start) -> None:
        """
        Method: Rewrite posting dates of a finished manufacturing order to the actual date.

        :param operation_start: moment when the finish operation started, used to find
            the quants created by this operation.
        """
        self.ensure_one()
        backdate = self.actual_production_date
        move_ids = (self.move_raw_ids | self.move_finished_ids).filtered(
            lambda stock_move_id: stock_move_id.state == "done"
        )
        move_ids.write({"date": backdate})
        move_ids.move_line_ids.write({"date": backdate})
        self._backdate_produced_quants(operation_start)
        # force_date allows changing dates of a done manufacturing order
        self.with_context(force_date=True).write({
            "date_start": backdate,
            "date_finished": backdate,
        })
        self.message_post(
            body=_("Posted with the manual production date: %s") % backdate,
        )

    def _backdate_produced_quants(self, operation_start) -> None:
        """
        Method: Backdate the incoming date of quants created by the finished product moves.

        Quants that already existed before this operation keep their original
        incoming date, so only quants touched since operation_start are updated.
        """
        self.ensure_one()
        finished_move_line_ids = self.move_finished_ids.filtered(
            lambda stock_move_id: stock_move_id.state == "done"
        ).move_line_ids
        for move_line_id in finished_move_line_ids:
            quant_ids = self.env["stock.quant"].search([
                ("product_id", "=", move_line_id.product_id.id),
                ("location_id", "=", move_line_id.location_dest_id.id),
                ("lot_id", "=", move_line_id.lot_id.id),
                ("in_date", ">=", operation_start),
            ])
            quant_ids.sudo().write({"in_date": self.actual_production_date})
