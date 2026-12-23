import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CUSTOM_FIELDS = {
	"Attendance Request": [
		{
			"fieldname": "custom_total_wfh_days",
			"label": "Total WFH Days",
			"fieldtype": "Float",
			"precision": "1",
			"insert_after": "half_day_date",
			"description": (
				"Total Work From Home days captured by BWH Bot. "
				"For a half day this is 0.5; for a multi-day request it is the number of days. "
				"This is used instead of the Half Day checkbox so WFH is not split into "
				"half present / half absent in attendance."
			),
		},
		{
			"fieldname": "custom_wfh_half",
			"label": "WFH Half",
			"fieldtype": "Select",
			"options": "\nFirst Half\nSecond Half",
			"insert_after": "custom_total_wfh_days",
			"description": (
				"The half worked from home on the WFH Half Date. The other half is in the office. "
				"Empty for full days."
			),
		},
		{
			"fieldname": "custom_wfh_half_date",
			"label": "WFH Half Date",
			"fieldtype": "Date",
			"insert_after": "custom_wfh_half",
			"depends_on": "custom_wfh_half",
			"mandatory_depends_on": "custom_wfh_half",
		},
	],
}


def after_install():
	_make_custom_fields()


def after_migrate():
	_make_custom_fields()


def _make_custom_fields():
	fields = {
		doctype: definitions
		for doctype, definitions in CUSTOM_FIELDS.items()
		if frappe.db.exists("DocType", doctype)
	}
	if fields:
		create_custom_fields(fields, ignore_validate=True)
