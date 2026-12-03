import json
import queue
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.db.models import Exists, OuterRef, Prefetch
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET, require_http_methods
from .agents import run_support_agent
from .models import AgentLog, Conversation, Message
from orders.models import Order
from .event_queue import subscribe, unsubscribe


@login_required
@require_http_methods(["GET", "POST"])
def chat(request, order_number):
    print("chat function called")
    print("====================")
    print("order_number : ", order_number)
    if request.method == 'GET':
        print("request.method : ", request.method)
        # Previous messages for this user + order, oldest first. Scoped to request.user,
        # so another customer's order number is a 404, never their history.
        order = get_object_or_404(Order, order_number=order_number, user=request.user)
        conversation = Conversation.objects.filter(user=request.user, order=order).first()
        history = []
        if conversation:
            history = [
                {"role": m.role, "content": m.content}
                for m in conversation.messages.order_by("created_at", "id")
            ]
        return JsonResponse({"messages": history})
    if request.method == 'POST':
        print("request.method : ", request.method)
        data = json.loads(request.body)
        print("request.body : ", request.body)
        print("type(request.body) : ", type(request.body))
        user_message = data.get("messages")
        print("data : ", data)
        print("type(data) : ", type(data))
        print("user_message : ", user_message)
        print("type(user_message) : ", type(user_message))
        if not user_message:
            return JsonResponse({"error": "Empty message"}, status=400)
        order = get_object_or_404(Order, order_number=order_number, user=request.user)
        conversation, created = Conversation.objects.get_or_create(user=request.user, order=order)
        Message.objects.create(conversation=conversation, role="user", content=user_message)
        # send user message and conversation to LLM
        reply = run_support_agent(user_message, conversation.id, order_number, request.user.id)
        print("order_number : ", order_number)
        print("request.user.id : ", request.user.id)
        print("reply : ", reply)
        print("type(reply) : ", type(reply))
        # store the LLM reply
        Message.objects.create(conversation=conversation, role="assistant", content=reply)
        return JsonResponse({"reply": reply})


@staff_member_required
def dashboard(request):
    context = {'conversations': Conversation.objects.select_related('user', 'order').annotate(
        manager_involved=Exists(AgentLog.objects.filter(conversation=OuterRef('pk'), event_type='manager')),
        risk_assessed=Exists(AgentLog.objects.filter(conversation=OuterRef('pk'), event_type='risk')),
    ).prefetch_related(Prefetch(
        'agent_logs',
        queryset=AgentLog.objects.filter(event_type='risk', message__startswith='Verdict:').order_by('-created_at'),
        to_attr='risk_verdict_logs',
    )).order_by("-created_at")}
    return render(request, "support/dashboard.html", context)


@staff_member_required
def conversation_detail(request, conversation_id):
    conversation = get_object_or_404(Conversation, id=conversation_id)
    context = {
        "conversation": conversation,
        "messages": conversation.messages.order_by("created_at"),
        "agent_logs": conversation.agent_logs.order_by("created_at"),
    }
    return render(request, "support/conversation_detail.html", context)

@staff_member_required
@require_GET
def conversation_stream(request, conversation_id):
    get_object_or_404(Conversation, id=conversation_id)

    def event_stream():
        q = subscribe(conversation_id)
        try:
            while True:
                try:
                    event = q.get(timeout=15)  # wait for the next event
                except queue.Empty:
                    # heartbeat: keeps proxies from closing the stream, and makes a
                    # disconnected client raise on write so we unsubscribe
                    yield ": keepalive\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            unsubscribe(conversation_id, q)

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response
