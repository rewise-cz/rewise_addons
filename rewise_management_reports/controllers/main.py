import base64

from odoo import http
from odoo.http import request


class RewiseManagementExportController(http.Controller):
    @http.route('/rewise/management/export/<int:wizard_id>', type='http', auth='user', methods=['GET'])
    def download_management_export(self, wizard_id):
        wizard = request.env['rewise.management.export.wizard'].browse(wizard_id).exists()
        if not wizard or not wizard.export_data or not wizard.export_filename:
            return request.not_found()
        content = base64.b64decode(wizard.export_data)
        return request.make_response(content, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Length', len(content)),
            ('Content-Disposition', f'attachment; filename="{wizard.export_filename}"'),
        ])
