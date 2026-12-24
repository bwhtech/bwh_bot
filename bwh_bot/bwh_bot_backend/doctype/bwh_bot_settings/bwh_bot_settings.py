import frappe
from frappe.model.document import Document

from bwh_bot.raven_bot import add_bot_to_channel


class BWHBotSettings(Document):
	def on_update(self):
		if self.raven_channel:
			add_bot_to_channel(self.raven_channel)
		frappe.enqueue("bwh_bot.hive_tasks.sync_form_options", enqueue_after_commit=True)
