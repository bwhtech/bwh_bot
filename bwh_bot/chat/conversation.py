"""Lets people use BWH Bot by typing: tag it in a channel, or message it directly.

The bot answers a tag in a thread under the message, and a direct message in place. Nothing
is saved until the person replies "yes" there.
"""

import frappe
from frappe.utils import escape_html, strip_html
from raven.api.threads import make_thread

from bwh_bot.chat.commands import COMMANDS, WFHCommand, find_command
from bwh_bot.raven_bot import BOT_NAME, notify_user, post_to_channel

EXPIRES_IN_SECONDS = 24 * 60 * 60
YES = {"yes", "y", "ok", "confirm"}
NO = {"no", "n", "cancel", "stop"}


def on_raven_message(doc, method):
	"""Runs for every message sent in Raven, so the work is left to a background job."""
	conversation = _find_conversation(doc)
	if conversation:
		# A message that starts a thread cannot answer anything yet.
		_enqueue_reply(doc, conversation, is_answer=conversation.thread != doc.name)


def on_raven_message_update(doc, method):
	"""Treat a message that was edited into a command as a new one.

	Other edits are ignored. An edited "yes" or answer belongs to an earlier question.
	"""
	before = doc.get_doc_before_save()
	if not before or before.content == doc.content or doc.owner != frappe.session.user:
		return
	conversation = _find_conversation(doc)
	if conversation and find_command(_without_tag(doc.content or ""))[0]:
		_enqueue_reply(doc, conversation, is_answer=False)


def _find_conversation(doc):
	"""Returns the conversation this message belongs to, or None if it is not for the bot."""
	if doc.is_bot_message or doc.message_type != "Text":
		return None
	bot_user = frappe.get_cached_value("Raven Bot", BOT_NAME, "raven_user")
	if not bot_user:
		return None

	channel = frappe.get_cached_doc("Raven Channel", doc.channel_id)
	if channel.is_direct_message and bot_user in (channel.dm_user_1, channel.dm_user_2):
		return Conversation(doc.owner)

	conversation = Conversation(doc.owner, thread=doc.channel_id if channel.is_thread else doc.name)
	if any(mention.user == bot_user for mention in doc.mentions):
		return conversation
	# In a thread, answers and further commands work without a tag.
	if channel.is_thread and (conversation.pending() or _is_command_in_own_thread(doc, bot_user)):
		return conversation
	return None


def _is_command_in_own_thread(doc, bot_user):
	"""Whether this is a command in a thread that the sender started by tagging the bot."""
	return bool(
		find_command(doc.content or "")[0]
		and frappe.db.get_value("Raven Message", doc.channel_id, "owner") == doc.owner
		and frappe.db.exists("Raven Mention", {"parent": doc.channel_id, "user": bot_user})
	)


def _enqueue_reply(doc, conversation, is_answer):
	# The job runs as the sender, so their permissions apply.
	frappe.enqueue(
		"bwh_bot.chat.conversation.reply_to",
		enqueue_after_commit=True,
		text=doc.content or "",
		thread=conversation.thread,
		is_answer=is_answer,
	)


def reply_to(text, thread, is_answer):
	conversation = Conversation(frappe.session.user, thread)
	try:
		reply = conversation.handle(text, is_answer)
	except (frappe.ValidationError, frappe.PermissionError) as error:
		frappe.db.rollback()
		frappe.clear_messages()
		reply = f"<p>⚠️ {escape_html(_error_text(error))}</p><p>Nothing was saved.</p>"
	except Exception:
		frappe.db.rollback()
		frappe.log_error("BWH Bot: could not handle a message")
		reply = "<p>⚠️ Something went wrong. Nothing was saved.</p>"

	if reply:
		conversation.send(reply)


class Conversation:
	"""One person's unfinished command, in one thread or in their direct messages.

	It is kept in the cache and forgotten after a day.
	"""

	def __init__(self, user, thread=None):
		self.user = user
		self.thread = thread  # named after the message it is under
		self.key = f"bwh_bot_conversation:{user}:{thread or 'dm'}"

	def pending(self):
		return frappe.cache.get_value(self.key, expires=True)

	def send(self, reply):
		if not self.thread:
			notify_user(self.user, reply)
			return
		if not frappe.db.exists("Raven Channel", self.thread):
			make_thread(frappe.get_doc("Raven Message", self.thread), creator=self.user)
		post_to_channel(reply, self.thread)

	def handle(self, text, is_answer):
		"""Returns the reply as HTML, or None if there is nothing to add."""
		text = _without_tag(text)
		pending = self.pending() if is_answer else None
		if pending and pending["command"]:
			return self.resume(pending, text)

		name, rest = find_command(text)
		if name:
			held = pending and pending["values"].get("text")
			if held and name in ("leave", "wfh") and not _read_dates(rest).values.from_date:
				rest = f"{rest} {held}"
			return self.start(name, rest)
		if pending and text.lower().strip(" .!") in NO:
			return self.cancel()

		found = _read_dates(text)
		if found.warning:
			self.remember(None, {})
			return f"<p>⚠️ {found.warning}</p><p>For an upcoming date, type for example <code>wfh tomorrow</code>.</p>"
		if found.values.from_date:
			self.remember(None, {"text": text})
			return (
				f"<p><strong>{found.dates()}</strong>: is this for leave or work from home?</p>"
				"<p>Reply <code>leave</code> or <code>wfh</code>.</p>"
			)

		# Wait for a command, so that the next message in a thread is not ignored.
		self.remember(None, {})
		return f"<p>I did not understand that.</p>{_help()}" if pending else _help()

	def start(self, name, text):
		command = COMMANDS[name]()
		command.check_permission()
		command.read(text)
		return self.ask_next(name, command)

	def resume(self, pending, text):
		word = text.lower().strip(" .!")
		if word in NO:
			return self.cancel()

		command = COMMANDS[pending["command"]](pending["values"])
		field = command.missing()
		if not field and word in YES:
			return self.save(command)

		if field:
			command.answer(field, text)
			if command.missing() != field:
				return self.ask_next(pending["command"], command)

		name, rest = find_command(text)
		if name:
			return self.start(name, rest)

		understood = bool(field) or command.correct(text)
		reply = self.ask_next(pending["command"], command)
		return reply if understood else f"<p>I did not understand that. Nothing is saved yet.</p>{reply}"

	def ask_next(self, name, command):
		"""Ask for the next missing value, or for confirmation."""
		field = command.missing()
		if field:
			reply = f"<p>{command.question(field)}</p><p>Reply <code>cancel</code> to stop.</p>"
			if field == "reason":
				reply += "<p>Approved leave is posted in the channel with its type and reason.</p>"
		else:
			reply = (
				f"{command.summary()}<p>Reply <code>yes</code> to save or <code>no</code> to cancel. "
				f"To change something, type it, such as <code>{command.change_example}</code>.</p>"
			)
		if command.warning:
			reply = f"<p>⚠️ {command.warning}</p>{reply}"
		self.remember(name, command.values)
		return reply

	def remember(self, name, values):
		pending = {"command": name, "values": dict(values)}
		frappe.cache.set_value(self.key, pending, expires_in_sec=EXPIRES_IN_SECONDS)

	def cancel(self):
		frappe.cache.delete_value(self.key)
		return "<p>Cancelled. Nothing was saved.</p>"

	def save(self, command):
		# Redis deletes the key for one caller only, so a repeated "yes" cannot save twice.
		claimed = frappe.cache.delete(frappe.cache.make_key(self.key))
		frappe.cache.delete_value(self.key)  # also clears this process's own copy
		if not claimed:
			return None
		result = command.save()
		return None if command.sends_result_by_dm and not self.thread else result


def _error_text(error):
	reason = error.args[0] if error.args else ""
	if isinstance(reason, list):
		# Attendance Request gives a table of date, reason and action, with a header row.
		reason = ", ".join(f"{date}: {why}" for date, why, *_action in reason[1:])
	return strip_html(str(reason))


def _without_tag(text):
	"""Keep what follows the tag, or what is before it if the tag comes last."""
	before, _tag, after = text.partition(f"@{BOT_NAME}")
	return " ".join((after if after.strip() else before).split())


def _read_dates(text):
	"""Read dates typed without a command. Leave and work from home read them the same way."""
	command = WFHCommand()
	command.read_upcoming_dates(text)
	return command


def _help():
	examples = "".join(f"<li><code>{command.example}</code></li>" for command in COMMANDS.values())
	return (
		f"<p>You can type:</p><ul>{examples}</ul>"
		"<p>I ask for anything missing, and save only after you reply <code>yes</code>.</p>"
		"<p>The forms are under <strong>Actions</strong> in the menu of any message.</p>"
	)
