import json
from types import SimpleNamespace as NS
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings

from account.models import User
from orders.models import Order, OrderItem, RefundRequest
from .models import Conversation, Message
from .tools import check_delivery_status, get_customer_risk_profile, get_order_details, get_refund_history


def _make_user(n):
    return User.objects.create_user(
        username=f"user{n}", first_name="Test", last_name=f"User{n}",
        email=f"user{n}@example.com", password="pw12345!",
    )


def _make_order(user):
    return Order.objects.create(
        user=user, first_name="Test", last_name="User", email=user.email,
        phone_number="123", address="1 Main St", city="Jakarta",
        country="ID", zip_code="12345", subtotal=10, total=10,
        carrier="JNE", tracking_number="TRK123",
    )


class SupportToolTests(TestCase):
    """tools.py functions themselves. Cross-user protection lives in execute_tool
    (see ExecuteToolDispatchTests), so these only cover lookup behaviour."""

    def setUp(self):
        self.alice = _make_user(1)
        self.order = _make_order(self.alice)

    def test_lookup_by_order_number(self):
        result = get_order_details(self.order.order_number)
        self.assertEqual(result["order_number"], self.order.order_number)
        self.assertEqual(result["tracking_number"], "TRK123")

    def test_unknown_order_number_returns_error(self):
        self.assertIn("error", get_order_details("DOES-NOT-EXIST"))

    def test_primary_key_is_not_accepted_as_identifier(self):
        self.assertIn("error", get_order_details(str(self.order.pk)))

    def test_delivery_status_for_known_order(self):
        self.assertNotIn("error", check_delivery_status(self.order.order_number, "TRK123"))

    def test_refund_history_for_user_without_refunds(self):
        self.assertEqual(get_refund_history(self.alice.id)["total_refund_requests"], 0)


class ChatHistoryTests(TestCase):
    def setUp(self):
        self.alice = _make_user(1)
        self.bob = _make_user(2)
        self.order = _make_order(self.alice)
        self.other_order = _make_order(self.alice)
        self.url = f"/support/chat/{self.order.order_number}/"

    def _conversation(self, order, *texts):
        conv = Conversation.objects.create(user=self.alice, order=order)
        for i, text in enumerate(texts):
            Message.objects.create(conversation=conv, role="user" if i % 2 == 0 else "assistant", content=text)
        return conv

    def test_returns_history_oldest_first(self):
        self._conversation(self.order, "Where is it?", "It shipped yesterday.", "Thanks")
        self.client.force_login(self.alice)
        data = self.client.get(self.url).json()
        self.assertEqual(
            data["messages"],
            [
                {"role": "user", "content": "Where is it?"},
                {"role": "assistant", "content": "It shipped yesterday."},
                {"role": "user", "content": "Thanks"},
            ],
        )

    def test_only_this_orders_messages(self):
        self._conversation(self.order, "about order A")
        self._conversation(self.other_order, "about order B")
        self.client.force_login(self.alice)
        contents = [m["content"] for m in self.client.get(self.url).json()["messages"]]
        self.assertEqual(contents, ["about order A"])

    def test_no_conversation_yet_returns_empty_list(self):
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get(self.url).json(), {"messages": []})

    def test_other_users_order_is_404(self):
        self._conversation(self.order, "private")
        self.client.force_login(self.bob)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_anonymous_is_redirected_to_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)


class CustomerRiskProfileTests(TestCase):
    def setUp(self):
        self.alice = _make_user(1)
        self.bob = _make_user(2)

    def _refund(self, user, order, status):
        item = OrderItem.objects.create(order=order, product_name="Widget", price=10, quantity=1)
        return RefundRequest.objects.create(
            order=order, order_item=item, user=user, quantity=1, reason="test", status=status,
        )

    def test_counts_and_ratio_for_the_given_user(self):
        order_a, order_b = _make_order(self.alice), _make_order(self.alice)
        self._refund(self.alice, order_a, "approved")
        self._refund(self.alice, order_a, "reject")
        self._refund(self.alice, order_b, "pending")
        self._refund(self.alice, order_b, "pending")

        profile = get_customer_risk_profile(self.alice.id)

        self.assertEqual(profile["user_id"], self.alice.id)
        self.assertEqual(profile["total_orders"], 2)
        self.assertEqual(profile["total_refund_requests"], 4)
        self.assertEqual(profile["approved_refunds"], 1)
        self.assertEqual(profile["denied_refunds"], 1)
        self.assertEqual(profile["pending_refunds"], 2)
        self.assertEqual(profile["refunds_last_90_days"], 4)
        self.assertEqual(profile["refund_to_order_ratio"], 2.0)

    def test_other_users_data_is_not_counted(self):
        self._refund(self.bob, _make_order(self.bob), "approved")
        profile = get_customer_risk_profile(self.alice.id)
        self.assertEqual(profile["total_orders"], 0)
        self.assertEqual(profile["total_refund_requests"], 0)

    def test_user_with_no_orders_has_zero_ratio(self):
        self.assertEqual(get_customer_risk_profile(self.alice.id)["refund_to_order_ratio"], 0)


class ExecuteToolDispatchTests(TestCase):
    """execute_tool is the bridge between model tool calls and tools.py; every branch must work
    with ONLY the model-supplied inputs its schema declares, and act as the conversation's user."""

    def setUp(self):
        from .agents import execute_tool
        self.execute_tool = execute_tool
        self.alice = _make_user(1)
        self.bob = _make_user(2)
        self.order = _make_order(self.alice)
        self.conv = Conversation.objects.create(user=self.alice, order=self.order)

    def test_get_order_details(self):
        result = self.execute_tool("get_order_details", {"order_number": self.order.order_number}, self.conv.id)
        self.assertEqual(result["order_number"], self.order.order_number)

    def test_get_order_details_for_someone_elses_order_is_refused(self):
        bobs = _make_order(self.bob)
        result = self.execute_tool("get_order_details", {"order_number": bobs.order_number}, self.conv.id)
        self.assertIn("error", result)

    def test_get_refund_history_needs_no_input(self):
        result = self.execute_tool("get_refund_history", {}, self.conv.id)
        self.assertEqual(result["total_refund_requests"], 0)

    def test_get_refund_history_ignores_model_supplied_user_id(self):
        # a stray/hostile user_id in the tool input must not change whose data is read
        result = self.execute_tool("get_refund_history", {"user_id": self.bob.id}, self.conv.id)
        self.assertEqual(result["total_refund_requests"], 0)

    def test_check_delivery_status(self):
        result = self.execute_tool(
            "check_delivery_status",
            {"order_number": self.order.order_number, "tracking_number": "TRK123"},
            self.conv.id,
        )
        self.assertNotIn("error", result)

    def test_get_customer_risk_profile_uses_conversation_user(self):
        result = self.execute_tool("get_customer_risk_profile", {"user_id": self.bob.id}, self.conv.id)
        self.assertEqual(result["user_id"], self.alice.id)
        self.assertEqual(result["total_orders"], 1)

    @patch("support.agents.run_risk_agent", return_value="LOW")
    def test_assess_fraud_risk_uses_conversation_user(self, mock_risk):
        result = self.execute_tool("assess_fraud_risk", {"user_id": self.bob.id}, self.conv.id)
        self.assertEqual(result, "LOW")
        mock_risk.assert_called_once_with(self.alice.id, self.conv.id)

    @patch("support.agents.run_manager_agent", return_value="Approved")
    def test_escalate_to_manager(self, mock_manager):
        result = self.execute_tool("escalate_to_manager", {"case_summary": "refund please"}, self.conv.id)
        self.assertEqual(result, "Approved")
        mock_manager.assert_called_once_with("refund please", self.conv.id)

    def test_missing_conversation_context_returns_error(self):
        self.assertIn("error", self.execute_tool("get_refund_history", {}, None))


class ChatPostToolUseTests(TestCase):
    """Regression for the 500 KeyError: 'user_id' when Claude called get_refund_history from the chat box."""

    def test_chat_post_survives_tool_calls(self):
        from types import SimpleNamespace as NS
        alice = _make_user(1)
        order = _make_order(alice)
        tool_use = lambda name, inp, i: NS(type="tool_use", name=name, input=inp, id=i)
        replies = [
            NS(stop_reason="tool_use", content=[
                tool_use("get_refund_history", {}, "t1"),
                tool_use("get_order_details", {"order_number": order.order_number}, "t2"),
                tool_use("check_delivery_status", {"order_number": order.order_number, "tracking_number": "TRK123"}, "t3"),
            ]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="You have no refunds and your order is on its way.")]),
        ]
        self.client.force_login(alice)
        with patch("support.agents.client.messages.create", side_effect=replies):
            response = self.client.post(
                f"/support/chat/{order.order_number}/",
                data='{"messages": "Any refunds on my order?"}',
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("no refunds", response.json()["reply"])


class ConversationStreamTests(TestCase):
    def setUp(self):
        self.user = _make_user(90)
        self.order = _make_order(self.user)
        self.conv = Conversation.objects.create(user=self.user, order=self.order)
        self.staff = User.objects.create_user(
            username="staff90", first_name="S", last_name="T", email="staff90@example.com",
            password="pw12345!",
        )
        self.staff.is_staff = True
        self.staff.save()

    def test_stream_requires_staff(self):
        url = f"/support/dashboard/stream/{self.conv.id}/"
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_stream_headers_for_staff(self):
        self.client.force_login(self.staff)
        r = self.client.get(f"/support/dashboard/stream/{self.conv.id}/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "text/event-stream")

    def test_saving_logs_and_messages_publishes(self):
        from .event_queue import subscribe, unsubscribe
        from .models import AgentLog
        q = subscribe(self.conv.id)
        try:
            with self.captureOnCommitCallbacks(execute=True):
                AgentLog.objects.create(conversation=self.conv, event_type="tool_call", message="x")
                Message.objects.create(conversation=self.conv, role="user", content="hi")
            first, second = q.get_nowait(), q.get_nowait()
            self.assertEqual((first["type"], first["label"]), ("tool_call", "Tool Call"))
            self.assertEqual((second["type"], second["role"]), ("message", "user"))
        finally:
            unsubscribe(self.conv.id, q)


@override_settings(SUPPORT_CHAT_RATE_LIMITS=[(60, 2)], SUPPORT_CHAT_MAX_CHARS=50)
class ChatRateLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.alice = _make_user(1)
        self.order = _make_order(self.alice)
        self.url = f"/support/chat/{self.order.order_number}/"
        self.client.force_login(self.alice)

    def _post(self, text="hi", client=None):
        reply = NS(stop_reason="end_turn", content=[NS(type="text", text="ok")])
        with patch("support.agents.client.messages.create", return_value=reply) as create:
            response = (client or self.client).post(
                self.url, data=json.dumps({"messages": text}), content_type="application/json")
        return response, create

    def test_blocks_after_limit_without_calling_claude(self):
        for _ in range(2):
            self.assertEqual(self._post()[0].status_code, 200)
        response, create = self._post()
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response["Retry-After"]), 0)
        create.assert_not_called()
        self.assertEqual(Message.objects.filter(role="user").count(), 2)

    def test_limit_is_per_user(self):
        bob = _make_user(2)
        for _ in range(3):
            self._post()
        other = Client()
        other.force_login(bob)
        self.url = f"/support/chat/{_make_order(bob).order_number}/"
        self.assertEqual(self._post(client=other)[0].status_code, 200)

    def test_rejects_oversized_message_without_counting_it(self):
        response, create = self._post("x" * 51)
        self.assertEqual(response.status_code, 400)
        create.assert_not_called()
        for _ in range(2):
            self.assertEqual(self._post()[0].status_code, 200)

    def test_foreign_order_404_does_not_consume_quota(self):
        bob_order = _make_order(_make_user(2))
        self.url = f"/support/chat/{bob_order.order_number}/"
        for _ in range(3):
            self.assertEqual(self._post()[0].status_code, 404)
