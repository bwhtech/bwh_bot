"""The forms BWH Bot adds to Raven, under Actions in the menu of any message."""

import frappe

TODAY = {"default_value_type": "Jinja", "default_value": "{{ frappe.utils.today() }}"}
HIVE_ACTION = "Create Hive task"

ACTIONS = [
	{
		"action_name": "Apply for leave",
		"description": "Leave under 3 days in a row is approved right away. Longer leave goes to your leave approver.",
		"custom_function_path": "bwh_bot.api.forms.apply_for_leave",
		"success_message": "Leave application saved. BWH Bot will message you the result.",
		"fields": [
			{
				"fieldname": "leave_type",
				"label": "Leave type",
				"type": "Link",
				"options": "Leave Type",
				"is_required": 1,
			},
			{"fieldname": "from_date", "label": "From", "type": "Date", "is_required": 1, **TODAY},
			{"fieldname": "to_date", "label": "To", "type": "Date", "is_required": 1, **TODAY},
			{
				"fieldname": "half_day",
				"label": "Half day",
				"type": "Checkbox",
				"helper_text": "Counts the From date as a half day.",
			},
			{
				"fieldname": "reason",
				"label": "Reason",
				"type": "Small Text",
				"is_required": 1,
				"helper_text": "Posted in the channel with the leave type once the leave is approved.",
			},
		],
	},
	{
		"action_name": "Request work from home",
		"description": "Under 3 days in a row is approved automatically. Longer requests need your leave approver.",
		"custom_function_path": "bwh_bot.api.forms.request_wfh",
		"success_message": "Work from home saved. BWH Bot will message you the status.",
		"fields": [
			{"fieldname": "from_date", "label": "From", "type": "Date", "is_required": 1, **TODAY},
			{"fieldname": "to_date", "label": "To", "type": "Date", "is_required": 1, **TODAY},
			{
				"fieldname": "duration",
				"label": "Duration",
				"type": "Select",
				"options": "Full Day\nFirst Half\nSecond Half",
				"is_required": 1,
				"default_value_type": "Static",
				"default_value": "Full Day",
				"helper_text": "Choose the half you work from home. For several days, First Half applies to the last day and Second Half to the first.",
			},
		],
	},
	{
		"action_name": "Add petty cash expense",
		"custom_function_path": "bwh_bot.api.forms.add_petty_cash",
		"success_message": "Petty cash expense saved",
		"fields": [
			{"fieldname": "amount", "label": "Amount", "type": "Number", "is_required": 1},
			{
				"fieldname": "category",
				"label": "Category",
				"type": "Link",
				"options": "Petty Cash Category",
				"is_required": 1,
			},
			{"fieldname": "expense_date", "label": "Expense date", "type": "Date", "is_required": 1, **TODAY},
			{"fieldname": "remarks", "label": "Remarks", "type": "Small Text"},
		],
	},
	{
		# Turned on by hive_tasks.sync_form_options, which also fills in the options.
		"action_name": HIVE_ACTION,
		"enabled": 0,
		"custom_function_path": "bwh_bot.api.forms.add_hive_task",
		"success_message": "Hive task created",
		"fields": [
			{"fieldname": "title", "label": "Title", "type": "Data", "is_required": 1},
			{
				"fieldname": "description",
				"label": "Description",
				"type": "Small Text",
				"default_value_type": "Jinja",
				"default_value": "{{ message.content or '' }}\n\n{{ message.message_url }}",
			},
			{"fieldname": "project", "label": "Project", "type": "Select", "is_required": 1},
			{"fieldname": "start_date", "label": "Start", "type": "Date", "is_required": 1, **TODAY},
			{"fieldname": "due_date", "label": "End", "type": "Date", "is_required": 1, **TODAY},
			{"fieldname": "assignee", "label": "Assignee", "type": "Select"},
		],
	},
]


def create_message_actions():
	"""Add missing forms only, so that admins can edit or turn off the ones they have."""
	for action in ACTIONS:
		if frappe.db.exists("Raven Message Action", {"action_name": action["action_name"]}):
			continue
		frappe.get_doc(
			{
				"doctype": "Raven Message Action",
				"action": "Custom Function",
				"title": action["action_name"],
				"enabled": 1,
				**action,
			}
		).insert(ignore_permissions=True)
