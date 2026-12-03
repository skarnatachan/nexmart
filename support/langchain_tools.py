from langchain.tools import tool
from .tools import (
    get_order_details as _get_order_details,
    get_refund_history as _get_refund_history,
    check_delivery_status as _check_delivery_status,
    get_customer_risk_profile as _get_customer_risk_profile,
    # search_knowledge_base as _search_knowledge_base
)


# The acting user is bound server-side when the tools are built, so the model
# can never choose whose data to read. Build these per request/conversation.

def make_support_tools(user):
    @tool
    def get_order_details(order_number: str) -> dict:
        """Fetch complete order details including status, carrier, tracking number and days since order was placed. Use this when customer mentions their order or complains about delivery. order_number is the number shown to the customer on their order page."""
        return _get_order_details(user, order_number)

    @tool
    def get_refund_history() -> dict:
        """Get the current customer's complete refund history. Use this before making any refund related decisions."""
        return _get_refund_history(user)

    @tool
    def check_delivery_status(order_number: str, tracking_number: str) -> dict:
        """Check current delivery status using order number and tracking number. Use this when customer complains about delayed or missing delivery."""
        return _check_delivery_status(user, order_number, tracking_number)

    return [get_order_details, get_refund_history, check_delivery_status]


def make_risk_tool(user_id):
    @tool
    def get_customer_risk_profile() -> dict:
        """Get complete risk profile for the customer in this case including order history, refund patterns and ratio. Use this to assess fraud risk."""
        return _get_customer_risk_profile(user_id)

    return get_customer_risk_profile


# @tool
# def search_knowledge_base(query: str) -> dict:
#     """Search CoolBreeze AC company documents including refund policy, warranty policy, and product FAQs. Use this when customer asks about company policies, warranty coverage, warranty claims, refund eligibility, or any general product information that requires accurate company documentation."""
#     return _search_knowledge_base(query)
