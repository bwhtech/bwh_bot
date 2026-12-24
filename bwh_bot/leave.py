import frappe
from frappe import _
from hrms.hr.doctype.leave_application.leave_application import get_employee_leave_approver
from hrms.hr.doctype.leave_block_list.leave_block_list import get_applicable_block_dates

from bwh_bot.approval import APPROVAL_NEEDED_FROM_DAYS, get_consecutive_days
from bwh_bot.raven_bot import date_range, message, notify_user


def create_leave_application(employee, leave_type, from_date, to_date, half_day, reason):
	leave = frappe.get_doc(
		{
			"doctype": "Leave Application",
			"employee": employee,
			"leave_type": leave_type,
			"from_date": from_date,
			"to_date": to_date,
			"half_day": half_day,
			"half_day_date": from_date if half_day else None,
			"description": reason,
			"leave_approver": get_leave_approver(employee),
			"status": "Open",
			"follow_via_email": 0,
		}
	).insert()

	if _can_auto_approve(leave):
		leave.status = "Approved"
		# Employees cannot submit leave themselves. The checks above stand in for the approver.
		leave.flags.ignore_permissions = True
		leave.submit()
		# on_leave_application_submit tells the employee and the channel.
		_notify_approver("🌴 Leave approved automatically", leave)
	else:
		notify_user(frappe.session.user, _leave_message("⏳ Leave approval pending", leave), leave)
		_notify_approver(
			"⏳ Your approval is needed: leave",
			leave,
			"<p>Open the request below, set the status to Approved or Rejected, and submit it.</p>",
		)
	return leave


def get_leave_approver(employee):
	"""Resolve the approver as the desk form does, because Frappe HR only checks that it is set."""
	approver = get_employee_leave_approver(employee)
	if not approver and frappe.db.get_single_value(
		"HR Settings", "leave_approver_mandatory_in_leave_application"
	):
		frappe.throw(
			_("No leave approver is set for you. Ask HR to set one on your Employee record or department.")
		)
	return approver


def on_leave_application_submit(doc, method):
	"""Tell the employee the decision, and the channel who is away.

	Runs on submit because a saved status can still change.
	"""
	user = frappe.db.get_value("Employee", doc.employee, "user_id")
	if user:
		emoji = "✅" if doc.status == "Approved" else "❌"
		notify_user(user, _leave_message(f"{emoji} Leave {doc.status.lower()}", doc), doc)

	if doc.status == "Approved":
		# After commit, so that a Raven failure cannot undo the approval.
		frappe.enqueue(
			"bwh_bot.raven_bot.post_to_channel",
			enqueue_after_commit=True,
			html=_leave_message("🌴 On leave", doc),
		)


def _can_auto_approve(leave):
	if frappe.db.get_single_value("HR Settings", "prevent_self_leave_approval"):
		return False
	if get_applicable_block_dates(
		leave.from_date, leave.to_date, leave.employee, leave.company, leave_type=leave.leave_type
	):
		return False
	return get_consecutive_leave_days(leave) < APPROVAL_NEEDED_FROM_DAYS


def get_consecutive_leave_days(leave):
	"""Count every leave type and look past holidays. Frappe HR's own check does neither."""
	others = frappe.get_all(
		"Leave Application",
		filters={
			"employee": leave.employee,
			"name": ["!=", leave.name],
			"docstatus": ["!=", 2],
			"status": ["in", ["Open", "Approved"]],
		},
		fields=["from_date", "to_date", "total_leave_days as days"],
	)
	return get_consecutive_days(
		leave.employee, leave.from_date, leave.to_date, leave.total_leave_days, others
	)


def _notify_approver(title, leave, instruction=""):
	if leave.leave_approver and leave.leave_approver != frappe.session.user:
		notify_user(leave.leave_approver, _leave_message(title, leave) + instruction, leave)


def _leave_message(title, leave):
	rows = [
		("Employee", leave.employee_name),
		("Type", leave.leave_type),
		("Dates", date_range(leave.from_date, leave.to_date)),
		("Days", f"{leave.total_leave_days:g}"),
	]
	if leave.description:
		rows.append(("Reason", leave.description))
	return message(title, rows)
