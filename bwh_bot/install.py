import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from bwh_bot.message_actions import create_message_actions
from bwh_bot.raven_bot import BOT_NAME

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
	_setup()


def after_migrate():
	_setup()


def _setup():
	_make_custom_fields()
	# Sites that had this app before it moved to Raven may not have Raven installed yet.
	if "raven" in frappe.get_installed_apps():
		_make_raven_bot()
		create_message_actions()


def _make_raven_bot():
	if not frappe.db.exists("Raven Bot", BOT_NAME):
		frappe.get_doc({"doctype": "Raven Bot", "bot_name": BOT_NAME}).insert(ignore_permissions=True)


def _make_custom_fields():
	fields = {
		doctype: definitions
		for doctype, definitions in CUSTOM_FIELDS.items()
		if frappe.db.exists("DocType", doctype)
	}
	if fields:
		create_custom_fields(fields, ignore_validate=True)
