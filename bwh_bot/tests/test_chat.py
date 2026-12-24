# Copyright (c) 2026, BWH Studios and Contributors
# See license.txt

from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from bwh_bot.chat.commands import LeaveCommand, WFHCommand
from bwh_bot.chat.conversation import (
	Conversation,
	_error_text,
	_without_tag,
	on_raven_message,
	on_raven_message_update,
	reply_to,
)
from bwh_bot.chat.parsing import clean_note, take_amount, take_choice, take_dates

TODAY = date(2026, 12, 24)  # a Thursday
LAST_MONTH = date(2026, 11, 24)


class TestParsing(IntegrationTestCase):
	def test_dates(self):
		for text, start, end in (
			("tomorrow", (2026, 12, 25), None),
			("monday", (2026, 12, 28), None),
			("day before yesterday", (2026, 12, 22), None),
			("the day after tomorrow", (2026, 12, 26), None),
			("tomorrow to day after tomorrow", (2026, 12, 25), (2026, 12, 26)),
			("friday to monday", (2026, 12, 25), (2026, 12, 28)),
			("5 jan", (2027, 1, 5), None),
			("20 dec", (2026, 12, 20), None),
			("5 jan to 6 jan", (2027, 1, 5), (2027, 1, 6)),
			("from 5-6 January", (2027, 1, 5), (2027, 1, 6)),
			("5th to 6th jan", (2027, 1, 5), (2027, 1, 6)),
			("30 dec till 2 jan", (2026, 12, 30), (2027, 1, 2)),
			("jan 5, 2028", (2028, 1, 5), None),
			("2027-01-05 to 2027-01-06", (2027, 1, 5), (2027, 1, 6)),
			("05/01/2027", (2027, 1, 5), None),
		):
			with self.subTest(text):
				found = take_dates(f"casual {text} trip", TODAY, LAST_MONTH)
				self.assertEqual(found[:2], (date(*start), date(*(end or start))))
				self.assertEqual(found[2].split(), ["casual", "trip"])

	def test_impossible_dates_are_not_guessed(self):
		for text in ("31 feb", "6 jan to 5 jan", "2027-13-01", "5", "may be late", "secondary"):
			with self.subTest(text):
				self.assertEqual(take_dates(text, TODAY, LAST_MONTH), (None, None, text))

	def test_amount(self):
		for text, amount in (
			("250 food", 250),
			("₹1,250.50 cab", 1250.5),
			("Rs. 40 tea", 40),
			("food", None),
		):
			self.assertEqual(take_amount(text)[0], amount)

	def test_first_choice_named_wins(self):
		types = ["Casual Leave", "Sick Leave"]
		self.assertEqual(take_choice("casual leave for sick mother", types, "Leave")[0], "Casual Leave")
		self.assertEqual(take_choice("sick", types, "Leave")[0], "Sick Leave")
		self.assertIsNone(take_choice("sickness", types, "Leave")[0])

	def test_note_loses_its_connecting_word(self):
		self.assertEqual(clean_note("  for  family function. "), "family function")
		self.assertEqual(clean_note("forest trip"), "forest trip")

	def test_text_around_the_tag(self):
		self.assertEqual(_without_tag("@BWH Bot wfh  tomorrow"), "wfh tomorrow")
		self.assertEqual(_without_tag("wfh tomorrow @BWH Bot"), "wfh tomorrow")


class TestErrorText(IntegrationTestCase):
	def test_table_of_dates_is_readable(self):
		table = [["Date", "Reason", "Action"], ["24-02-2027", "On Leave", "Skip"]]
		self.assertEqual(_error_text(frappe.ValidationError(table)), "24-02-2027: On Leave")
		self.assertEqual(_error_text(frappe.ValidationError("<b>No</b> balance")), "No balance")


class ConversationTestCase(IntegrationTestCase):
	def setUp(self):
		self.conversation = Conversation("bwh-bot-test")
		self.addCleanup(frappe.cache.delete_value, self.conversation.key)
		for target, options in (
			("bwh_bot.chat.commands.today", {"return_value": str(TODAY)}),
			("bwh_bot.chat.commands.get_number_of_leave_days", {"return_value": 2}),
			("bwh_bot.chat.commands.forms.get_session_employee", {"return_value": "E1"}),
			("bwh_bot.chat.commands.get_employee_leave_approver", {"return_value": None}),
			(
				"bwh_bot.chat.commands.LeaveCommand.leave_types",
				{"return_value": ["Casual Leave", "Sick Leave"]},
			),
			("bwh_bot.chat.commands.CashCommand.categories", {"return_value": ["Food", "Travel"]}),
		):
			patcher = patch(target, **options)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.leave = self.patch_form("apply_for_leave")
		self.leave.return_value = {"document": "LAP-1"}
		self.wfh = self.patch_form("request_wfh")
		self.wfh.return_value = {"document": "ARQ-1"}
		self.cash = self.patch_form("add_petty_cash")

	def patch_form(self, name):
		patcher = patch(f"bwh_bot.chat.commands.forms.{name}")
		self.addCleanup(patcher.stop)
		return patcher.start()

	def say(self, text, is_answer=True):
		return self.conversation.handle(text, is_answer)


class TestConversation(ConversationTestCase):
	def test_leave_is_saved_only_after_yes(self):
		reply = self.say("@BWH Bot leave casual 5 jan to 6 jan family function", is_answer=False)
		self.assertIn("Tue, 5 Jan 2027 → Wed, 6 Jan 2027", reply)
		self.leave.assert_not_called()

		self.say("Yes")
		self.leave.assert_called_once_with(
			"Casual Leave", "2027-01-05", "2027-01-06", "family function", False
		)

	def test_missing_values_are_asked_for(self):
		self.assertIn("Casual Leave, Sick Leave", self.say("leave"))
		self.assertIn("Which dates", self.say("sick"))
		self.assertIn("reason", self.say("tomorrow half day"))
		# The whole answer is the reason, even with a command or a date in it.
		self.assertIn("Reply <code>yes</code>", self.say("leave for checkup today"))
		self.say("yes")
		self.leave.assert_called_once_with(
			"Sick Leave", "2026-12-25", "2026-12-25", "leave for checkup today", True
		)

	def test_unclear_answer_is_asked_again(self):
		self.say("leave sick")
		self.assertIn("Which dates", self.say("whenever"))

	def test_result_says_that_approval_is_pending(self):
		thread = Conversation(self.conversation.user, thread="T1")
		self.addCleanup(frappe.cache.delete_value, thread.key)
		thread.handle("wfh tomorrow", is_answer=False)
		self.assertIn("Approval pending from HR", thread.handle("yes", is_answer=True))

	def test_past_dates_are_refused(self):
		# "20 dec" is four days ago, and must not become next year.
		for text in ("wfh yesterday", "wfh 20 dec", "leave yesterday", "wfh yesterday to tomorrow"):
			with self.subTest(text):
				self.assertIn("Past dates are not allowed", self.say(text, is_answer=False))
		self.assertIn("Past dates are not allowed", self.say("yesterday"))
		self.assertIn("Reply <code>yes</code>", self.say("today"))
		# A past date typed as a change is refused too.
		self.assertIn("Past dates are not allowed", self.say("yesterday"))
		self.say("yes")
		self.wfh.assert_not_called()

	def test_changes_before_yes(self):
		self.say("wfh")
		self.say("today")
		self.assertIn("First Half", self.say("first half"))
		self.assertIn("Full day", self.say("full day"))
		self.assertIn("Which half", self.say("half day"))
		self.say("second half")
		self.say("tomorrow")
		self.say("yes")
		self.wfh.assert_called_once_with("2026-12-25", "2026-12-25", "Second Half")

	def test_changes_to_leave_keep_the_rest(self):
		self.say("leave casual 5 jan family function")
		self.say("make it sick")
		self.say("6 jan half day")
		self.say("change reason to fever")
		self.say("yes")
		self.leave.assert_called_once_with("Sick Leave", "2027-01-06", "2027-01-06", "fever", True)

	def test_changes_to_cash(self):
		self.say("cash 250 food snacks")
		self.say("300")
		self.say("travel")
		self.say("remarks: cab")
		self.say("yes")
		self.cash.assert_called_once_with(300.0, "Travel", "2026-12-24", "cab")

	def test_dates_and_half_in_one_answer(self):
		self.say("wfh")
		self.assertIn("First Half", self.say("today first half"))

	def test_unclear_change_says_so(self):
		self.say("wfh tomorrow")
		self.assertIn("did not understand", self.say("blah"))
		self.say("yes")
		self.wfh.assert_called_once()

	def test_threads_and_dms_are_separate(self):
		self.say("wfh tomorrow")
		thread = Conversation(self.conversation.user, thread="T1")
		self.addCleanup(frappe.cache.delete_value, thread.key)
		self.assertIn("You can type", thread.handle("yes", is_answer=True))
		self.wfh.assert_not_called()

	def test_asking_for_the_reason_says_it_will_be_posted(self):
		self.assertIn("posted in the channel", self.say("leave sick tomorrow"))

	def test_yes_in_a_channel_does_not_confirm(self):
		self.say("wfh tomorrow")
		self.say("@BWH Bot yes", is_answer=False)
		self.wfh.assert_not_called()

	def test_second_yes_does_not_save_again(self):
		self.say("wfh tomorrow second half")
		self.say("yes")
		self.assertIn("You can type", self.say("yes"))
		self.wfh.assert_called_once_with("2026-12-25", "2026-12-25", "Second Half")

	def test_simultaneous_yes_saves_once(self):
		self.say("wfh tomorrow")
		command = WFHCommand(frappe.cache.get_value(self.conversation.key)["values"])
		self.conversation.save(command)
		self.conversation.save(command)
		self.wfh.assert_called_once()

	def test_reply_to_the_help_is_answered(self):
		thread = Conversation(self.conversation.user, thread="T1")
		self.addCleanup(frappe.cache.delete_value, thread.key)
		self.assertNotIn("did not understand", thread.handle("@BWH Bot", is_answer=False))
		self.assertTrue(thread.pending())  # so an untagged reply in the thread is not ignored
		self.assertIn("did not understand", thread.handle("hello there", is_answer=True))
		self.assertIn("Work from home?", thread.handle("wfh tomorrow", is_answer=True))

		thread.handle("@BWH Bot", is_answer=False)
		self.assertIn("Cancelled", thread.handle("cancel", is_answer=True))
		self.assertFalse(thread.pending())

	def test_date_without_a_command(self):
		self.assertIn("Past dates are not allowed", self.say("yesterday"))
		self.assertIn("leave or work from home?", self.say("tomorrow first half"))
		summary = self.say("wfh")
		self.assertIn("Fri, 25 Dec 2026", summary)
		self.assertIn("First Half", summary)

	def test_date_with_the_command_wins(self):
		self.say("cancel")
		self.say("tomorrow")
		reply = self.say("leave casual 5 jan trip")
		self.assertIn("Tue, 5 Jan 2027", reply)
		self.assertIn("</strong> trip</li>", reply)

	def test_cancel(self):
		self.say("cash 250 food")
		self.assertIn("Cancelled", self.say("no"))
		self.say("yes")
		self.cash.assert_not_called()

	def test_new_command_replaces_the_old_one(self):
		self.say("wfh tomorrow")
		self.say("cash 250 food snacks 20 dec")
		self.say("yes")
		self.wfh.assert_not_called()
		self.cash.assert_called_once_with(250.0, "Food", "2026-12-20", "snacks")

	def test_wfh_half_day_asks_which_half(self):
		self.assertIn("Which half", self.say("wfh tomorrow half day"))
		self.say("second")
		self.say("yes")
		self.wfh.assert_called_once_with("2026-12-25", "2026-12-25", "Second Half")

	def test_anything_else_gets_help(self):
		self.assertIn(LeaveCommand.example, self.say("hello"))

	def test_typed_text_is_escaped(self):
		self.assertNotIn("<img", self.say("cash 250 food <img src=x>"))

	def test_no_permission_stops_at_the_start(self):
		with self.set_user("Guest"):
			self.assertRaises(frappe.PermissionError, self.say, "cash 250 food")


class TestReplies(ConversationTestCase):
	def test_errors_are_sent_to_the_person(self):
		with (
			patch("bwh_bot.chat.conversation.notify_user") as notify,
			patch("bwh_bot.chat.conversation.frappe.db.rollback"),
			patch.object(Conversation, "handle", side_effect=frappe.ValidationError("<b>No balance</b>")),
		):
			reply_to("yes", None, True)
		self.assertIn("No balance", notify.call_args.args[1])
		self.assertIn("Nothing was saved", notify.call_args.args[1])

	def enqueued(self, edited_from=None, tag=False, dm=0, is_thread=0, **values):
		"""Returns the job's arguments, or None if the message is ignored."""
		bot_user = frappe.db.get_value("Raven Bot", "BWH Bot", "raven_user")
		channel = frappe._dict(is_direct_message=dm, is_thread=is_thread, dm_user_1="ada", dm_user_2=bot_user)
		defaults = {"message_type": "Text", "content": "wfh", "channel_id": "C", "owner": frappe.session.user}
		doc = frappe._dict(
			defaults | values,
			name="M1",
			mentions=[frappe._dict(user=bot_user)] if tag else [],
			get_doc_before_save=lambda: frappe._dict(content=edited_from) if edited_from else None,
		)
		with (
			patch("bwh_bot.chat.conversation.frappe.get_cached_doc", return_value=channel),
			patch("bwh_bot.chat.conversation.frappe.enqueue") as enqueue,
		):
			if edited_from:
				on_raven_message_update(doc, "on_update")
			else:
				on_raven_message(doc, "after_insert")
		return enqueue.call_args and enqueue.call_args.kwargs

	def test_only_messages_to_the_bot_are_handled(self):
		self.assertIsNone(self.enqueued(dm=1)["thread"])
		self.assertIsNone(self.enqueued())
		self.assertIsNone(self.enqueued(dm=1, is_bot_message=1))
		self.assertIsNone(self.enqueued(dm=1, message_type="Image"))

	def test_tag_starts_a_thread(self):
		job = self.enqueued(tag=True)
		self.assertEqual((job["thread"], job["is_answer"]), ("M1", False))

	def test_only_the_person_asked_can_answer_in_a_thread(self):
		waiting = Conversation(frappe.session.user, thread="C")
		self.addCleanup(frappe.cache.delete_value, waiting.key)
		self.assertIsNone(self.enqueued(is_thread=1, content="yes"))

		frappe.cache.set_value(waiting.key, {"command": "wfh", "values": {}}, expires_in_sec=60)
		job = self.enqueued(is_thread=1, content="yes")
		self.assertEqual((job["thread"], job["is_answer"]), ("C", True))
		self.assertIsNone(self.enqueued(is_thread=1, content="yes", owner="someone-else"))

	def test_command_in_own_thread_needs_no_tag(self):
		real_get_value = frappe.db.get_value

		def get_value(doctype, *args, **kwargs):
			if doctype == "Raven Message":
				return frappe.session.user
			return real_get_value(doctype, *args, **kwargs)

		with (
			patch("bwh_bot.chat.conversation.frappe.db.get_value", side_effect=get_value),
			patch("bwh_bot.chat.conversation.frappe.db.exists", return_value="MENTION-1"),
		):
			self.assertEqual(self.enqueued(is_thread=1)["thread"], "C")
			self.assertIsNone(self.enqueued(is_thread=1, content="thanks"))
			self.assertIsNone(self.enqueued(is_thread=1, owner="someone-else"))

	def test_edit_into_a_command_starts_it(self):
		for where in ({"tag": True}, {"dm": 1}):
			self.assertFalse(self.enqueued(edited_from="@BWH Bot", **where)["is_answer"])

	def test_other_edits_are_ignored(self):
		self.assertIsNone(self.enqueued(edited_from="no", dm=1, content="yes"))
		self.assertIsNone(self.enqueued(edited_from="wfh", tag=True))
		self.assertIsNone(self.enqueued(edited_from="x", tag=True, owner="someone-else"))
