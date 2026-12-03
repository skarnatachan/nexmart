from datetime import timedelta
from account.models import User
from orders.models import Order
from django.utils import timezone
from orders.models import RefundRequest, TrackingData


# NOTE: every customer-facing tool takes the authenticated `user` (injected
# server-side by the dispatcher, never chosen by the model) and scopes its
# queries to that user. Orders are looked up by the customer-visible
# `order_number`, not the internal primary key.

def _order_not_found(order_number):
    # Same message whether the order is missing or belongs to someone else,
    # so the tool can't be used to probe which order numbers exist.
    return {"error": f"Order {order_number} was not found on your account"}


def get_order_details(order_number):
    print("Run tool : get_order_details")
    print("============================")
    try:
        order = Order.objects.get(order_number=order_number)
    except Order.DoesNotExist:
        return _order_not_found(order_number)
    else:
        items = [
            {
                "product_name": item.product_name,
                "price": str(item.price),
                "size": item.size,
                "color": item.color,
                "amount": str(item.sub_total()),
            }
            for item in order.items.all()
        ]
        return {
            "order_number": order.order_number,
            "items": items,
            "status": order.status,
            "carrier": order.carrier,
            "tracking_number": order.tracking_number,
            "delivery_address": order.address,
            "ordered_on": order.order_date.strftime("%Y-%m-%d %H:%M:%S"),
            "days_since_order": (timezone.now() - order.order_date).days,
        }

def get_refund_history(user_id):
    print("Run tool : get_refund_history")
    print("============================")
    user = User.objects.get(pk=user_id)
    refunds = RefundRequest.objects.filter(user=user).select_related("order", "order_item").order_by("-refund_date")
    refund_history = []
    for refund in refunds:
        refund_history.append({
            "order_number": refund.order.order_number,
            "product": refund.order_item.product_name,
            "reason": refund.reason,
            "status": refund.status,
            "requested_on": refund.refund_date.strftime("%Y-%m-%d %H:%M:%S"),
        })
    return {
        "total_refund_requests": len(refund_history),
        "history": refund_history,
    }

def check_delivery_status(order_number, tracking_number):
    print("Run tool : check_delivery_status")
    print("============================")
    default_response = {
        "status": "Unknown",
        "last_location": "Tracking info unavailable",
        "last_updated": "N/A",
        "estimated_delivery": "Contact carrier directly",
        "delay_reason": "No updates from carrier",
    }
    try:
        order = Order.objects.get(order_number=order_number)
    except Order.DoesNotExist:
        return _order_not_found(order_number)
    tracking_status = TrackingData.objects.filter(tracking_number=tracking_number, order=order).order_by("-last_update").first()
    if tracking_status:
        default_response = {
            "status": tracking_status.status,
            "last_location": tracking_status.last_location,
            "last_updated": tracking_status.last_update,
            "estimated_delivery": tracking_status.estimated_delivery,
            "delay_reason": tracking_status.delay_reason,
        }
    return default_response

def get_customer_risk_profile(user_id):
    print("Run tool : get_customer_risk_profile")
    print("============================")
    # Internal/staff-side tool: user_id must come from the server (the
    # conversation's user), never from model-supplied tool input.
    refunds = RefundRequest.objects.filter(user_id=user_id)
    orders = Order.objects.filter(user_id=user_id)
    # recent 90 days refund requests
    recent_refunds = refunds.filter(refund_date__gte=timezone.now() - timedelta(days=90)).count()
    denied = refunds.filter(status="reject").count()
    approved = refunds.filter(status="approved").count()
    pending = refunds.filter(status="pending").count()
    total_orders = orders.count()
    total_refunds = refunds.count()
    if total_orders > 0:
        refund_to_order_ratio = round(total_refunds / total_orders, 2) # order = 8, refund = 12
    else:
        refund_to_order_ratio = 0
    return {
        "user_id": user_id,
        "total_orders": total_orders,
        "total_refund_requests": total_refunds,
        "refunds_last_90_days": recent_refunds,
        "denied_refunds": denied,
        "approved_refunds": approved,
        "pending_refunds": pending,
        "refund_to_order_ratio": refund_to_order_ratio
    }


# wrapper function
# def search_knowledge_base(query):
#     result = rag_search(query)
#     return {"result": result}

