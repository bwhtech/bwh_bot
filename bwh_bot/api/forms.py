"""Endpoints behind the BWH Bot forms in Raven. See bwh_bot/message_actions.py for the fields.

Anyone can call these directly, so the employee always comes from the session. Records are
created with the user's own permissions.
"""

import frappe
from frappe import _
from frappe.utils import getdate, today
from raven.api.document_link import get as get_document_link

from bwh_bot.hive_tasks import create_hive_task
from bwh_bot.leave import create_leave_application
from bwh_bot.raven_bot import message, notify_user
from bwh_bot.wfh import FIRST_HALF, FULL_DAY, SECOND_HALF, create_wfh_request


@frappe.whitelist(methods=["POST"])
def apply_for_leave(
	leave_type: str, from_date: str, to_date: str, reason: str, half_day: bool = False
) -> dict:
	if not reason.strip():
		frappe.throw(_("Enter a reason for the leave."))
	_reject_past_date(from_date)
	return _created(
		create_leave_application(get_session_employee(), leave_type, from_date, to_date, half_day, reason)
	)


@frappe.whitelist(methods=["POST"])
def request_wfh(from_date: str, to_date: str, duration: str = FULL_DAY) -> dict:
	if duration not in (FULL_DAY, FIRST_HALF, SECOND_HALF):
		frappe.throw(_("Choose Full Day, First Half or Second Half."))
	_reject_past_date(from_date)
	return _created(create_wfh_request(get_session_employee(), from_date, to_date, duration))


@frappe.whitelist(methods=["POST"])
def add_petty_cash(amount: float, category: str, expense_date: str, remarks: str | None = None) -> dict:
	if amount <= 0:
		frappe.throw(_("Amount must be greater than 0."))

	usage = frappe.get_doc(
		{
			"doctype": "Petty Cash Usage",
			"employee": get_session_employee(),
			"amount": amount,
			"category": category,
			"expense_date": expense_date,
			"remarks": remarks,
		}
	).insert()
	return _created(usage)


@frappe.whitelist(methods=["POST"])
def add_hive_task(
	title: str,
	project: str,
	start_date: str,
	due_date: str,
	assignee: str | None = None,
	description: str | None = None,
) -> dict:
	# Hive is called with a shared API key, so limit this to people who use Raven.
	frappe.only_for("Raven User")
	url, assigned = create_hive_task(title, project, start_date, due_date, assignee, description)

	rows = [("Title", title), ("Project", project), ("Assignee", assignee or "—")]
	if not assigned:
		rows.append(("Note", "Assigning failed. Assign the task in Hive."))
	link = f'<p><a href="{url}">Open in Hive</a></p>'
	notify_user(frappe.session.user, message("✅ Hive task created", rows) + link)
	return {"link": url}


def get_session_employee():
	employee = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"})
	if not employee:
		frappe.throw(_("You are not linked to an active employee record."))
	return employee


def _created(doc):
	"""Raven shows a View button for `link`."""
	link = get_document_link(doc.doctype, doc.name, with_site_url=False)
	return {"doctype": doc.doctype, "document": doc.name, "link": link}


def _reject_past_date(from_date):
	"""Short requests are approved without anyone checking, so they cannot cover days that have passed."""
	if getdate(from_date) < getdate(today()):
		frappe.throw(_("Past dates are not allowed. Ask HR to add them."))
