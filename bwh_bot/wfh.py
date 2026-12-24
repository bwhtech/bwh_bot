import frappe
from frappe.utils import add_days, date_diff
from hrms.hr.doctype.leave_application.leave_application import get_employee_leave_approver, is_holiday_on

from bwh_bot.approval import APPROVAL_NEEDED_FROM_DAYS, get_consecutive_days
from bwh_bot.raven_bot import date_range, message, notify_user

FULL_DAY = "Full Day"
FIRST_HALF = "First Half"
SECOND_HALF = "Second Half"


def create_wfh_request(employee, from_date, to_date, duration):
	request = frappe.get_doc(
		{
			"doctype": "Attendance Request",
			"employee": employee,
			"from_date": from_date,
			"to_date": to_date,
			"reason": "Work From Home",
			**get_wfh_values(from_date, to_date, duration),
		}
	).insert()

	if get_consecutive_wfh_days(request) < APPROVAL_NEEDED_FROM_DAYS:
		# Employees cannot submit the request themselves. The check above stands in for the approver.
		request.flags.ignore_permissions = True
		request.submit()
		# on_attendance_request_submit tells the employee and the channel.
		_notify_approver("🏠 Work from home approved automatically", request)
	else:
		notify_user(frappe.session.user, _wfh_message("⏳ Work from home approval pending", request), request)
		_notify_approver(
			"⏳ Your approval is needed: work from home",
			request,
			"<p>Open the request below and submit it to approve.</p>",
		)
	return request


def get_consecutive_wfh_days(request):
	others = frappe.get_all(
		"Attendance Request",
		filters={
			"employee": request.employee,
			"name": ["!=", request.name],
			"docstatus": ["!=", 2],
			"reason": "Work From Home",
		},
		fields=["employee", "from_date", "to_date", "custom_wfh_half"],
	)
	for other in others:
		other.days = _working_days(other)
	return get_consecutive_days(
		request.employee, request.from_date, request.to_date, _working_days(request), others
	)


def on_attendance_request_submit(doc, method):
	"""Tell the employee and the channel that the work from home request is approved."""
	if doc.reason != "Work From Home":
		return

	# After commit, so that a Raven failure cannot undo the approval.
	frappe.enqueue(
		"bwh_bot.raven_bot.post_to_channel",
		enqueue_after_commit=True,
		html=_wfh_message("🏠 Work from home", doc),
	)
	user = frappe.db.get_value("Employee", doc.employee, "user_id")
	if user:
		notify_user(user, _wfh_message("✅ Work from home approved", doc), doc)


def get_wfh_values(from_date, to_date, duration):
	"""Record half days in custom fields. The standard Half Day checkbox would mark the other half absent."""
	days = date_diff(to_date, from_date) + 1
	if duration == FULL_DAY:
		return {"custom_total_wfh_days": days, "custom_wfh_half": None, "custom_wfh_half_date": None}

	return {
		"custom_total_wfh_days": days - 0.5,
		"custom_wfh_half": duration,
		# Keep the period unbroken: it starts with a second half or ends with a first half.
		"custom_wfh_half_date": from_date if duration == SECOND_HALF else to_date,
	}


def _working_days(request):
	"""Leave out holidays, as Frappe HR does for leave."""
	dates = [
		add_days(request.from_date, day) for day in range(date_diff(request.to_date, request.from_date) + 1)
	]
	days = sum(not is_holiday_on(request.employee, date) for date in dates)
	return days - 0.5 if request.custom_wfh_half else days


def _notify_approver(title, request, instruction=""):
	approver = get_employee_leave_approver(request.employee)
	if approver and approver != frappe.session.user:
		notify_user(approver, _wfh_message(title, request) + instruction, request)


def _wfh_message(title, request):
	# Requests made on the desk do not have the custom fields filled in.
	days = request.custom_total_wfh_days or date_diff(request.to_date, request.from_date) + 1
	rows = [
		("Employee", request.employee_name),
		("Dates", date_range(request.from_date, request.to_date)),
		("Days", f"{days:g}"),
	]
	if request.custom_wfh_half:
		half_date = date_range(request.custom_wfh_half_date, request.custom_wfh_half_date)
		rows.append(("Half day", f"{request.custom_wfh_half} on {half_date}"))
	return message(title, rows)
