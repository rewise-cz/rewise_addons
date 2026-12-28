import base64
import io
import math
from datetime import date, datetime

import xlsxwriter

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

from ..models.management_common import COST_ACCOUNT_TYPES, get_plan_role


SALES_COLUMNS = [
    ('period', 'Period', 'date'),
    ('scenario', 'Scenario', 'text'),
    ('company', 'Company', 'text'),
    ('partner', 'Partner', 'text'),
    ('contract', 'Contract', 'text'),
    ('product', 'Product', 'text'),
    ('nom2', 'Nom2', 'text'),
    ('nom3', 'Nom3', 'text'),
    ('nom4', 'Nom4', 'text'),
    ('nom5', 'Nom5', 'text'),
    ('quantity', 'Sales Quantity', 'quantity'),
    ('revenue', 'Revenue', 'money'),
    ('cost', 'Cost', 'money'),
    ('transport', 'Transport', 'text'),
    ('retro_bonus', 'Retro Bonus', 'text'),
    ('listing', 'Listing', 'text'),
    ('advertising', 'Advertising', 'text'),
    ('advertising_mp', 'Marketplace Advertising', 'text'),
    ('warehouse', 'Warehouse', 'text'),
    ('warehouse2', 'Warehouse 2', 'text'),
    ('document', 'Document', 'text'),
    ('document_type', 'Document Type', 'text'),
    ('department1', 'Department 1', 'text'),
    ('department2', 'Department 2', 'text'),
    ('department3', 'Department 3', 'text'),
    ('department4', 'Department 4', 'text'),
    ('department5', 'Department 5', 'text'),
    ('department6', 'Department 6', 'text'),
    ('partner_code', 'Partner Code', 'text'),
    ('article', 'Article', 'text'),
    ('product_code', 'Product Code', 'text'),
]

COST_COLUMNS = [
    ('period', 'Period', 'date'),
    ('scenario', 'Scenario', 'text'),
    ('company', 'Company', 'text'),
    ('department1', 'Department 1', 'text'),
    ('department2', 'Department 2', 'text'),
    ('department3', 'Department 3', 'text'),
    ('department4', 'Department 4', 'text'),
    ('department5', 'Department 5', 'text'),
    ('department6', 'Department 6', 'text'),
    ('profit_item', 'Profit Item', 'text'),
    ('cost_item', 'Cost Item', 'text'),
    ('asset', 'Expense Item', 'text'),
    ('quantity', 'Quantity', 'text'),
    ('amount', 'Amount', 'money'),
    ('comment', 'Comment', 'text'),
    ('document', 'Document', 'text'),
    ('document_type', 'Document Type', 'text'),
    ('department_org', 'Company Department', 'text'),
    ('line_comment', 'Line Comments', 'text'),
    ('partner', 'Partner', 'text'),
    ('project', 'Project', 'text'),
    ('account', 'Account', 'text'),
]

TECHNICAL_DISPLAY_TYPES = (
    'line_section', 'line_subsection', 'line_note',
    'payment_term', 'tax', 'cogs', 'non_deductible_tax',
)


class RewiseManagementExportWizard(models.TransientModel):
    _name = 'rewise.management.export.wizard'
    _description = 'Management Reporting Excel Export'

    export_type = fields.Selection(
        selection=[
            ('sales', 'Sales'),
            ('fixed_costs', 'Fixed Costs'),
        ],
        string='Export Type',
        required=True,
        default='sales',
    )
    date_from = fields.Date(string='Date From')
    date_to = fields.Date(string='Date To')
    export_data = fields.Binary(attachment=False)
    export_filename = fields.Char()

    @api.constrains('date_from', 'date_to')
    def _check_period(self):
        for wizard in self:
            if wizard.date_from and wizard.date_to and wizard.date_from > wizard.date_to:
                raise UserError(self.env._('The start date cannot be later than the end date.'))

    def action_export(self):
        self.ensure_one()
        self._check_period()
        if not self.env.companies:
            raise UserError(self.env._('Select at least one active company.'))
        rows = self._get_sales_rows() if self.export_type == 'sales' else self._get_cost_rows()
        content, filename = self._build_xlsx(rows)
        self.write({
            'export_data': base64.b64encode(content),
            'export_filename': filename,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': f'/rewise/management/export/{self.id}',
            'target': 'self',
        }

    def _add_period_domain(self, domain, field_name):
        if self.date_from:
            domain.append((field_name, '>=', self.date_from))
        if self.date_to:
            domain.append((field_name, '<=', self.date_to))

    def _get_sales_lines(self):
        line_model = self.env['account.move.line']
        base_domain = [
            ('move_id.state', '=', 'posted'),
            ('company_id', 'in', self.env.companies.ids),
            ('display_type', '=', 'product'),
        ]
        invoice_domain = base_domain + [('move_id.move_type', 'in', ['out_invoice', 'out_refund'])]
        self._add_period_domain(invoice_domain, 'move_id.invoice_date')
        invoice_lines = line_model.search(invoice_domain)

        # Manual sales adjustments are posted to income accounts.
        manual_domain = base_domain + [
            ('move_id.move_type', '=', 'entry'),
            ('account_id.account_type', '=', 'income'),
        ]
        self._add_period_domain(manual_domain, 'date')
        manual_lines = line_model.search(manual_domain)
        return invoice_lines | manual_lines

    def _get_sales_rows(self):
        self.ensure_one()
        rows = []
        for line in self._get_sales_lines():
            analytic_allocations = self._analytic_allocations(line)
            stock_allocations = self._stock_allocations(line)
            line_rows = []
            for analytic in analytic_allocations:
                analytic_share = analytic['percent'] / 100.0
                for stock in stock_allocations:
                    share = analytic_share * stock['weight']
                    row = self._sales_base_row(line, analytic)
                    row.update({
                        'quantity': self._sales_quantity(line) * share,
                        'revenue': -line.balance * share,
                        'cost': stock['cost'] * analytic_share,
                        'warehouse': stock['warehouse'],
                    })
                    line_rows.append(row)
            self._round_allocation_rows(line_rows, line, sales=True)
            rows.extend(line_rows)
        rows.sort(key=lambda row: (
            row['period'] or date.min,
            row['company'], row['partner'], row['nom3'], row['nom2'],
            row['product'], row['document'], row['_line_id'],
        ))
        return rows

    def _sales_base_row(self, line, analytic):
        move = line.move_id
        product = line.product_id
        partner = line.partner_id or move.partner_id
        row = {
            'period': self._month_start(move.invoice_date or move.date),
            'scenario': self.env._('Actual'),
            'company': move.company_id.name or '',
            'partner': partner.name or '',
            'contract': '',
            'product': product.name or line.name or '',
            'transport': '',
            'retro_bonus': '',
            'listing': '',
            'advertising': '',
            'advertising_mp': '',
            'warehouse2': '',
            'document': move.name if move.name != '/' else '',
            'document_type': self._document_type(line),
            'partner_code': partner.external_id or '',
            'article': product.default_code or '',
            'product_code': product.product_tmpl_id.external_id or '',
            '_line_id': line.id,
        }
        row.update(self._category_values(product))
        row.update(self._department_values(analytic['department']))
        return row

    def _sales_quantity(self, line):
        sign = -1 if line.move_id.move_type == 'out_refund' or (
            line.move_id.move_type == 'entry' and line.balance > 0
        ) else 1
        return abs(line.quantity or 0.0) * sign

    def _stock_allocations(self, line):
        empty = [{'weight': 1.0, 'cost': 0.0, 'warehouse': ''}]
        if not line.sale_line_ids or not line.quantity:
            return empty
        move_type = line.move_id.move_type
        if move_type not in ('out_invoice', 'out_refund'):
            return empty

        sale_lines = line.sale_line_ids.sudo()
        all_moves = self.env['stock.move'].sudo()
        for sale_line in sale_lines:
            outgoing, incoming = sale_line._get_outgoing_incoming_moves()
            all_moves |= (outgoing if move_type == 'out_invoice' else incoming).sudo()
        moves = all_moves.filtered(lambda move: move.state == 'done').sorted(
            lambda move: (move.date or datetime.min, move.id)
        )
        if not moves:
            return empty

        uom = line.product_uom_id
        invoice_lines = self.env['account.move.line'].search([
            ('sale_line_ids', 'in', sale_lines.ids),
            ('move_id.state', '=', 'posted'),
            ('move_id.move_type', '=', move_type),
            ('display_type', '=', 'product'),
        ]).sorted(lambda item: (
            item.move_id.invoice_date or item.move_id.date or date.min,
            item.id,
        ))

        def quantity_in_uom(item):
            quantity = abs(item.quantity or 0.0)
            if uom and item.product_uom_id and item.product_uom_id != uom:
                return item.product_uom_id._compute_quantity(quantity, uom, round=False)
            return quantity

        current_key = (move_type and (line.move_id.invoice_date or line.move_id.date), line.id)
        current_start = math.fsum(
            quantity_in_uom(item)
            for item in invoice_lines
            if (item.move_id.invoice_date or item.move_id.date, item.id) < current_key
        )
        current_quantity = quantity_in_uom(line)
        if not current_quantity:
            return empty
        current_end = current_start + current_quantity
        direction = 1.0 if move_type == 'out_invoice' else -1.0

        allocations = []
        move_start = 0.0
        for move in moves:
            move_quantity = abs(move.quantity or move.product_uom_qty or 0.0)
            if uom and move.product_uom and move.product_uom != uom:
                move_quantity = move.product_uom._compute_quantity(move_quantity, uom, round=False)
            if not move_quantity:
                continue
            move_end = move_start + move_quantity
            overlap = max(0.0, min(current_end, move_end) - max(current_start, move_start))
            if overlap:
                allocations.append({
                    'weight': overlap / current_quantity,
                    'cost': (move.value or 0.0) * direction * overlap / move_quantity,
                    'warehouse': self._move_warehouse_name(move),
                })
            move_start = move_end

        if not allocations:
            return empty
        allocated_weight = math.fsum(item['weight'] for item in allocations)
        residual = 1.0 - allocated_weight
        if residual > 0.0000001:
            allocations.append({'weight': residual, 'cost': 0.0, 'warehouse': ''})
        elif residual < 0:
            # Prevent overallocation for unusual over-invoiced quantities.
            allocations[-1]['weight'] -= allocated_weight - 1.0
        return allocations

    def _move_warehouse_name(self, move):
        warehouse = move.location_id.warehouse_id if move.is_out else move.location_dest_id.warehouse_id
        warehouse = warehouse or move.warehouse_id or move.picking_type_id.warehouse_id
        return warehouse.name or ''

    def _get_cost_rows(self):
        self.ensure_one()
        domain = [
            ('move_id.state', '=', 'posted'),
            ('company_id', 'in', self.env.companies.ids),
            ('account_id.account_type', 'in', list(COST_ACCOUNT_TYPES)),
            ('display_type', 'not in', list(TECHNICAL_DISPLAY_TYPES)),
        ]
        self._add_period_domain(domain, 'date')
        lines = self.env['account.move.line'].search(domain)
        rows = []
        for line in lines:
            # Sales revenue and COGS are already included in the sales export.
            if line.move_id.move_type in ('out_invoice', 'out_refund') and line.display_type == 'product':
                continue
            analytic_allocations = self._analytic_allocations(line)
            line_rows = []
            for analytic in analytic_allocations:
                share = analytic['percent'] / 100.0
                cost_item = analytic['cost_item'].name if analytic['cost_item'] else ''
                row = {
                    'period': self._month_start(line.date),
                    'scenario': self.env._('Actual'),
                    'company': line.company_id.name or '',
                    'profit_item': cost_item,
                    'cost_item': cost_item,
                    'asset': self._asset_name(line),
                    'quantity': '',
                    'amount': line.balance * share,
                    'comment': line.move_id.ref or '',
                    'document': line.move_id.name if line.move_id.name != '/' else '',
                    'document_type': self._document_type(line),
                    'department_org': '',
                    'line_comment': line.name or '',
                    'partner': (line.partner_id or line.move_id.partner_id).name or '',
                    'project': analytic['project'].name if analytic['project'] else '',
                    'account': line.account_id.code or '',
                    '_line_id': line.id,
                }
                row.update(self._department_values(analytic['department']))
                line_rows.append(row)
            self._round_allocation_rows(line_rows, line, sales=False)
            rows.extend(line_rows)
        rows.sort(key=lambda row: (
            row['period'] or date.min,
            row['company'], row['department1'], row['cost_item'],
            row['document'], row['_line_id'],
        ))
        return rows

    def _analytic_allocations(self, line):
        distribution = line.analytic_distribution or {}
        if not distribution:
            return [{'percent': 100.0, 'department': self.env['account.analytic.account'],
                     'cost_item': self.env['account.analytic.account'],
                     'project': self.env['account.analytic.account']}]

        allocations = []
        for key, percent in distribution.items():
            if key == '__update__':
                continue
            accounts = self.env['account.analytic.account'].sudo().browse(
                int(account_id) for account_id in key.split(',')
            ).exists()
            by_role = {}
            for account in accounts:
                role = get_plan_role(account)
                if role and role in by_role:
                    raise UserError(self.env._(
                        'Document %(document)s contains several accounts from the same plan '
                        'in one analytic distribution entry. Use separate distribution entries.',
                        document=line.move_id.name,
                    ))
                if role:
                    by_role[role] = account
            allocations.append({
                'percent': float(percent),
                'department': by_role.get('department', self.env['account.analytic.account']),
                'cost_item': by_role.get('cost_item', self.env['account.analytic.account']),
                'project': by_role.get('project', self.env['account.analytic.account']),
            })
        return allocations or [{
            'percent': 100.0,
            'department': self.env['account.analytic.account'],
            'cost_item': self.env['account.analytic.account'],
            'project': self.env['account.analytic.account'],
        }]

    def _department_values(self, department):
        values = {f'department{level}': '' for level in range(1, 7)}
        current = department
        level = 1
        seen = set()
        while current and level <= 6 and current.id not in seen:
            values[f'department{level}'] = current.name or ''
            seen.add(current.id)
            current = current.parent_id
            level += 1
        return values

    def _category_values(self, product):
        values = {'nom2': '', 'nom3': '', 'nom4': '', 'nom5': ''}
        category = product.categ_id
        for key in values:
            if not category:
                break
            values[key] = category.name or ''
            category = category.parent_id
        return values

    def _document_type(self, line):
        move = line.move_id
        if self._asset_name(line) or line.account_id.account_type == 'expense_depreciation':
            return self.env._('Depreciation')
        if 'expense_sheet_id' in move._fields and move.expense_sheet_id:
            return self.env._('Employee Expense')
        if move.move_type == 'entry':
            if line.account_id.account_type == 'income':
                return self.env._('Sales Management Adjustment')
            return move.journal_id.name or self.env._('Miscellaneous Operation')
        labels = {
            'out_invoice': self.env._('Customer Invoice'),
            'out_refund': self.env._('Credit Note'),
            'in_invoice': self.env._('Vendor Bill'),
            'in_refund': self.env._('Vendor Credit Note'),
            'out_receipt': self.env._('Sales Receipt'),
            'in_receipt': self.env._('Purchase Receipt'),
        }
        return labels.get(move.move_type, move.type_name or move.journal_id.name or '')

    def _asset_name(self, line):
        move = line.move_id
        if 'asset_id' in line._fields and line.asset_id:
            return line.asset_id.name or ''
        if 'asset_id' in move._fields and move.asset_id:
            return move.asset_id.name or ''
        if 'asset_ids' in move._fields and move.asset_ids:
            return move.asset_ids[0].name or ''
        return ''

    def _round_allocation_rows(self, rows, line, sales):
        if not rows:
            return
        currency_rounding = line.company_id.currency_id.rounding or 0.01
        money_fields = ('revenue', 'cost') if sales else ('amount',)
        for field_name in money_fields:
            self._round_row_field(rows, field_name, currency_rounding)
        if sales:
            quantity_rounding = line.product_uom_id.rounding if line.product_uom_id else 0.01
            self._round_row_field(rows, 'quantity', quantity_rounding or 0.01)

    @staticmethod
    def _round_row_field(rows, field_name, rounding):
        total = math.fsum((row[field_name] or 0.0) for row in rows)
        rounded_sum = 0.0
        for row in rows[:-1]:
            row[field_name] = float_round(row[field_name] or 0.0, precision_rounding=rounding)
            rounded_sum += row[field_name]
        rows[-1][field_name] = float_round(total - rounded_sum, precision_rounding=rounding)

    @staticmethod
    def _month_start(value):
        return value.replace(day=1) if value else None

    def _build_xlsx(self, rows):
        self.ensure_one()
        columns = SALES_COLUMNS if self.export_type == 'sales' else COST_COLUMNS
        sheet_name = self.env._('Sales') if self.export_type == 'sales' else self.env._('Fixed Costs')
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        workbook.set_properties({
            'title': sheet_name,
            'author': 'Odoo / Rewise',
            'comments': self.env._('Management export of posted documents'),
        })
        worksheet = workbook.add_worksheet(sheet_name)
        header_format = workbook.add_format({
            'bold': True, 'bg_color': '#EAF1EF', 'border': 1,
            'align': 'center', 'valign': 'vcenter',
        })
        total_format = workbook.add_format({'bold': True, 'bg_color': '#F5F5F5', 'border': 1})
        total_money_format = workbook.add_format({
            'bold': True, 'bg_color': '#F5F5F5', 'border': 1, 'num_format': '#,##0.00',
        })
        total_quantity_format = workbook.add_format({
            'bold': True, 'bg_color': '#F5F5F5', 'border': 1, 'num_format': '#,##0.00###',
        })
        date_format = workbook.add_format({'num_format': 'dd.mm.yyyy'})
        money_format = workbook.add_format({'num_format': '#,##0.00'})
        quantity_format = workbook.add_format({'num_format': '#,##0.00###'})

        for column_index, (_, label, _) in enumerate(columns):
            worksheet.write_string(0, column_index, self.env._(label), header_format)
        worksheet.set_row(0, 30)
        worksheet.write_string(1, 0, self.env._('Grand Total'), total_format)
        for column_index in range(1, len(columns)):
            worksheet.write_blank(1, column_index, None, total_format)

        total_fields = {'quantity', 'revenue', 'cost'} if self.export_type == 'sales' else {'amount'}
        for field_name in total_fields:
            column_index = next(i for i, (key, _, _) in enumerate(columns) if key == field_name)
            kind = columns[column_index][2]
            value = math.fsum((row.get(field_name) or 0.0) for row in rows)
            cell_format = total_quantity_format if kind == 'quantity' else total_money_format
            worksheet.write_number(1, column_index, value, cell_format)

        for row_index, row in enumerate(rows, start=2):
            for column_index, (key, _, kind) in enumerate(columns):
                value = row.get(key)
                if kind == 'date' and value:
                    worksheet.write_datetime(
                        row_index, column_index, datetime.combine(value, datetime.min.time()), date_format,
                    )
                elif kind in ('money', 'quantity') and value != '':
                    worksheet.write_number(
                        row_index, column_index, value or 0.0,
                        money_format if kind == 'money' else quantity_format,
                    )
                elif value not in (None, ''):
                    worksheet.write_string(row_index, column_index, str(value))
                else:
                    worksheet.write_blank(row_index, column_index, None)

        for column_index, (key, label, kind) in enumerate(columns):
            width = 13
            if kind == 'date':
                width = 12
            elif key in {'product', 'partner', 'company', 'comment', 'line_comment', 'asset'}:
                width = 28
            elif key in {'document', 'document_type', 'cost_item', 'profit_item', 'warehouse'}:
                width = 24
            elif key in {'partner_code', 'product_code', 'article'}:
                width = 38
            worksheet.set_column(column_index, column_index, width)
        worksheet.freeze_panes(2, 0)
        workbook.close()

        timestamp = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        prefix = 'rewise_sales' if self.export_type == 'sales' else 'rewise_fixed_costs'
        filename = f'{prefix}_{timestamp:%d%m%Y_%H%M}.xlsx'
        return output.getvalue(), filename
