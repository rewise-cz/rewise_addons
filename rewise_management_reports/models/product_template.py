import uuid

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    external_id = fields.Char(
        string='External ID',
        readonly=True,
        copy=False,
        index=True,
        help='Immutable product code used for 1C integration and management reporting.',
    )

    _rewise_external_id_unique = models.Constraint(
        'UNIQUE(external_id)',
        'The product external ID must be unique.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('external_id'):
                vals['external_id'] = str(uuid.uuid4())
        return super().create(vals_list)

    def write(self, vals):
        if 'external_id' in vals and not self.env.context.get('rewise_external_id_init'):
            for product in self:
                if product.external_id and vals['external_id'] != product.external_id:
                    raise ValidationError(self.env._(
                        'The product external ID cannot be changed after it has been set.'
                    ))
        return super().write(vals)
