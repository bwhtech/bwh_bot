# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, today

from bwh_bot import tasks
from bwh_bot.wfh import (
	FIRST_HALF,
	FULL_DAY,
	SECOND_HALF,
	create_wfh_request,
	get_consecutive_wfh_days,
	get_wfh_values,
	on_attendance_request_submit,
)

FROM_DATE = "2026-03-23"
TO_DATE = "2026-03-25"


class TestWFHValues(IntegrationTestCase):
	def test_full_day_stores_no_half(self):
		values = get_wfh_values(FROM_DATE, TO_DATE, FULL_DAY)
		self.assertEqual(values["custom_total_wfh_days"], 3)
		self.assertIsNone(values["custom_wfh_half"])
		self.assertIsNone(values["custom_wfh_half_date"])

	def test_half_day_date_keeps_the_period_unbroken(self):
		first = get_wfh_values(FROM_DATE, TO_DATE, FIRST_HALF)
		second = get_wfh_values(FROM_DATE, TO_DATE, SECOND_HALF)
		self.assertEqual(first["custom_wfh_half_date"], TO_DATE)
		self.assertEqual(second["custom_wfh_half_date"], FROM_DATE)
		self.assertEqual(first["custom_total_wfh_days"], 2.5)


class TestOfficeNotification(IntegrationTestCase):
	def notify(self, requests, send=tasks.send_morning_office_notification):
		records = {
			"Attendance Request": [frappe._dict(request) for request in requests],
			"Leave Application": [],
			"Employee": [
				frappe._dict(name="E1", employee_name="Ada"),
				frappe._dict(name="E2", employee_name="Grace"),
			],
		}
		original_get_all = frappe.get_all

		def get_all(doctype, *args, **kwargs):
			return records[doctype] if doctype in records else original_get_all(doctype, *args, **kwargs)

		with (
			patch.object(tasks.frappe, "get_all", side_effect=get_all),
			patch.object(tasks, "is_holiday", return_value=False),
			patch.object(tasks, "post_to_channel") as post,
		):
			send()
		return post.call_args.args[0]

	def wfh(self, half=None, date=None):
		return {"employee": "E1", "custom_wfh_half": half, "custom_wfh_half_date": date}

	def test_each_list_has_only_people_in_that_half(self):
		home_first_half = [self.wfh(FIRST_HALF, today())]
		morning = self.notify(home_first_half)
		self.assertIn("First Half", morning)
		self.assertNotIn("Ada", morning)
		self.assertIn("Grace", morning)

		afternoon = self.notify(home_first_half, tasks.send_afternoon_office_notification)
		self.assertIn("Second Half", afternoon)
		self.assertIn("Ada", afternoon)
		self.assertIn("Grace", afternoon)

	def test_full_wfh_day_is_left_out(self):
		self.assertNotIn("Ada", self.notify([self.wfh()]))
		self.assertNotIn("Ada", self.notify([self.wfh(FIRST_HALF, add_days(today(), 1))]))


class TestWFHApproval(IntegrationTestCase):
	def approve(self, reason):
		request = frappe._dict(
			doctype="Attendance Request",
			name="ARQ-1",
			employee="E1",
			employee_name="Ada",
			from_date=FROM_DATE,
			to_date=TO_DATE,
			reason=reason,
		)
		with (
			patch("bwh_bot.wfh.frappe.db.get_value", return_value="ada"),
			patch("bwh_bot.wfh.frappe.enqueue") as post,
			patch("bwh_bot.wfh.notify_user") as notify,
		):
			on_attendance_request_submit(request, "on_submit")
		return post, notify

	def test_employee_and_channel_hear_about_approval(self):
		post, notify = self.approve("Work From Home")
		# Works without the custom fields, as for requests made on the desk.
		self.assertIn("<strong>Days:</strong> 3", post.call_args.kwargs["html"])
		self.assertEqual(notify.call_args.args[0], "ada")

	def test_other_requests_are_ignored(self):
		post, notify = self.approve("On Duty")
		post.assert_not_called()
		notify.assert_not_called()


class TestAutoApproval(IntegrationTestCase):
	"""2026-08-03 is a Monday."""

	WEEKEND = (getdate("2026-08-08"), getdate("2026-08-09"))

	def wfh(self, from_date, to_date, half=None):
		return frappe._dict(
			name="new",
			employee="E1",
			from_date=getdate(from_date),
			to_date=getdate(to_date),
			custom_wfh_half=half,
		)

	def count(self, new, *others):
		def is_holiday_on(employee, date):
			return getdate(date) in self.WEEKEND

		with (
			patch("bwh_bot.wfh.frappe.get_all", return_value=list(others)),
			patch("bwh_bot.wfh.is_holiday_on", side_effect=is_holiday_on),
			patch("bwh_bot.approval.is_holiday_on", side_effect=is_holiday_on),
		):
			return get_consecutive_wfh_days(new)

	def test_counts_working_days_and_adjacent_requests(self):
		friday, monday = self.wfh("2026-08-07", "2026-08-07"), self.wfh("2026-08-10", "2026-08-10")
		self.assertEqual(self.count(self.wfh("2026-08-07", "2026-08-10")), 2)
		self.assertEqual(self.count(monday, friday), 2)
		self.assertEqual(self.count(self.wfh("2026-08-11", "2026-08-11", FIRST_HALF), friday, monday), 2.5)

	def is_submitted(self, days):
		with (
			patch("bwh_bot.wfh.frappe.get_doc") as get_doc,
			patch("bwh_bot.wfh.get_consecutive_wfh_days", return_value=days),
			patch("bwh_bot.wfh.get_employee_leave_approver", return_value=None),
			patch("bwh_bot.wfh._wfh_message", return_value=""),
			patch("bwh_bot.wfh.notify_user"),
		):
			create_wfh_request("E1", FROM_DATE, TO_DATE, FULL_DAY)
			return get_doc.return_value.insert.return_value.submit.called

	def test_only_under_three_days_is_submitted(self):
		self.assertTrue(self.is_submitted(2.5))
		self.assertFalse(self.is_submitted(3))
