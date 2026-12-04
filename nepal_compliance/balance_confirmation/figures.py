"""Figures for a balance confirmation letter.

Everything a letter prints comes from here: sales and purchase turnover split
into taxable, VAT and non-taxable amounts, and the opening and closing balance
of the party's ledger. A customer that is also a supplier (Party Link, or the
same PAN) is confirmed as one party, so both sides and one netted balance show.

VAT comes from the VAT ledgers set in Nepal Compliance Settings, and the
stored bill summary is used where an invoice has one.
"""

import frappe
from frappe.utils import flt, getdate

from nepal_compliance.nepali_date_utils.nepali_date import ad_to_bs
from nepal_compliance.utils import vat_accounts

OTHER_PARTY_TYPE = {"Customer": "Supplier", "Supplier": "Customer"}
INVOICE = {
	"Customer": ("Sales Invoice", "customer", "Sales Taxes and Charges", "Sales Invoice Item", "sales"),
	"Supplier": ("Purchase Invoice", "supplier", "Purchase Taxes and Charges", "Purchase Invoice Item", "purchase"),
}
INVOICE_DOCTYPE_BY_SIDE = {"sales": "Sales Invoice", "purchase": "Purchase Invoice"}
SUMMARY_FIELDS = ("taxable_amount", "non_taxable_amount", "vat_amount")
DEFAULT_THRESHOLD = 100000


def find_linked_party(party_type, party):
	"""The same party's record on the other side (a customer's supplier), or None.

	Party Link wins; otherwise one enabled record with the same PAN.
	"""
	other = OTHER_PARTY_TYPE.get(party_type)
	if not other or not party:
		return None

	for link in frappe.get_all(
		"Party Link",
		filters={"primary_role": party_type, "primary_party": party, "secondary_role": other},
		pluck="secondary_party",
	) + frappe.get_all(
		"Party Link",
		filters={"secondary_role": party_type, "secondary_party": party, "primary_role": other},
		pluck="primary_party",
	):
		return link

	tax_id = (frappe.db.get_value(party_type, party, "tax_id") or "").strip()
	if not tax_id:
		return None
	matches = frappe.get_all(other, filters={"tax_id": tax_id, "disabled": 0}, pluck="name", limit=2)
	return matches[0] if len(matches) == 1 else None


def get_figures(company, party_type, party, from_date, to_date, linked_party=None):
	"""Turnover on both sides and the netted ledger balance, in company currency.

	Balances are signed: positive is a debit (the party owes the company).
	"""
	parties = {party_type: party}
	if linked_party and OTHER_PARTY_TYPE.get(party_type):
		parties[OTHER_PARTY_TYPE[party_type]] = linked_party

	figures = {}
	for side_party_type, prefix in (("Customer", "sales"), ("Supplier", "purchase")):
		turnover = get_turnover(company, side_party_type, parties.get(side_party_type), from_date, to_date)
		for key, value in turnover.items():
			figures[f"{prefix}_{key}"] = value

	figures.update(get_balances(company, parties, from_date, to_date))
	return figures


def get_turnover(company, party_type, party, from_date, to_date):
	"""Taxable, VAT, non-taxable and total of submitted invoices (returns net off)."""
	result = {"taxable": 0.0, "vat": 0.0, "non_taxable": 0.0, "total": 0.0}
	if not party:
		return result

	doctype, party_field, tax_doctype, item_doctype, side = INVOICE[party_type]
	meta = frappe.get_meta(doctype)
	stored = all(meta.has_field(f) for f in SUMMARY_FIELDS)
	fields = ["name", "conversion_rate", "base_net_total", "base_total_taxes_and_charges"]
	if stored:
		fields += list(SUMMARY_FIELDS)
	if meta.has_field("is_pan_or_abbreviated_bill"):
		fields.append("is_pan_or_abbreviated_bill")

	invoices = frappe.get_all(
		doctype,
		filters={
			"docstatus": 1,
			"company": company,
			party_field: party,
			"posting_date": ["between", [getdate(from_date), getdate(to_date)]],
		},
		fields=fields,
	)

	unsummarised = [
		inv for inv in invoices if not (stored and any(flt(inv.get(f)) for f in SUMMARY_FIELDS))
	]
	recompute = {inv.name for inv in unsummarised}
	vat_by_invoice, taxable_by_invoice = _vat_and_taxable(
		unsummarised, company, side, tax_doctype, item_doctype
	)

	for inv in invoices:
		if inv.name in recompute:
			vat = vat_by_invoice.get(inv.name, 0.0)
			if not flt(vat) or inv.get("is_pan_or_abbreviated_bill"):
				taxable = 0.0
			else:
				taxable = taxable_by_invoice.get(inv.name, flt(inv.base_net_total))
			non_taxable = flt(inv.base_net_total) - taxable
		else:
			rate = flt(inv.conversion_rate) or 1.0
			taxable = flt(inv.taxable_amount) * rate
			vat = flt(inv.vat_amount) * rate
			non_taxable = flt(inv.non_taxable_amount) * rate

		result["taxable"] += taxable
		result["vat"] += flt(vat)
		result["non_taxable"] += non_taxable

	for key in ("taxable", "vat", "non_taxable"):
		result[key] = flt(result[key], 2)
	result["total"] = flt(result["taxable"] + result["vat"] + result["non_taxable"], 2)
	return result


def _vat_and_taxable(invoices, company, side, tax_doctype, item_doctype):
	"""Per invoice: VAT from the tax rows, and the net amount of taxable items."""
	if not invoices:
		return {}, {}
	names = [inv.name for inv in invoices]
	accounts = vat_accounts(company, side)

	if accounts:
		sign = "IF(add_deduct_tax = 'Deduct', -1, 1) * " if side == "purchase" else ""
		# only the fixed sign expression and child table name are interpolated
		# nosemgrep: frappe-semgrep-rules.rules.security.frappe-sql-format-injection
		rows = frappe.db.sql(
			f"""
			SELECT parent, SUM({sign}base_tax_amount_after_discount_amount)
			FROM `tab{tax_doctype}`
			WHERE parenttype = %(parenttype)s AND parent IN %(names)s AND account_head IN %(accounts)s
			GROUP BY parent
			""",
			{"parenttype": INVOICE_DOCTYPE_BY_SIDE[side], "names": names, "accounts": accounts},
		)
		vat = {name: flt(amount) for name, amount in rows}
	else:
		vat = {inv.name: flt(inv.base_total_taxes_and_charges) for inv in invoices}

	taxable = {}
	if frappe.get_meta(item_doctype).has_field("is_nontaxable_item"):
		# only the item child table name is interpolated
		# nosemgrep: frappe-semgrep-rules.rules.security.frappe-sql-format-injection
		rows = frappe.db.sql(
			f"""
			SELECT parent, SUM(IF(IFNULL(is_nontaxable_item, 0) = 1, 0, base_net_amount))
			FROM `tab{item_doctype}`
			WHERE parenttype = %(parenttype)s AND parent IN %(names)s
			GROUP BY parent
			""",
			{"parenttype": INVOICE_DOCTYPE_BY_SIDE[side], "names": names},
		)
		taxable = {name: flt(amount) for name, amount in rows}
	return vat, taxable


def get_balances(company, parties, from_date, to_date):
	"""Opening and closing balance of all the given parties' ledgers, netted."""
	conditions = " OR ".join(
		f"(party_type = %(pt{i})s AND party = %(p{i})s)" for i in range(len(parties))
	)
	values = {"company": company, "from_date": getdate(from_date), "to_date": getdate(to_date)}
	for i, (party_type, party) in enumerate(parties.items()):
		values[f"pt{i}"] = party_type
		values[f"p{i}"] = party

	# conditions holds only %(ptN)s / %(pN)s placeholders; the values stay parameters
	# nosemgrep: frappe-semgrep-rules.rules.security.frappe-sql-format-injection
	opening, closing = frappe.db.sql(
		f"""
		SELECT
			SUM(IF(posting_date < %(from_date)s OR is_opening = 'Yes', debit - credit, 0)),
			SUM(debit - credit)
		FROM `tabGL Entry`
		WHERE company = %(company)s AND is_cancelled = 0
			AND posting_date <= %(to_date)s AND ({conditions})
		""",
		values,
	)[0]
	return {"opening_balance": flt(opening, 2), "closing_balance": flt(closing, 2)}


def get_parties_above(company, party_type, from_date, to_date, threshold=DEFAULT_THRESHOLD):
	"""Customers (by sales) or suppliers (by purchases) whose invoices, VAT included
	and returns netted, exceed threshold (every party when it is None). Rows carry
	``party`` and ``total``."""
	doctype, party_field = INVOICE[party_type][:2]
	# doctype and party_field come from the fixed INVOICE map, never from input
	# nosemgrep: frappe-semgrep-rules.rules.security.frappe-sql-format-injection
	return frappe.db.sql(
		f"""
		SELECT `{party_field}` AS party, SUM(
			IF(disable_rounded_total = 1 OR IFNULL(base_rounded_total, 0) = 0,
				base_grand_total, base_rounded_total)
		) AS total
		FROM `tab{doctype}`
		WHERE docstatus = 1 AND company = %(company)s
			AND posting_date BETWEEN %(from_date)s AND %(to_date)s
		GROUP BY `{party_field}`
		HAVING %(threshold)s IS NULL OR total > %(threshold)s
		ORDER BY total DESC
		""",
		{
			"company": company,
			"from_date": getdate(from_date),
			"to_date": getdate(to_date),
			"threshold": None if threshold is None else flt(threshold),
		},
		as_dict=True,
	)


def bs_fiscal_year_label(year_start_date):
	"""'2082/83' for a Nepali fiscal year (Shrawan to Asar), or None outside the BS calendar."""
	try:
		start = ad_to_bs(getdate(year_start_date))["year"]
	except Exception:
		return None
	return f"{start}/{(start + 1) % 100:02d}"
