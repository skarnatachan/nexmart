from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.template.defaultfilters import date as date_filter
from django.utils import timezone

from .event_queue import publish
from .models import AgentLog, Message


def _stamp(dt):
    return date_filter(timezone.localtime(dt), "M d, Y H:i")


@receiver(post_save, sender=AgentLog)
def publish_agent_log(sender, instance, created, **kwargs):
    """Push every new agent log row to live conversation_detail pages (SSE).
    Covers both support/agents.py and support/langchain_agents.py without touching their call sites."""
    if not created:
        return
    event = {
        "type": instance.event_type,
        "label": instance.get_event_type_display(),
        "message": instance.message,
        "created_at": _stamp(instance.created_at),
    }
    transaction.on_commit(lambda: publish(instance.conversation_id, event))


@receiver(post_save, sender=Message)
def publish_message(sender, instance, created, **kwargs):
    if not created:
        return
    event = {
        "type": "message",
        "role": instance.role,
        "content": instance.content,
        "created_at": _stamp(instance.created_at),
    }
    transaction.on_commit(lambda: publish(instance.conversation_id, event))
