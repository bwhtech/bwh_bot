from frappe.utils import add_days, getdate
from hrms.hr.doctype.leave_application.leave_application import is_holiday_on

# Leave and work from home shorter than this are approved without an approver.
APPROVAL_NEEDED_FROM_DAYS = 3


def get_consecutive_days(employee, from_date, to_date, days, others):
	"""Days in the unbroken run around this period.

	Looks past holidays, so Friday and Monday are consecutive.
	`others` are the employee's other requests, with from_date, to_date and days.
	"""
	others = list(others)
	start, end = getdate(from_date), getdate(to_date)

	while True:
		before = _next_working_day(employee, start, -1)
		after = _next_working_day(employee, end, 1)
		touching = [other for other in others if other.to_date >= before and other.from_date <= after]
		if not touching:
			return days
		for other in touching:
			others.remove(other)
			start, end = min(start, other.from_date), max(end, other.to_date)
			days += other.days


def _next_working_day(employee, date, step):
	date = add_days(date, step)
	while is_holiday_on(employee, date):
		date = add_days(date, step)
	return date
