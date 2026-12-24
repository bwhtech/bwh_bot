import frappe
from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee, is_holiday
from frappe.utils import (
	add_days,
	add_months,
	escape_html,
	formatdate,
	get_first_day,
	get_last_day,
	getdate,
	strip_html,
	today,
)

from bwh_bot.raven_bot import date_range, post_to_channel
from bwh_bot.wfh import FIRST_HALF, SECOND_HALF

OFFICE_BRANCH = "Jagdalpur HQ"
OFFICE_EMPLOYMENT_TYPE = "Full-time"
OFFICE_HALF = {FIRST_HALF: SECOND_HALF, SECOND_HALF: FIRST_HALF}


def send_daily_leave_notification():
	"""Daily cron: tell the Raven channel about employees on approved leave today."""
	current_day = today()
	leaves = frappe.get_all(
		"Leave Application",
		filters={
			"docstatus": 1,
			"status": "Approved",
			"from_date": ["<=", current_day],
			"to_date": [">=", current_day],
		},
		fields=["employee", "employee_name", "leave_type", "from_date", "to_date", "half_day"],
		order_by="employee_name asc",
	)
	leaves = [leave for leave in leaves if not is_holiday(leave.employee, raise_exception=False)]

	if not leaves:
		return

	lines = []
	for leave in leaves:
		dates = date_range(leave.from_date, leave.to_date)
		half_day_text = " · Half Day" if leave.half_day else ""
		lines.append(f"{_bold(leave.employee_name)} — {leave.leave_type} ({dates}){half_day_text}")

	_post_list("🌴 On Leave Today", lines)


def send_morning_office_notification():
	"""Daily cron: tell the Raven channel who is in the office in the first half."""
	_send_office_notification(FIRST_HALF)


def send_afternoon_office_notification():
	"""Daily cron: tell the Raven channel who is in the office in the second half."""
	_send_office_notification(SECOND_HALF)


def _send_office_notification(half):
	full_day_wfh, office_halves = _get_wfh_employees()
	away_employees = full_day_wfh | _get_employees_with_leave_application()
	employees = frappe.get_all(
		"Employee",
		filters={
			"status": "Active",
			"employment_type": OFFICE_EMPLOYMENT_TYPE,
			"branch": OFFICE_BRANCH,
		},
		fields=["name", "employee_name"],
		order_by="employee_name asc",
	)
	office_employees = [
		employee
		for employee in employees
		if employee.name not in away_employees
		and office_halves.get(employee.name, half) == half
		and not is_holiday(employee.name, raise_exception=False)
	]

	if not office_employees:
		return

	_post_list(
		f"🏢 In the Office Today: {half}", [_bold(employee.employee_name) for employee in office_employees]
	)


def send_holiday_reminder():
	"""Daily cron: tell the Raven channel about a holiday tomorrow. Weekly offs are left out."""
	tomorrow = add_days(today(), 1)
	employees_by_list = _get_employees_by_holiday_list(tomorrow)
	holidays = frappe.get_all(
		"Holiday",
		filters={
			"parenttype": "Holiday List",
			"parent": ["in", list(employees_by_list)],
			"holiday_date": tomorrow,
			"weekly_off": 0,
		},
		fields=["parent", "description", "is_half_day"],
		order_by="parent asc",
	)
	if not holidays:
		return

	lines = []
	for holiday in holidays:
		half_day_text = " (Half Day)" if holiday.is_half_day else ""
		line = f"{_bold(strip_html(holiday.description or '').strip())}{half_day_text}"
		# Employees on another list work tomorrow, so say who is off.
		if len(employees_by_list) > 1:
			line += f" — {escape_html(', '.join(employees_by_list[holiday.parent]))}"
		lines.append(line)
	_post_list(f"🎉 Holiday Tomorrow ({formatdate(tomorrow, 'EEE, d MMM yyyy')})", lines)


def _get_employees_by_holiday_list(date):
	employees_by_list = {}
	for employee in frappe.get_all(
		"Employee",
		filters={"status": "Active"},
		fields=["name", "employee_name"],
		order_by="employee_name asc",
	):
		holiday_list = get_holiday_list_for_employee(employee.name, raise_exception=False, as_on=date)
		# Employees without a list are kept, because they have no holiday tomorrow.
		employees_by_list.setdefault(holiday_list or "", []).append(employee.employee_name)
	return employees_by_list


def _get_wfh_employees():
	"""Return employees at home all day, and the office half of those at home for half of today."""
	current_day = today()
	requests = frappe.get_all(
		"Attendance Request",
		filters={
			"docstatus": 1,
			"reason": "Work From Home",
			"from_date": ["<=", current_day],
			"to_date": [">=", current_day],
		},
		fields=["employee", "custom_wfh_half", "custom_wfh_half_date"],
	)

	full_day_wfh = set()
	office_halves = {}
	for request in requests:
		if request.custom_wfh_half and getdate(request.custom_wfh_half_date) == getdate(current_day):
			office_halves[request.employee] = OFFICE_HALF[request.custom_wfh_half]
		else:
			full_day_wfh.add(request.employee)
	return full_day_wfh, office_halves


def _get_employees_with_leave_application():
	current_day = today()
	return set(
		frappe.get_all(
			"Leave Application",
			filters={
				"docstatus": ["<", 2],
				"status": ["not in", ["Rejected", "Cancelled"]],
				"from_date": ["<=", current_day],
				"to_date": [">=", current_day],
			},
			pluck="employee",
		)
	)


def create_monthly_petty_cash_journal_entry():
	"""Monthly cron: aggregate previous month's petty cash usage into a draft Journal Entry."""
	settings = frappe.get_single("BWH Bot Settings")
	cash_account = settings.default_cash_account
	company = settings.default_company

	if not cash_account or not company:
		frappe.log_error(
			"BWH Bot Settings missing default_cash_account or default_company. "
			"Cannot create petty cash journal entry.",
			"Petty Cash Journal Entry",
		)
		return

	prev_month = add_months(today(), -1)
	from_date = get_first_day(prev_month)
	to_date = get_last_day(prev_month)

	month_label = frappe.utils.formatdate(from_date, "MMMM yyyy")

	# Aggregate draft Petty Cash Usage records by category
	usage_data = frappe.get_all(
		"Petty Cash Usage",
		filters={
			"docstatus": 0,
			"expense_date": ["between", [from_date, to_date]],
		},
		fields=["category", {"SUM": "amount", "as": "total"}],
		group_by="category",
	)

	if not usage_data:
		return

	# Build journal entry rows
	accounts = []
	grand_total = 0

	for row in usage_data:
		category_account = frappe.db.get_value("Petty Cash Category", row.category, "account")
		if not category_account:
			frappe.log_error(
				f"Petty Cash Category '{row.category}' has no linked account. Skipping.",
				"Petty Cash Journal Entry",
			)
			continue

		accounts.append(
			{
				"account": category_account,
				"debit_in_account_currency": row.total,
				"credit_in_account_currency": 0,
			}
		)
		grand_total += row.total

	if not accounts:
		return

	# Credit side: Cash In Hand
	accounts.append(
		{
			"account": cash_account,
			"debit_in_account_currency": 0,
			"credit_in_account_currency": grand_total,
		}
	)

	jv = frappe.get_doc(
		{
			"doctype": "Journal Entry",
			"posting_date": to_date,
			"company": company,
			"voucher_type": "Journal Entry",
			"user_remark": f"Petty Cash Summary for {month_label}",
			"accounts": accounts,
		}
	)
	jv.insert()


def _post_list(title, lines):
	items = "".join(f"<li>{line}</li>" for line in lines)
	post_to_channel(f"<p><strong>{title}</strong></p><ul>{items}</ul>")


def _bold(text):
	return f"<strong>{escape_html(text)}</strong>"
