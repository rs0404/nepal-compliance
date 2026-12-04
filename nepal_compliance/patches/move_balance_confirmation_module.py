import frappe

MODULE = "Balance Confirmation"


def execute():
    """Own the Balance Confirmation module, also on sites where another app had it.

    Frappe creates Module Defs only when an app is installed, so a module added
    later needs one before its DocType can sync; a site that ran the module from
    another app keeps its letters and only changes the owner.
    """
    if not frappe.db.exists("Module Def", MODULE):
        frappe.get_doc({"doctype": "Module Def", "module_name": MODULE, "app_name": "nepal_compliance"}).insert(
            ignore_permissions=True
        )
    else:
        frappe.db.set_value("Module Def", MODULE, "app_name", "nepal_compliance")
