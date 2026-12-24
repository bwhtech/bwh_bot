"""Sends BWH Bot's messages to Raven."""

import frappe
from frappe.utils import escape_html, formatdate, now

BOT_NAME = "BWH Bot"


def post_to_channel(html, channel=None):
	"""Post to a channel, by default the one set in BWH Bot Settings."""
	channel = channel or frappe.db.get_single_value("BWH Bot Settings", "raven_channel")
	if not channel:
		frappe.log_error("BWH Bot: no Raven channel set", "Set Raven Channel in BWH Bot Settings.")
		return
	_bot().send_message(channel, html)


def add_bot_to_channel(channel):
	"""Without this, Raven warns people who tag the bot that it will not be notified."""
	bot = _bot()
	if not bot.is_member(channel):
		# The person saving the settings may not be an admin of the channel.
		frappe.get_doc(
			{"doctype": "Raven Channel Member", "channel_id": channel, "user_id": bot.raven_user}
		).insert(ignore_permissions=True)


def notify_user(user, html, doc=None):
	"""Send a direct message after commit, so that a Raven failure cannot undo the caller's work."""
	frappe.enqueue(
		"bwh_bot.raven_bot.send_direct_message",
		enqueue_after_commit=True,
		recipient=user,
		html=html,
		link_doctype=doc and doc.doctype,
		link_document=doc and doc.name,
	)


def send_direct_message(recipient, html, link_doctype=None, link_document=None):
	enabled = frappe.db.get_value("Raven User", {"user": recipient}, "enabled")
	if enabled is None:
		frappe.log_error("BWH Bot: recipient is not on Raven", f"{recipient} missed this message:\n{html}")
		return
	if not enabled:
		return

	# The user who triggered this (such as an approver) may not have access to Raven.
	frappe.set_user("Administrator")  # nosemgrep
	bot = _bot()
	sent_at = now()
	direct_message = frappe.get_doc(
		{
			"doctype": "Raven Message",
			"channel_id": bot.create_direct_message_channel(recipient),
			"message_type": "Text",
			"text": html,
			"link_doctype": link_doctype,
			"link_document": link_document,
			"is_bot_message": 1,
			"bot": bot.raven_user,
			"owner": bot.raven_user,
			"modified_by": bot.raven_user,
			"creation": sent_at,
			"modified": sent_at,
		}
	)
	# Raven sends the push to the member who does not own the message. Raven Bot.send_direct_message
	# makes the session user the owner, so Raven may pick the bot and the person gets no push.
	direct_message.flags.keep_user_and_timestamp = True
	direct_message.insert(ignore_permissions=True)


def message(title, rows):
	"""A bold title above a list of label and value rows. Values are escaped."""
	items = "".join(f"<li><strong>{label}:</strong> {escape_html(str(value))}</li>" for label, value in rows)
	return f"<p><strong>{title}</strong></p><ul>{items}</ul>"


def date_range(from_date, to_date):
	start = formatdate(from_date, "d MMM")
	if str(from_date) == str(to_date):
		return start
	return f"{start} → {formatdate(to_date, 'd MMM')}"


def _bot():
	return frappe.get_doc("Raven Bot", BOT_NAME)
