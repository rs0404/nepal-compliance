// Customer and Supplier forms: print the balance confirmation letter (last fiscal year by default).
(() => {
	const BCL_METHOD =
		"nepal_compliance.balance_confirmation.doctype.balance_confirmation_letter.balance_confirmation_letter";
	const METHOD = `${BCL_METHOD}.get_or_make_letter`;

	const handlers = {
		refresh(frm) {
			if (frm.is_new() || !frappe.model.can_create("Balance Confirmation Letter")) return;
			frm.add_custom_button(__("Balance Confirmation"), () => open_letter(frm), __("Create"));
		},
	};
	// this file loads with both forms; register each form once
	const registered = (frappe._balance_confirmation_forms ||= {});
	for (const doctype of ["Customer", "Supplier"]) {
		if (registered[doctype]) continue;
		registered[doctype] = true;
		frappe.ui.form.on(doctype, handlers);
	}

	function open_letter(frm) {
		let dialog;
		// the audit confirms the year that has closed, so offer last fiscal year
		const prefill_fiscal_year = () => {
			const company = dialog && dialog.get_value("company");
			if (!company) return;
			frappe
				.xcall(`${BCL_METHOD}.get_default_fiscal_year`, { company })
				.then((fiscal_year) => dialog.set_value("fiscal_year", fiscal_year));
		};
		dialog = new frappe.ui.Dialog({
			title: __("Balance Confirmation Letter"),
			fields: [
				{
					fieldname: "company",
					fieldtype: "Link",
					options: "Company",
					label: __("Company"),
					reqd: 1,
					default: frappe.defaults.get_user_default("Company"),
					onchange: prefill_fiscal_year,
				},
				{
					fieldname: "fiscal_year",
					fieldtype: "Link",
					options: "Fiscal Year",
					label: __("Fiscal Year"),
					reqd: 1,
					description: __("The year being confirmed; defaults to last fiscal year."),
				},
				{
					fieldname: "letter_head",
					fieldtype: "Link",
					options: "Letter Head",
					label: __("Letter Head"),
					description: __("Leave empty for the company's default letter head."),
				},
			],
			primary_action_label: __("Print"),
			primary_action(values) {
				dialog.hide();
				frappe
					.call({
						method: METHOD,
						args: { party_type: frm.doctype, party: frm.doc.name, ...values },
						freeze: true,
					})
					.then(({ message }) => {
						frappe.set_route("print", "Balance Confirmation Letter", message);
					});
			},
			secondary_action_label: __("Open Letter"),
			secondary_action() {
				const values = dialog.get_values();
				if (!values) return;
				dialog.hide();
				frappe
					.call({
						method: METHOD,
						args: { party_type: frm.doctype, party: frm.doc.name, ...values },
						freeze: true,
					})
					.then(({ message }) => frappe.set_route("Form", "Balance Confirmation Letter", message));
			},
		});
		dialog.show();
		prefill_fiscal_year();
	}
})();
