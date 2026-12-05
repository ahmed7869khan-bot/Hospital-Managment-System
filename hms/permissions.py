"""Admin-editable permission matrix (role x module -> none / view / edit / approve).

How a request is decided (admin is always allowed):
1. Find the module of the page (by blueprint; printouts by document) and the level it needs:
   view for opening a page, edit for saving (POST), approve for approval / sign-off actions.
2. If the matrix has a cell for the user's custom role (if any) or else for their standard role, that cell decides.
3. Otherwise the built-in rule written on the page applies (the 'Default').
Locked modules (Administration) are admin-only and cannot be changed here, so nobody can lock the admin out.
"""
from flask import g

LEVELS = {0: "No access", 1: "View", 2: "Edit", 3: "Approve"}
MODULES = {  # key -> label
    "dashboard": "Dashboard and reports", "patients": "Patients", "opd": "Appointments and OPD", "coding": "Diagnosis codes",
    "ipd": "Admissions, beds and ward", "ot": "Operation theatre", "lab": "Lab and imaging", "pharmacy": "Pharmacy and stock",
    "billing": "Billing", "insurance": "Insurance claims", "ai": "AI assistant", "protocols": "Disease protocols",
    "requests": "Website requests (inbox)",
}
LOCKED = {"admin": "Administration (users, settings, master data) - admin only"}
BLUEPRINT_MODULE = {"main": "dashboard", "patients": "patients", "opd": "opd", "icd": "coding", "ipd": "ipd", "ward": "ipd",
                    "ot": "ot", "lab": "lab", "pharmacy": "pharmacy", "billing": "billing", "insurance": "insurance", "ai": "ai",
                    "protocols": "protocols", "inbox": "requests", "family": "ipd", "admin": "admin", "cards": "patients", "messages": "opd", "clinical": "protocols"}
PRINT_MODULE = {"bill": "billing", "receipt": "billing", "credit_note": "billing", "lab_report": "lab", "prescription": "opd",
                "token": "opd", "discharge": "ipd", "op_note": "ot", "pharmacy_invoice": "pharmacy", "purchase_order": "pharmacy"}
APPROVE_ENDPOINTS = {"billing.approvals", "billing.decide", "lab.sign", "lab.amend"}
UNCHECKED = {"print.logo", "main.home", "main.help", "icd.import_codes"}  # icd import is admin-only by its own rule


def module_of(endpoint):
    if not endpoint or "." not in endpoint:
        return None
    bp, name = endpoint.split(".", 1)
    if bp == "print":
        return PRINT_MODULE.get(name)
    if endpoint == "icd.import_codes":
        return "admin"
    return BLUEPRINT_MODULE.get(bp)


def needed_level(endpoint, method):
    if endpoint in APPROVE_ENDPOINTS:
        return 3
    return 2 if method == "POST" else 1


def cell(role_key, module):
    """Matrix cell (cached for the current request)."""
    from .models import Permission
    caches = g.setdefault("_perm_cells", {})
    if role_key not in caches:
        caches[role_key] = {p.module: p.level for p in Permission.query.filter_by(role=role_key)}
    return caches[role_key].get(module)


def user_level(user, module):
    """The matrix level for this user and module, or None when the built-in rule applies."""
    if user.custom_role and user.custom_role.active:
        lvl = cell(user.custom_role.code, module)
        if lvl is not None:
            return lvl
    return cell(user.role, module)


def decide(user, endpoint, method):
    """True = allow, False = deny, None = use the page's built-in rule."""
    if user is None or user.role == "admin" or endpoint in UNCHECKED:
        return None
    module = module_of(endpoint)
    if module is None or module in LOCKED:
        return None
    lvl = user_level(user, module)
    if lvl is None:
        return None
    return lvl >= needed_level(endpoint, method)


def can(module, level=1):
    """For templates: may the current user use this module at this level (True/False), or None = built-in rule."""
    u = g.get("user")
    if u is None:
        return False
    if u.role == "admin":
        return True
    lvl = user_level(u, module)
    return None if lvl is None else lvl >= level
