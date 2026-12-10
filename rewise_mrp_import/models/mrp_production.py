from odoo import _, fields, models
from odoo.exceptions import UserError


class MrpProduction(models.Model):
    _inherit = "mrp.production"

    production_workcenter_id = fields.Many2one(
        comodel_name="mrp.workcenter",
        string="Production Work Center",
        copy=True,
        help="Production site (shop) where the order is manufactured. "
             "Filled automatically by the Excel import. Kept separate from the "
             "core workcenter_id field, which is a search-only helper in Odoo 19.",
    )

    def unlink(self):
        """Release the import lines of the deleted orders.

        A done import line blocks re-importing the same row. Deleting the
        created draft must unblock it: the line goes to error with a note,
        so a re-upload imports the row again.
        """
        line_model = self.env["mrp.production.import.line"].sudo()
        for production_id in self:
            line_id = line_model.search(
                [("production_id", "=", production_id.id)], limit=1,
            )
            if line_id:
                line_id.write({
                    "state": "error",
                    "error_text": _(
                        "Manufacturing order %s was deleted; "
                        "the row can be imported again.",
                        production_id.name,
                    ),
                })
        return super().unlink()

    def action_cancel(self):
        """Release the import lines of the cancelled orders."""
        line_model = self.env["mrp.production.import.line"].sudo()
        for production_id in self:
            line_id = line_model.search(
                [("production_id", "=", production_id.id)], limit=1,
            )
            if line_id and line_id.state == "done":
                line_id.write({
                    "state": "error",
                    "error_text": _(
                        "Manufacturing order %s was cancelled; "
                        "the row can be imported again.",
                        production_id.name,
                    ),
                })
        return super().action_cancel()

    def action_mass_produce(self):
        """Confirm and finish the selected orders.

        For each order: confirm it (when still draft) and mark it done. The
        manual production date preset by the import (rewise_mrp) drives the
        backdating of all moves and valuations. Orders that fail do not stop
        the batch: they are listed in the final notification and get a note
        in their chatter.
        """
        processable = self.filtered(
            lambda production_id: production_id.state in ("draft", "confirmed")
        )
        skipped = self - processable
        errors = []
        for production_id in processable:
            try:
                if production_id.state == "draft":
                    production_id.action_confirm()
                if not production_id.qty_producing:
                    # Presetting qty_producing manually leaves component moves
                    # unconsumed and makes button_mark_done stop on the
                    # consumption warning wizard. _set_quantities() fills both
                    # the produced and the consumed quantities instead.
                    production_id._set_quantities()
                production_id.button_mark_done()
                if production_id.state != "done":
                    raise UserError(
                        _(
                            "The order requires manual checks "
                            "(consumption or backorder warning)."
                        )
                    )
            except Exception as error:
                message = str(error)
                errors.append("%s: %s" % (production_id.name, message))
                production_id.message_post(
                    body=_("Mass production failed: %s", message),
                )
        done_count = len(processable) - len(errors)
        message_parts = [
            _("Finished: %s order(s).", done_count),
        ]
        if skipped:
            message_parts.append(
                _(
                    "Skipped (already done or cancelled): %s.",
                    ", ".join(skipped.mapped("name")),
                )
            )
        if errors:
            message_parts.append(_("Errors:"))
            message_parts.extend(errors)
        has_errors = bool(errors)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Mass production"),
                "message": "\n".join(message_parts),
                "type": "warning" if has_errors else "success",
                "sticky": has_errors,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
