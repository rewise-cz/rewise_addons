from odoo import api, fields, models
from odoo.exceptions import ValidationError


class AccountAnalyticAccount(models.Model):
    _inherit = 'account.analytic.account'

    parent_id = fields.Many2one(
        'account.analytic.account',
        string='Parent',
        index='btree_not_null',
        ondelete='set null',
        check_company=True,
        domain="[('id', '!=', id), ('root_plan_id', '=', root_plan_id)]",
        help='One parent analytic account for the Department 1–Department 6 hierarchy.',
    )

    @api.constrains('parent_id')
    def _check_rewise_parent_cycle(self):
        for account in self:
            seen = {account.id}
            parent = account.parent_id
            while parent:
                if parent.id in seen:
                    raise ValidationError(self.env._('The analytic account hierarchy cannot contain cycles.'))
                seen.add(parent.id)
                parent = parent.parent_id
