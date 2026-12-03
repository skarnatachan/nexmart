import re
from django.db import models
from account.models import User
from orders.models import Order


class Conversation(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='conversations')
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='conversations')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def _risk_verdict_logs(self):
        # Uses the `risk_verdict_logs` prefetch (see support.views.dashboard) when present.
        logs = getattr(self, 'risk_verdict_logs', None)
        if logs is None:
            logs = self.agent_logs.filter(event_type='risk', message__startswith='Verdict:').order_by('-created_at')
        return logs

    @property
    def risk_level(self):
        """LOW/MEDIUM/HIGH parsed from the latest risk verdict that states one, or None."""
        for log in self._risk_verdict_logs():
            match = re.search(r'risk level\W*(low|medium|high)', log.message, re.IGNORECASE)
            if match:
                return match.group(1).upper()
        return None

    def __str__(self):
        return f"Conversation #{self.id} - {self.user.username} / Order #{self.order.id}"

class Message(models.Model):
    ROLE_CHOICES = [
        ("assistant", "Assistant"),
        ("user", "User"),
    ]
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="user")
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.role}: {self.content[:50]}"

class AgentLog(models.Model):
    EVENT_CHOICES = [
        ("support", "Support Agent"),
        ("tool_call", "Tool Call"),
        ("tool_result", "Tool Result"),
        ("manager", "Manager Agent"),
        ("risk", "Risk Agent"),
        ("final", "Final Reply"),
    ]
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='agent_logs')
    event_type = models.CharField(max_length=20, choices=EVENT_CHOICES, default="support")
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"[{self.event_type}] - {self.message[:50]}"