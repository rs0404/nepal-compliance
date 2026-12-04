// Copyright (c) 2026, Yarsa Labs Pvt. Ltd. and contributors
// For license information, please see LICENSE at the root of this repository

frappe.ui.form.on("Balance Confirmation Letter", {
	refresh(frm) {
		if (frm.doc.docstatus === 0 && !frm.is_new()) {
			frm.add_custom_button(__("Refresh Figures"), () =>
				frm.call("refresh_figures").then(() => frm.reload_doc())
			);
		}
		// a draft can take the signed copy too: recording it submits the letter
		if (!frm.is_new() && frm.doc.docstatus < 2) {
			frm.add_custom_button(
				frm.doc.signed_copy ? __("Update Reply") : __("Upload Signed Copy"),
				() => record_reply(frm)
			);
		}
		if (frm.doc.docstatus === 1) {
			if (frm.doc.signed_copy) {
				frm.add_custom_button(__("View Signed Copy"), () => window.open(frm.doc.signed_copy));
			}
		}
	},

	party(frm) {
		frm.set_value("linked_party", null);
	},

	fiscal_year(frm) {
		if (!frm.doc.fiscal_year) return;
		frappe.db
			.get_value("Fiscal Year", frm.doc.fiscal_year, ["year_start_date", "year_end_date"])
			.then(({ message }) => {
				const today = frappe.datetime.get_today();
				frm.set_value("from_date", message.year_start_date);
				frm.set_value("to_date", message.year_end_date < today ? message.year_end_date : today);
				frm.set_value("fiscal_year_label", null);
			});
	},
});

function record_reply(frm) {
	const dialog = new frappe.ui.Dialog({
		title: __("Party's Reply"),
		fields: [
			{
				fieldname: "signed_copy",
				fieldtype: "Attach",
				label: __("Signed Copy"),
				reqd: 1,
				default: frm.doc.signed_copy,
			},
			{
				fieldname: "reply_result",
				fieldtype: "Select",
				label: __("Result"),
				options: "Confirmed\nDisputed",
				default: frm.doc.reply_result || "Confirmed",
				reqd: 1,
			},
			{
				fieldname: "reply_date",
				fieldtype: "Date",
				label: __("Reply Date"),
				default: frm.doc.reply_date || frappe.datetime.get_today(),
			},
			{
				fieldname: "party_balance",
				fieldtype: "Currency",
				label: __("Balance as per Party (positive is Dr)"),
				depends_on: "eval:doc.reply_result=='Disputed'",
				default: frm.doc.party_balance,
			},
			{
				fieldname: "reply_remarks",
				fieldtype: "Small Text",
				label: __("Remarks"),
				default: frm.doc.reply_remarks,
			},
		],
		primary_action_label: frm.doc.docstatus === 0 ? __("Submit with Reply") : __("Save"),
		primary_action(values) {
			frm.call("record_reply", values).then(() => {
				dialog.hide();
				frm.reload_doc();
			});
		},
	});
	dialog.show();
}
