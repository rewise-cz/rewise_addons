{
    'name': 'Rewise: Management Reports',
    'version': '19.0.1.0.0',
    'category': 'Accounting/Accounting',
    'author': 'Rewise',
    'summary': 'Export sales and fixed costs to Excel for management reporting',
    'depends': ['account', 'analytic', 'sale_stock', 'stock_account', "contacts"],
    'data': [
        'security/ir.model.access.csv',
        'wizard/management_export_wizard_views.xml',
        'views/analytic_account_views.xml',
        'views/external_id_views.xml',
        'views/management_report_menus.xml',
    ],
    'license': 'LGPL-3',
    'installable': True,
    'application': False,
}
