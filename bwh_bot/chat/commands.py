"""The commands people can type to BWH Bot.

A command reads its values from the text, names the first one still missing, and saves
through the same functions as the forms.
"""

import re
from datetime import timedelta
from typing import ClassVar

import frappe
from frappe import _
from frappe.utils import flt, fmt_money, formatdate, getdate, today
from hrms.hr.doctype.leave_application.leave_application import (
	get_employee_leave_approver,
	get_number_of_leave_days,
)

from bwh_bot.api import forms
from bwh_bot.chat.parsing import (
	HALF_DAY,
	clean_note,
	find_note,
	take_amount,
	take_choice,
	take_dates,
	take_half,
)
from bwh_bot.raven_bot import message
from bwh_bot.wfh import FULL_DAY, get_wfh_values


class Command:
	keyword = ""  # regex that starts the command
	example = ""
	change_example = ""  # a change people may type instead of "yes"
	note_field = None  # takes the text that is left over
	permission = ()  # doctype and permission type needed to save
	sends_result_by_dm = False  # saving already sends the person a direct message
	questions: ClassVar[dict] = {}  # required values, in the order they are asked for

	def __init__(self, values=None):
		self.values = frappe._dict(values or {})
		self.warning = None  # shown above the next question

	def check_permission(self):
		if not frappe.has_permission(*self.permission):
			frappe.throw(
				_("You do not have permission to do this. Ask HR for access."), frappe.PermissionError
			)

	def read(self, text):
		"""Fill in the values found in the text after the keyword."""
		rest = self.read_values(text)
		if self.note_field:
			self.values[self.note_field] = clean_note(rest)

	def read_values(self, text):
		"""Fill in every value found, except the note. Returns the rest of the text."""
		raise NotImplementedError

	def answer(self, field, text):
		"""Fill in the value that was asked for."""
		if field == self.note_field:
			self.values[field] = text
		else:
			self.read_values(text)

	def correct(self, text):
		"""Change values before saving. Returns whether anything was understood."""
		if self.note_field and (note := find_note(text)):
			self.values[self.note_field] = note
			return True
		return self.read_values(text).split() != text.split()

	def missing(self):
		return next((field for field in self.questions if not self.values.get(field)), None)

	def question(self, field):
		return self.questions[field]

	def summary(self):
		raise NotImplementedError

	def save(self):
		"""Returns the result to send."""
		raise NotImplementedError

	def read_dates(self, text, days_back):
		now = getdate(today())
		start, end, rest = take_dates(text, now, now - timedelta(days=days_back))
		if start:
			self.values.update(from_date=str(start), to_date=str(end))
		return rest

	def read_upcoming_dates(self, text):
		# Recent dates are recognised to refuse them. Otherwise "20 dec" would become next year.
		rest = self.read_dates(text, days_back=30)
		if self.values.from_date and getdate(self.values.from_date) < getdate(today()):
			self.values.update(from_date=None, to_date=None)
			self.warning = "Past dates are not allowed. Ask HR to add them."
		return rest

	def dates(self):
		start, end = (formatdate(self.values[key], "EEE, d MMM yyyy") for key in ("from_date", "to_date"))
		return start if start == end else f"{start} → {end}"


class LeaveCommand(Command):
	keyword = "leave"
	example = "leave casual 5 jan to 6 jan family function"
	permission = ("Leave Application", "create")
	change_example = "half day"
	note_field = "reason"
	sends_result_by_dm = True
	questions: ClassVar[dict] = {
		"leave_type": "Which type of leave?",
		"from_date": "Which dates? For example: <code>5 jan to 6 jan</code>",
		"reason": "What is the reason?",
	}

	def read_values(self, text):
		text = self.read_upcoming_dates(self.read_type(text))
		half, text = take_half(text)
		if half:
			self.values.half_day = int(half != FULL_DAY)
		return text

	def read_type(self, text):
		leave_type, rest = take_choice(text, self.leave_types(), optional_suffix="Leave")
		if leave_type:
			self.values.leave_type = leave_type
		return rest

	def question(self, field):
		if field == "leave_type":
			return f"{self.questions[field]} {_options(self.leave_types())}"
		return super().question(field)

	def leave_types(self):
		return frappe.get_all("Leave Type", pluck="name", order_by="name")

	def summary(self):
		values = self.values
		days = get_number_of_leave_days(
			forms.get_session_employee(),
			values.leave_type,
			values.from_date,
			values.to_date,
			values.half_day,
			values.from_date if values.half_day else None,
		)
		rows = [("Type", values.leave_type), ("Dates", self.dates()), ("Days", f"{days:g}")]
		if values.half_day:
			rows.append(("Half day", formatdate(values.from_date, "EEE, d MMM")))
		return message("🌴 Apply for leave?", [*rows, ("Reason", values.reason)])

	def save(self):
		values = self.values
		leave = forms.apply_for_leave(
			values.leave_type, values.from_date, values.to_date, values.reason, bool(values.half_day)
		)
		if frappe.db.get_value("Leave Application", leave["document"], "status") == "Approved":
			return "<p>✅ Leave approved.</p>"
		return _approval_pending("Leave")


class WFHCommand(Command):
	keyword = r"wfh|work from home"
	example = "wfh tomorrow first half"
	change_example = "first half"
	permission = ("Attendance Request", "create")
	sends_result_by_dm = True
	questions: ClassVar[dict] = {
		"from_date": "Which dates? For example: <code>tomorrow</code> or <code>5 jan to 6 jan</code>",
		"duration": "Which half do you work from home: <code>first half</code> or <code>second half</code>?",
	}

	def read(self, text):
		self.values.duration = FULL_DAY
		self.read_values(text)

	def read_values(self, text):
		text = self.read_upcoming_dates(text)
		half, text = take_half(text)
		if half:
			# "half day" does not say which half, so that is asked.
			self.values.duration = None if half == HALF_DAY else half
		return text

	def answer(self, field, text):
		if field == "duration" and "half" not in text.lower():
			text += " half"
		self.read_values(text)

	def summary(self):
		values = self.values
		wfh = get_wfh_values(values.from_date, values.to_date, values.duration)
		rows = [("Dates", self.dates()), ("Days", f"{wfh['custom_total_wfh_days']:g}")]
		if values.duration == FULL_DAY:
			rows.append(("Duration", "Full day"))
		else:
			half_date = formatdate(wfh["custom_wfh_half_date"], "EEE, d MMM")
			rows.append(("Half day", f"{wfh['custom_wfh_half']} on {half_date}"))
		return message("🏠 Work from home?", rows)

	def save(self):
		request = forms.request_wfh(self.values.from_date, self.values.to_date, self.values.duration)
		if frappe.db.get_value("Attendance Request", request["document"], "docstatus") == 1:
			return "<p>✅ Work from home approved.</p>"
		return _approval_pending("Work from home")


class CashCommand(Command):
	keyword = r"petty cash|cash"
	example = "cash 250 food snacks"
	change_example = "300"
	permission = ("Petty Cash Usage", "create")
	note_field = "remarks"
	questions: ClassVar[dict] = {"amount": "How much did you spend?", "category": "Which category?"}

	def read(self, text):
		self.values.update(from_date=today(), to_date=today())
		super().read(text)

	def read_values(self, text):
		# An expense is in the past, so "20 dec" is the latest 20 December.
		text = self.read_dates(text, days_back=364)
		amount, text = take_amount(text)
		category, text = take_choice(text, self.categories())
		if amount is not None:
			self.values.amount = amount
		if category:
			self.values.category = category
		return text

	def question(self, field):
		if field == "category":
			return f"{self.questions[field]} {_options(self.categories())}"
		return super().question(field)

	def categories(self):
		return frappe.get_all("Petty Cash Category", pluck="name", order_by="name")

	def summary(self):
		values = self.values
		rows = [
			("Amount", fmt_money(flt(values.amount), precision=2)),
			("Category", values.category),
			("Date", formatdate(values.from_date, "EEE, d MMM yyyy")),
		]
		if values.remarks:
			rows.append(("Remarks", values.remarks))
		return message("💵 Add petty cash expense?", rows)

	def save(self):
		values = self.values
		forms.add_petty_cash(values.amount, values.category, values.from_date, values.remarks)
		return "<p>✅ Petty cash expense saved.</p>"


COMMANDS = {"leave": LeaveCommand, "wfh": WFHCommand, "cash": CashCommand}


def find_command(text):
	"""Returns the command name and the text after its keyword, or (None, text)."""
	for name, command in COMMANDS.items():
		if match := re.match(rf"/?(?:{command.keyword})\b", text, re.IGNORECASE):
			return name, text[match.end() :]
	return None, text


def _approval_pending(what):
	approver = get_employee_leave_approver(forms.get_session_employee())
	name = frappe.utils.escape_html(frappe.utils.get_fullname(approver) if approver else "HR")
	return f"<p>⏳ {what} saved as a draft. Approval pending from {name}. I will message you when it is approved.</p>"


def _options(names):
	return ", ".join(frappe.utils.escape_html(name) for name in names)
