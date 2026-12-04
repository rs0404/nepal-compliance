# Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
# For license information, please see LICENSE at the root of this repository

"""A letter asking a party to confirm the year's transactions and balance.

Draft: figures follow the books on every save. Submit: the letter is sent and
its figures are frozen. Attaching the signed copy marks it Confirmed or Disputed.
"""

import base64
import mimetypes
import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, nowdate

# relative, so the module moves between apps unchanged
from ... import figures as bc

FIGURE_FIELDS = (
	"opening_balance",
	"closing_balance",
	"sales_taxable",
	"sales_vat",
	"sales_non_taxable",
	"sales_total",
	"purchase_taxable",
	"purchase_vat",
	"purchase_non_taxable",
	"purchase_total",
)


class BalanceConfirmationLetter(Document):
	def validate(self):
		self.set_party_details()
		self.set_period()
		self.validate_duplicate()
		if not self.letter_head:
			self.letter_head = default_letter_head(self.company)
		if self.docstatus == 0:
			self.set_figures()
		self.validate_reply()
		self.set_status()

	def before_submit(self):
		self.set_figures()

	def before_update_after_submit(self):
		self.validate_reply()
		self.set_status()

	def on_cancel(self):
		self.db_set("status", "Cancelled")

	def set_party_details(self):
		self.party_name = frappe.db.get_value(
			self.party_type, self.party, "customer_name" if self.party_type == "Customer" else "supplier_name"
		)
		self.tax_id = frappe.db.get_value(self.party_type, self.party, "tax_id")
		self.linked_party_type = bc.OTHER_PARTY_TYPE[self.party_type]
		if self.is_new() and not self.linked_party:
			linked = bc.find_linked_party(self.party_type, self.party)
			# leave the other side alone when it already has its own letter
			if linked and not find_letter(self.company, self.fiscal_year, self.linked_party_type, linked):
				self.linked_party = linked
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")

	def set_period(self):
		if self.fiscal_year and (not self.from_date or not self.to_date):
			start, end = frappe.get_cached_value(
				"Fiscal Year", self.fiscal_year, ["year_start_date", "year_end_date"]
			)
			self.from_date = self.from_date or start
			self.to_date = self.to_date or min(getdate(end), getdate(nowdate()))
		if getdate(self.from_date) > getdate(self.to_date):
			frappe.throw(_("From Date cannot be after To Date."))
		if not self.fiscal_year_label:
			year_start = frappe.get_cached_value("Fiscal Year", self.fiscal_year, "year_start_date")
			self.fiscal_year_label = bc.bs_fiscal_year_label(year_start) or self.fiscal_year

	def validate_duplicate(self):
		"""One letter per party and year, counting the linked party: a customer's letter
		that also covers its supplier side is that supplier's letter too."""
		for party_type, party in ((self.party_type, self.party), (self.linked_party_type, self.linked_party)):
			if not party:
				continue
			existing = find_letter(self.company, self.fiscal_year, party_type, party, exclude=self.name)
			if existing:
				frappe.throw(
					_("{0} {1} already has a balance confirmation letter for {2}: {3}").format(
						_(party_type),
						party,
						self.fiscal_year,
						frappe.utils.get_link_to_form(self.doctype, existing),
					)
				)

	def set_figures(self):
		values = bc.get_figures(
			self.company, self.party_type, self.party, self.from_date, self.to_date, self.linked_party
		)
		for field in FIGURE_FIELDS:
			self.set(field, values.get(field, 0.0))

	def validate_reply(self):
		if self.reply_result and not self.signed_copy:
			frappe.throw(_("Attach the signed copy before setting the result."))
		if self.signed_copy and not self.reply_result:
			self.reply_result = "Confirmed"
		if self.reply_result and not self.reply_date:
			self.reply_date = nowdate()

	def set_status(self):
		if self.docstatus == 0:
			self.status = "Draft"
		elif self.docstatus == 2:
			self.status = "Cancelled"
		else:
			self.status = self.reply_result or "Sent"

	def embed_private_images(self, html):
		"""Letter head HTML with /private/files images inlined as data URIs.

		Called from the print format: a PDF made without a browser session (bulk
		print, email) cannot fetch private files, and letter heads are often private.
		"""

		def inline(match):
			url = match.group(2)
			name = frappe.db.get_value("File", {"file_url": url})
			if not name:
				return match.group(0)
			try:
				content = frappe.get_doc("File", name).get_content()
			except Exception:
				return match.group(0)
			if isinstance(content, str):
				content = content.encode()
			mime = mimetypes.guess_type(url)[0] or "image/png"
			return f"{match.group(1)}data:{mime};base64,{base64.b64encode(content).decode()}"

		return re.sub(r"""(src=["'])(/private/files/[^"']+)""", inline, html or "")

	@frappe.whitelist()
	def refresh_figures(self):
		if self.docstatus != 0:
			frappe.throw(_("Figures of a sent letter cannot change. Cancel and amend it instead."))
		self.save()

	@frappe.whitelist()
	def record_reply(
		self,
		signed_copy: str,
		reply_result: str = "Confirmed",
		reply_date: str | None = None,
		party_balance: float | None = None,
		reply_remarks: str | None = None,
	):
		"""Attach the signed copy and the result. A draft is submitted with it: a letter
		the party has signed was sent, and its figures are frozen as they were signed."""
		if self.docstatus == 2:
			frappe.throw(_("The letter is cancelled."))
		self.signed_copy = signed_copy
		self.reply_result = reply_result
		self.reply_date = reply_date or nowdate()
		self.party_balance = flt(party_balance) if reply_result == "Disputed" else 0
		self.reply_remarks = reply_remarks
		if self.docstatus == 0:
			self.submit()
		else:
			self.save()


def default_letter_head(company):
	return frappe.get_cached_value("Company", company, "default_letter_head") or frappe.db.get_value(
		"Letter Head", {"is_default": 1, "disabled": 0}
	)


def default_fiscal_year(company):
	"""The last completed fiscal year, the one the audit confirms; else the current one."""
	# a year listing companies applies only to them; one listing none applies to all
	years = frappe.db.sql(
		"""
		select fy.name, fy.year_end_date
		from `tabFiscal Year` fy
		where fy.disabled = 0
			and (
				exists (select 1 from `tabFiscal Year Company` c where c.parent = fy.name and c.company = %(company)s)
				or not exists (select 1 from `tabFiscal Year Company` c where c.parent = fy.name)
			)
		order by fy.year_end_date desc
		""",
		{"company": company},
		as_dict=True,
	)
	today = getdate(nowdate())
	closed = [y.name for y in years if y.year_end_date < today]
	return closed[0] if closed else (years[0].name if years else None)


@frappe.whitelist()
def get_default_fiscal_year(company: str) -> str | None:
	return default_fiscal_year(company)


@frappe.whitelist()
def get_or_make_letter(
	party_type: str, party: str, company: str, fiscal_year: str | None = None, letter_head: str | None = None
) -> str:
	"""The party's letter for the fiscal year (last year by default), creating a draft when there is none."""
	if party_type not in bc.OTHER_PARTY_TYPE:
		frappe.throw(_("Party Type must be Customer or Supplier."))
	fiscal_year = fiscal_year or default_fiscal_year(company)
	if not fiscal_year:
		frappe.throw(_("Choose a Fiscal Year."))
	existing = find_letter(company, fiscal_year, party_type, party)
	if existing:
		doc = frappe.get_doc("Balance Confirmation Letter", existing)
		doc.check_permission("read")
		if doc.docstatus == 0 and doc.has_permission("write"):
			if letter_head:
				doc.letter_head = letter_head
			doc.save()
		return doc.name

	return _make_letter(party_type, party, company, fiscal_year, letter_head=letter_head).name


@frappe.whitelist()
def make_letters_above_threshold(
	company: str,
	fiscal_year: str,
	threshold: float = bc.DEFAULT_THRESHOLD,
	letter_date: str | None = None,
	letter_head: str | None = None,
	party_type: str | None = None,
) -> dict:
	"""Draft a letter for every party whose turnover in the year exceeds the threshold:
	customers by sales, suppliers by purchases; both when party_type is empty.

	Customers go first, so a customer that is also a supplier gets one letter for both.
	"""
	frappe.has_permission("Balance Confirmation Letter", "create", throw=True)
	if party_type and party_type not in bc.OTHER_PARTY_TYPE:
		frappe.throw(_("Party Type must be Customer or Supplier."))
	start, end = frappe.get_cached_value("Fiscal Year", fiscal_year, ["year_start_date", "year_end_date"])
	end = min(getdate(end), getdate(nowdate()))

	created, existing = [], []
	for pt in [party_type] if party_type else ["Customer", "Supplier"]:
		for row in bc.get_parties_above(company, pt, start, end, threshold):
			if find_letter(company, fiscal_year, pt, row.party):
				existing.append(row.party)
				continue
			doc = _make_letter(pt, row.party, company, fiscal_year, letter_date, letter_head)
			created.append(doc.name)
	return {"created": created, "existing": existing}


def find_letter(company, fiscal_year, party_type, party, exclude=None):
	"""The live letter for the year that names the party or covers it as the linked party."""
	base = {"company": company, "fiscal_year": fiscal_year, "docstatus": ["<", 2]}
	if exclude:
		base["name"] = ["!=", exclude]
	return frappe.db.get_value(
		"Balance Confirmation Letter", {**base, "party_type": party_type, "party": party}
	) or frappe.db.get_value(
		"Balance Confirmation Letter", {**base, "linked_party_type": party_type, "linked_party": party}
	)


def _make_letter(party_type, party, company, fiscal_year, letter_date=None, letter_head=None):
	doc = frappe.get_doc(
		{
			"doctype": "Balance Confirmation Letter",
			"party_type": party_type,
			"party": party,
			"company": company,
			"fiscal_year": fiscal_year,
			"letter_date": letter_date or nowdate(),
			"letter_head": letter_head or default_letter_head(company),
		}
	)
	return doc.insert()
