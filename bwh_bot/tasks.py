import frappe
from erpnext.setup.doctype.employee.employee import is_holiday
from frappe.utils import add_months, get_first_day, get_last_day, getdate, today

from bwh_bot.handlers.wfh import FIRST_HALF, SECOND_HALF
from bwh_bot.telegram_utils import broadcast_to_whitelisted_chats

OFFICE_BRANCH = "Jagdalpur HQ"
OFFICE_EMPLOYMENT_TYPE = "Full-time"
OFFICE_HALF = {FIRST_HALF: SECOND_HALF, SECOND_HALF: FIRST_HALF}


def _format_date_range(from_date, to_date):
	from_str = frappe.utils.formatdate(from_date, "d MMM")
	if str(from_date) == str(to_date):
		return from_str
	return f"{from_str} → {frappe.utils.formatdate(to_date, 'd MMM')}"


def send_daily_leave_notification():
	"""Daily cron: notify whitelisted chats about employees on approved leave today."""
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
		date_range = _format_date_range(leave.from_date, leave.to_date)
		half_day_text = " · Half Day" if leave.half_day else ""
		lines.append(f"• <b>{leave.employee_name}</b> — {leave.leave_type} ({date_range}){half_day_text}")

	message = "🌴 <b>On Leave Today</b>\n\n" + "\n".join(lines)
	broadcast_to_whitelisted_chats(message)


def send_daily_office_notification():
	"""Daily cron: notify whitelisted chats about employees coming to the office today."""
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
		if employee.name not in away_employees and not is_holiday(employee.name, raise_exception=False)
	]

	if not office_employees:
		return

	lines = []
	for employee in office_employees:
		office_half = office_halves.get(employee.name)
		half_text = f" ({office_half.capitalize()})" if office_half else ""
		lines.append(f"• <b>{employee.employee_name}</b>{half_text}")
	message = "🏢 <b>People Coming to Office Today</b>\n\n" + "\n".join(lines)
	broadcast_to_whitelisted_chats(message)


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
		fields=["category", "sum(amount) as total"],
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
