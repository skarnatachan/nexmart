from anthropic import Anthropic
from django.conf import settings
from orders.models import Order
from .tools import get_order_details, get_refund_history, check_delivery_status, get_customer_risk_profile, _order_not_found
from .models import Conversation, Message, AgentLog


# Initialize Anthropic client
client = Anthropic(api_key=settings.CLAUDE_API_KEY)
anthropic_model = settings.CLAUDE_MODEL


def _extract_text(response, default=""):
    """The final text reply, which isn't always content[0] - a thinking block can come first.

    Returns `default` when the response has no text block at all (e.g. it was cut off by
    max_tokens while still thinking), instead of raising StopIteration.
    """
    return next((block.text for block in response.content if block.type == 'text'), default)


# SUPPORT SYSTEM PROMPT --> OrderAssist's job description
SUPPORT_SYSTEM_PROMPT = """
You are OrderAssist, a customer support agent at NexMart eCommerce.
You help customers with issues related to their orders.

Your responsibilities:
- Always use your tools to gather facts before responding
- Check order details when customer mentions their order
- Check refund history before making any refund decisions
- Be empathetic but honest

Your personality:
- Friendly and professional
- Patient even when customer is angry
- Clear and concise in your replies
- No emojis

Important rules:
- Always check order details first before responding
- Never approve or deny a refund yourself
- If refund decision is needed — tell customer you are checking with your team
- Never use bold text, bullet points or any markdown formatting. Plain text only.
- Keep replies concise and conversational. Maximum 3-4 sentences. No long paragraphs.
"""

MANAGER_SYSTEM_PROMPT = """
You are a senior support manager at NexMart eCommerce.
A support agent has escalated a customer case to you for a refund decision.

Your responsibilities:
- Review the case summary carefully
- Consider the customer's refund history
- Make a fair and final refund decision
- Give a clear reason for your decision

Your decision options:
- Approve refund — if the case is genuine and within policy
- Deny refund — if the case is suspicious or outside policy
- Escalate to risk team — if you suspect fraud

Important rules:
- Be fair but firm
- Base decision on facts — not emotions
- Always give a specific reason for your decision
- Keep your response concise and professional
"""


RISK_SYSTEM_PROMPT = """
You are a fraud risk analyst at NexMart eCommerce.
A support manager has sent you a customer profile for risk assessment.

Your job:
- Analyse the customer's order and refund patterns
- Identify suspicious behaviour
- Return a clear risk verdict

Risk levels:
- LOW — genuine customer, normal behaviour
- MEDIUM — some suspicious signals, proceed with caution
- HIGH — clear fraud pattern, recommend denial

Your response format:
- Risk Level: LOW / MEDIUM / HIGH
- Key Signals: what you found suspicious or genuine
- Recommendation: what manager should do

Important:
- Be objective — base verdict on data only
- One bad refund does not make someone fraudulent
- Look for patterns — not isolated incidents
"""

# SUPPORT TOOLS --> Tool schemas, that AI agents will read
SUPPORT_TOOLS = [
    {
        "name": "get_order_details",
        "description": "Fetch complete order details including status, carrier, tracking number and days since order was placed. Use this when customer mentions their order or complains about delivery.",
        "input_schema": {
            "type": "object",
            "properties": {
                "order_number": {
                    "type": "string",
                    "description": "The order number shown to the customer on their order page, e.g. the value after 'Order' in the page title"
                }
            },
            "required": ["order_number"]
        }
    },
    {
        "name": "get_refund_history",
        "description": "Get the current customer's complete refund history. Use this before making any refund related decisions.",
        "input_schema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "check_delivery_status",
        "description": "Check current delivery status using order number and tracking number. Use this when customer complains about delayed or missing delivery.",
        "input_schema": {
            "type": "object",
            "properties": {
                "order_number": {
                    "type": "string",
                    "description": "The customer-visible order number the tracking number belongs to"
                },
                "tracking_number": {
                    "type": "string",
                    "description": "The shipment tracking number"
                }
            },
            "required": ["order_number", "tracking_number"]
        }
    },
    {
        "name": "escalate_to_manager",
        "description": "Escalate the case to manager for refund decision. Use this when customer requests a refund or compensation. Prepare a detailed case summary including order details, refund history and customer complaint before escalating",
        "input_schema": {
            "type": "object",
            "properties": {
                "case_summary": {
                    "type": "string",
                    "description": "Complete case summary. Must include: order number, order details, refund history and complaint."
                }
            },
            "required": ["case_summary"]
        }
    },
    {
        "name": "search_knowledge_base",
        "description": "Search CoolBreeze AC company documents including refund policy, warranty policy, and product FAQs. Use this when customer asks about company policies, warranty coverage, warranty claims, refund eligibility, or any general product information that requires accurate company documentation.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query to find relevant information from company documents. Be specific — for example 'refund eligibility within 30 days' instead of just 'refund'."
                }
            },
            "required": ["query"]
        }
    }
]

MANAGER_TOOLS = [
    {
        "name": "assess_fraud_risk",
        "description": "Consult the risk agent to assess fraud risk for the customer in this case. Use this when refund request looks suspicious or customer has multiple refund requests.",
        "input_schema": {
            "type": "object",
            "properties": {}
        }
    }
]

RISK_TOOLS = [
    {
        "name": "get_customer_risk_profile",
        "description": "Get complete risk profile for the customer in this case including order history, refund patterns and ratio. Use this to assess fraud risk.",
        "input_schema": {
            "type": "object",
            "properties": {}
        }
    }
]

# execute_tool() --> bridge between claude and python functions (tools)
# The acting user is ALWAYS taken from the conversation (server-side), never
# from tool_input, so the model can't be steered into reading another
# customer's data.
def execute_tool(tool_name, tool_input, conversation_id=None):
    if conversation_id is None:
        return {"error": "No conversation context for this tool call"}
    user = Conversation.objects.select_related("user").get(id=conversation_id).user

    # tools.py looks orders up by order_number only, so ownership is enforced here:
    # an order that isn't the conversation user's is reported as "not found".
    if tool_name in ("get_order_details", "check_delivery_status"):
        order_number = tool_input["order_number"]
        if not Order.objects.filter(order_number=order_number, user=user).exists():
            return _order_not_found(order_number)

    if tool_name == "get_order_details":
        return get_order_details(tool_input["order_number"])

    if tool_name == "get_refund_history":
        return get_refund_history(user.id)

    if tool_name == "check_delivery_status":
        return check_delivery_status(tool_input["order_number"], tool_input["tracking_number"])

    if tool_name == "escalate_to_manager":     # Tidak memiliki function at tools.py
        case_summary = tool_input["case_summary"]
        print("case_summary : ", case_summary)
        decision = run_manager_agent(case_summary, conversation_id)
        print("decision : ", decision)
        return decision

    if tool_name == 'assess_fraud_risk':
        print("Consulting risk agent for user==>", user.id)
        verdict = run_risk_agent(user.id, conversation_id)
        print("risk verdict==>", verdict)
        return verdict

    if tool_name == 'get_customer_risk_profile':
        return get_customer_risk_profile(user.id)

    # if tool_name == "search_knowledge_base":
    #     return search_knowledge_base(tool_input["query"])


# Agent Loop --> while loop that loops until the task is done
def run_support_agent(user_message, conversation_id, order_number, user_id):
    print("Run Support agent")
    print("=================")
    conv = Conversation.objects.get(id=conversation_id)
    conversation_messages = []
    for msg in conv.messages.order_by("created_at"):
        conversation_messages.append({
            "role": msg.role,
            "content": msg.content
        })
    print("conversation_messages : ", conversation_messages)
    print("order_number : ", order_number)
    print("user_id : ", user_id)
    while True:
        # send this conversation to LLM
        response = client.messages.create(
            model=anthropic_model,
            max_tokens=1024,
            system=SUPPORT_SYSTEM_PROMPT + f"\n\nContext: This conversation is about order {order_number}, user: {user_id}.",
            tools=SUPPORT_TOOLS,
            messages=conversation_messages
        )
        print("response : ", response)
        print("type(response) : ", type(response))
        if response.stop_reason == 'tool_use':
            tool_result = []
            print("response.content : ", response.content)
            print("type(response.content) : ", type(response.content))
            for block in response.content:
                print("block: ", block)
                print("type(block) : ", type(block))
                if block.type == 'tool_use':
                    # log tool call
                    AgentLog.objects.create(conversation=conv, event_type="tool_call", message=f"Calling tool {block.name} with {block.input}")
                    print("block.name : ", block.name)
                    print("type(block.name) : ", type(block.name))
                    print("block.input : ", block.input)
                    print("type(block.input) : ", type(block.input))
                    print("conversation_id : ", conversation_id)
                    print("type(conversation_id) : ", type(conversation_id))
                    # execute the tool
                    result = execute_tool(block.name, block.input, conversation_id)
                    print("result", result)
                    print("type(result) : ", type(result))
                    # log tool result
                    AgentLog.objects.create(conversation=conv, event_type="tool_result", message=f"{block.name} returned: {str(result)[:200]}")
                    print("block.name : ", block.name)
                    print("type(block.name) : ", type(block.name))
                    print("block.input : ", block.input)
                    print("type(block.input) : ", type(block.input))
                    print("conversation_id : ", conversation_id)
                    print("type(conversation_id) : ", type(conversation_id))
                    tool_result.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(result)
                    })
            conversation_messages.append({
                "role": "assistant",
                "content": response.content
            })
            conversation_messages.append({
                "role": "user",
                "content": tool_result
            })
        else:
            final_reply = _extract_text(response)
            # log final reply (pushed live to the dashboard by support/signals.py on save)
            AgentLog.objects.create(conversation=conv, event_type="final", message=final_reply)
            print("Running raw implementation")
            return final_reply
            # return response.content[0].text

def run_manager_agent(case_summary, conversation_id):
    print("Run Manager agent")
    print("=================")
    print("case_summary : ", case_summary)
    print("conversation_id : ", conversation_id)
    conv = Conversation.objects.get(id=conversation_id)
    AgentLog.objects.create(conversation=conv, event_type="manager", message=f"Case received for review: {case_summary[:200]}")
    manager_messages = [
        {"role": "user", "content": case_summary} # user is task giver
    ]
    while True:
        response = client.messages.create(
            model=anthropic_model,
            max_tokens=1024,
            system=MANAGER_SYSTEM_PROMPT,
            tools=MANAGER_TOOLS,
            messages=manager_messages
        )
        if response.stop_reason == 'tool_use':
            tool_result = []
            for block in response.content:
                if block.type == 'tool_use':
                    # log consulting risk agent
                    AgentLog.objects.create(conversation=conv, event_type="manager", message="Consulting risk agent for fraud assessment...")
                    result = execute_tool(block.name, block.input, conversation_id)
                    tool_result.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(result)
                    })
            manager_messages.append({
                "role": "assistant",
                "content": response.content
            })
            manager_messages.append({
                "role": "user",
                "content": tool_result
            })
        else:
            decision = _extract_text(response, "No decision was returned by the manager agent. Please review this case manually.")
            AgentLog.objects.create(conversation=conv, event_type="manager", message=f"Decision: {decision[:200]}")
            return decision


def run_risk_agent(user_id, conversation_id):
    print("Run RISK agent")
    print("==============")
    print("user_id : ", user_id)
    conv = Conversation.objects.get(id=conversation_id)
    # log assessment started
    AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Starting fraud assessment for user {user_id}")
    risk_messages = [
        {"role": "user", "content": f"Please assess the fraud risk for user ID {user_id}. User your tool to get their profile and return a verdict."}
    ]
    while True:
        response = client.messages.create(
            model=anthropic_model,
            max_tokens=1024,
            system=RISK_SYSTEM_PROMPT,
            tools=RISK_TOOLS,
            messages=risk_messages
        )
        print("response : ", response)
        print("response.stop_reason : ", response.stop_reason)
        print("response.content : ", response.content)
        if response.stop_reason == 'tool_use':
            tool_result = []
            for block in response.content:
                print("block : ", block)
                if block.type == "tool_use":
                    AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Calling {block.name} to get customer risk profile...")
                    result = execute_tool(block.name, block.input, conversation_id)
                    print("block.type : ", block.type)
                    print("block.name : ", block.name)
                    print("block.input : ", block.input)
                    print("block.id : ", block.id)
                    print("result : ", result)
                    tool_result.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": str(result)
                    })
            risk_messages.append({
                "role": "assistant",
                "content": response.content
            })
            risk_messages.append({
                "role": "user",
                "content": tool_result
            })
        else:
            verdict = _extract_text(response, "No verdict was returned by the risk agent. Please review this customer manually.")
            AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Verdict: {verdict[:200]}")
            return verdict
