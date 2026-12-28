from odoo import api, models
from odoo.exceptions import ValidationError

from .management_common import COST_ACCOUNT_TYPES, PLAN_ALIASES, get_plan_role


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.constrains('analytic_distribution', 'account_id', 'display_type')
    def _check_rewise_required_cost_analytics(self):
        plan_model = self.env['account.analytic.plan'].sudo()
        root_plans = plan_model.search([('parent_id', '=', False)])
        plan_names = {(plan.name or '').strip().casefold() for plan in root_plans}
        configured_roles = {
            role for role, aliases in PLAN_ALIASES.items()
            if plan_names & aliases
        }
        if not {'department', 'cost_item'}.issubset(configured_roles):
            return

        technical_types = {
            'line_section', 'line_subsection', 'line_note',
            'payment_term', 'tax', 'cogs', 'non_deductible_tax',
        }
        for line in self:
            if (
                line.account_id.account_type not in COST_ACCOUNT_TYPES
                or line.account_id.account_type == 'income_other'
                or line.display_type in technical_types
                or line.move_id.state == 'cancel'
            ):
                continue
            has_required_pair = False
            for key in (line.analytic_distribution or {}):
                if key == '__update__':
                    continue
                accounts = self.env['account.analytic.account'].sudo().browse(
                    int(account_id) for account_id in key.split(',')
                ).exists()
                roles = {get_plan_role(account) for account in accounts}
                if {'department', 'cost_item'}.issubset(roles):
                    has_required_pair = True
                    break
            if not has_required_pair:
                document = (
                    line.move_id.name
                    if line.move_id.name != '/'
                    else self.env._('New document')
                )
                raise ValidationError(self.env._(
                    '%(document)s: expense line "%(line)s" must have both a department '
                    'and a cost item in its analytic distribution.',
                    document=document,
                    line=line.name or line.product_id.name or '',
                ))
