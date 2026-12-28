COST_ACCOUNT_TYPES = {
    'expense',
    'expense_depreciation',
    'expense_direct_cost',
    'income_other',
}

PLAN_ALIASES = {
    'department': {'подразделения', 'подразделение', 'departments', 'department'},
    'cost_item': {'статьи затрат', 'статья затрат', 'cost items', 'cost item'},
    'project': {'проекты', 'проект', 'projects', 'project'},
}


def get_plan_role(analytic_account):
    plan = analytic_account.root_plan_id or analytic_account.plan_id
    plan_name = (plan.name or '').strip().casefold()
    for role, aliases in PLAN_ALIASES.items():
        if plan_name in aliases:
            return role
    return None
