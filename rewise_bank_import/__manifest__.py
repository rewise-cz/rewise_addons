{
    "name": "Rewise: SharePoint Bank Statement Import",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "summary": "Import UniCredit PDF and Raiffeisen CSV statements from SharePoint",
    "author": "Rewise",
    "depends": [
        "account_bank_statement_import",
        "sharepoint_connector",
    ],
    "external_dependencies": {
        "python": ["pdfplumber"],
    },
    "data": [
        "security/ir.model.access.csv",
        "security/rewise_bank_import_rules.xml",
        "data/bank_import_cron.xml",
        "wizard/bank_manual_import_wizard_views.xml",
        "views/bank_import_rule_views.xml",
        "views/bank_import_file_log_views.xml",
        "views/account_journal_views.xml",
        "views/bank_import_menus.xml",
    ],
    "license": "LGPL-3",
    "installable": True,
    "application": False,
}
