from django.conf import settings
from langchain.tools import tool
from langchain_anthropic import ChatAnthropic
from langchain.agents import create_agent
from .langchain_tools import make_support_tools, make_risk_tool
from .agents import SUPPORT_SYSTEM_PROMPT, MANAGER_SYSTEM_PROMPT, RISK_SYSTEM_PROMPT
from langgraph.checkpoint.memory import InMemorySaver
from .models import Conversation, AgentLog
from langchain.agents.middleware import wrap_tool_call

# Initialize Anthropic client
llm = ChatAnthropic(model=settings.CLAUDE_MODEL, api_key=settings.CLAUDE_API_KEY)

# SUPPORT_TOOLS = [get_order_details, get_refund_history, check_delivery_status, search_knowledge_base]

checkpointer = InMemorySaver()



def run_support_agent_langchain(user_message, conversation_id):
    conv = Conversation.objects.get(id=conversation_id)

    @tool
    def escalate_to_manager(case_summary: str) -> dict:
        """Escalate the case to manager for refund decision. Always include customer's user_id in the case summary so manager can assess fraud risk accurately."""
        return run_manager_agent_langchain(case_summary, conversation_id)


    config = {"configurable": {"thread_id": str(conversation_id)}}

    contextual_message = f"[Context: This conversation is about order {conv.order.order_number}] {user_message}"

    @wrap_tool_call
    def log_tool_calls_middleware(request, handler):
        # Before tool execution
        print("About to call a tool")
        tool_name = request.tool_call["name"]
        tool_args = request.tool_call["args"]

        # log tool call
        AgentLog.objects.create(conversation=conv, event_type="tool_call", message=f"Calling tool {tool_name} with {tool_args}")

        result = handler(request) # this is where the tools are being executed

        # After tool execution
        print("Tool call finished")

        # log tool result
        AgentLog.objects.create(conversation=conv, event_type="tool_result", message=f"{tool_name} returned: {str(result.content)[:200]}")
        return result

    support_agent = create_agent(
        model=llm,
        # tools=make_support_tools(conv.user) + [escalate_to_manager],
        system_prompt=SUPPORT_SYSTEM_PROMPT,
        checkpointer=checkpointer,
        middleware=[log_tool_calls_middleware]
    )

    result = support_agent.invoke(
        {"messages": [{"role": "user", "content": contextual_message}]},
        config=config,
    )
    final_reply = result["messages"][-1].content

    # Save final reply to AgentLog
    AgentLog.objects.create(conversation=conv, event_type="final", message=final_reply)

    print("Running LangChain implementation")
    return final_reply


def run_manager_agent_langchain(case_summary, conversation_id):
    conv = Conversation.objects.get(id=conversation_id)

    @tool
    def assess_fraud_risk() -> dict:
        """Consult the risk agent to assess fraud risk for the customer in this case. Use this when refund request looks suspicious or customer has multiple refund requests."""
        # user comes from the conversation, never from model-supplied input
        return run_risk_agent_langchain(conv.user_id, conversation_id)

    AgentLog.objects.create(conversation=conv, event_type="manager", message=f"Case received for review: {case_summary[:200]}")

    # middleware
    @wrap_tool_call
    def log_manager_tool_calls_middleware(request, handler):
        # before executing the tool
        # log consulting risk agent
        AgentLog.objects.create(conversation=conv, event_type="manager", message="Consulting risk agent for fraud assessment...")

        result = handler(request) # tool will be executed here
        # after executing the tool
        return result

    manager_agent = create_agent(
        model=llm,
        system_prompt=MANAGER_SYSTEM_PROMPT,
        tools=[assess_fraud_risk],
        middleware=[log_manager_tool_calls_middleware]
    )

    result = manager_agent.invoke({
        "messages": [{"role": "user", "content": case_summary}]
    })

    decision = result["messages"][-1].content
    AgentLog.objects.create(conversation=conv, event_type="manager", message=f"Decision: {decision[:200]}")
    return decision


def run_risk_agent_langchain(user_id, conversation_id):
    conv = Conversation.objects.get(id=conversation_id)

    # log assessment started
    AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Starting fraud assessment for user {user_id}")

    @wrap_tool_call
    def log_risk_tool_calls_middleware(request, handler):
        tool_name = request.tool_call["name"]
        AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Calling {tool_name} to get customer risk profile...")
        result = handler(request)
        return result

    risk_agent = create_agent(
        model=llm,
        system_prompt=RISK_SYSTEM_PROMPT,
        tools=[make_risk_tool(user_id)],
        middleware=[log_risk_tool_calls_middleware]
    )
    result = risk_agent.invoke({
        "messages": [{"role": "user", "content": f"Please assess the fraud risk for user ID {user_id}. User your tool to get their profile and return a verdict."}]
    })
    verdict = result["messages"][-1].content

    AgentLog.objects.create(conversation=conv, event_type="risk", message=f"Verdict: {verdict[:200]}")
    print("Verdict==>: ", verdict)
    return verdict