# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt
"""Tests for the /wfh conversation and the office notification.

Telegram and HR queries are patched out, so these run without HRMS.
"""

from importlib.util import find_spec
from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from bwh_bot.handlers.wfh import FIRST_HALF, SECOND_HALF, WFHConversation

CHAT_ID = 987002
TG_USER_ID = 424243
FROM_DATE = "2026-03-23"
TO_DATE = "2026-03-25"


class TestWFHConversation(IntegrationTestCase):
	def setUp(self):
		self.messages = []
		self.handler = WFHConversation()
		self.ctx = {"chat_id": CHAT_ID, "message_id": 1, "callback_query_id": "cq1"}
		for name in ("send_message", "edit_message_text", "answer_callback_query"):
			patcher = patch(f"bwh_bot.handlers.wfh.{name}", side_effect=self._capture(name))
			patcher.start()
			self.addCleanup(patcher.stop)

		self.state = self.handler.get_or_create_state(CHAT_ID, TG_USER_ID)
		self.handler.update_state(self.state, "start", {"employee": "EMP-1"})
		self.act("from", FROM_DATE)

	def _capture(self, name):
		def capture(*args, **kwargs):
			if name != "answer_callback_query":
				self.messages.append((args[-1], kwargs.get("reply_markup")))

		return capture

	def act(self, action, value=None):
		self.handler.on_action(action, value, self.state, self.ctx)

	def request_values(self):
		return self.handler._attendance_request_values(self.handler.get_data(self.state))

	def test_full_day_stores_no_half(self):
		self.act("to", TO_DATE)
		values = self.request_values()
		self.assertEqual(values["custom_total_wfh_days"], 3)
		self.assertIsNone(values["custom_wfh_half"])
		self.assertIsNone(values["custom_wfh_half_date"])

	def test_half_day_asks_which_half(self):
		self.act("to", FROM_DATE)
		self.act("half_day", "1")
		text, markup = self.messages[-1]
		self.assertIn("Which half", text)
		callbacks = [button.callback_data for button in markup.inline_keyboard[0]]
		self.assertEqual(callbacks, ["wfh:half:First Half", "wfh:half:Second Half"])

		self.act("half", SECOND_HALF)
		self.assertIn(f"Second Half on {FROM_DATE}", self.messages[-1][0])
		self.assertEqual(self.request_values()["custom_total_wfh_days"], 0.5)

	def test_half_day_date_keeps_the_period_unbroken(self):
		self.act("to", TO_DATE)
		self.act("half", FIRST_HALF)
		self.assertEqual(self.request_values()["custom_wfh_half_date"], TO_DATE)
		self.act("half", SECOND_HALF)
		self.assertEqual(self.request_values()["custom_wfh_half_date"], FROM_DATE)

	def test_full_day_clears_half(self):
		self.act("to", FROM_DATE)
		self.act("half", FIRST_HALF)
		self.act("half_day", "0")
		self.assertIsNone(self.request_values()["custom_wfh_half"])

	def test_new_to_date_clears_half(self):
		self.act("to", FROM_DATE)
		self.act("half", FIRST_HALF)
		self.handler.update_state(self.state, "awaiting_to_date")
		self.handler.on_text_input(self.state, CHAT_ID, TO_DATE)
		self.assertIsNone(self.request_values()["custom_wfh_half"])
		self.assertIn("Full Day", self.messages[-1][0])

	def test_back_from_half_shows_summary(self):
		self.act("to", FROM_DATE)
		self.act("half_day", "1")
		self.handler.on_back(self.state, self.ctx)
		self.assertEqual(self.state.step, "confirm")
		self.assertIn("Summary", self.messages[-1][0])


@skipUnless(find_spec("erpnext"), "bwh_bot.tasks imports ERPNext")
class TestOfficeNotification(IntegrationTestCase):
	def notify(self, requests):
		from bwh_bot import tasks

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
			patch.object(tasks, "broadcast_to_whitelisted_chats") as broadcast,
		):
			tasks.send_daily_office_notification()
		return broadcast.call_args.args[0]

	def wfh(self, half=None, date=None):
		return {"employee": "E1", "custom_wfh_half": half, "custom_wfh_half_date": date}

	def test_shows_the_office_half(self):
		message = self.notify([self.wfh(FIRST_HALF, today())])
		self.assertIn("<b>Ada</b> (Second half)", message)
		self.assertTrue(message.endswith("<b>Grace</b>"))
		self.assertIn("<b>Ada</b> (First half)", self.notify([self.wfh(SECOND_HALF, today())]))

	def test_full_wfh_day_is_left_out(self):
		self.assertNotIn("Ada", self.notify([self.wfh()]))
		self.assertNotIn("Ada", self.notify([self.wfh(FIRST_HALF, add_days(today(), 1))]))
