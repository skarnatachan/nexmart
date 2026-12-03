from django.contrib import admin, messages
from django.utils import timezone

from .models import Order, OrderItem, RefundRequest, TrackingData


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ('product', 'product_name', 'size', 'color', 'price', 'quantity')
    can_delete = False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('order_number', 'tracking_number', 'user', 'full_name', 'total', 'payment_method', 'payment_status', 'status', 'order_date')
    list_filter = ('status', 'payment_status', 'payment_method', 'order_date')
    search_fields = ('order_number', 'email', 'first_name', 'last_name')
    list_editable = ('status', 'payment_status')
    readonly_fields = ('order_number', 'paypal_order_id', 'transaction_id', 'subtotal', 'tax_total', 'total', 'order_date', 'updated_at')
    inlines = [OrderItemInline]


@admin.register(TrackingData)
class TrackingDataAdmin(admin.ModelAdmin):
    # TrackingData has no FK to Order (it's keyed by tracking_number, matched against Order.tracking_number),
    # so it can't be an inline on OrderAdmin - manage it here instead.
    list_display = ('tracking_number', 'status', 'last_location', 'estimated_delivery', 'last_update')
    list_filter = ('status',)
    search_fields = ('tracking_number', 'last_location')
    list_editable = ('status',)


@admin.register(RefundRequest)
class RefundRequestAdmin(admin.ModelAdmin):
    list_display = ('order', 'order_item', 'user', 'quantity', 'status', 'refund_date')
    list_filter = ('status', 'refund_date')
    search_fields = ('order__order_number', 'user__email', 'order_item__product_name')
    list_editable = ('status',)
    readonly_fields = ('order', 'order_item', 'user', 'quantity', 'reason', 'refund_date', 'updated_at')
    actions = ['approve_refund_requests', 'reject_refund_requests']

    def _decide(self, request, queryset, status, verb):
        total = queryset.count()
        updated = queryset.filter(status='pending').update(status=status, updated_at=timezone.now())
        skipped = total - updated
        self.message_user(request, f'{updated} refund request(s) {verb}.')
        if skipped:
            self.message_user(
                request, f'{skipped} request(s) were skipped (already decided).', level=messages.WARNING)

    @admin.action(description='Approve selected refund requests')
    def approve_refund_requests(self, request, queryset):
        self._decide(request, queryset, 'approved', 'approved')

    @admin.action(description='Reject selected refund requests')
    def reject_refund_requests(self, request, queryset):
        self._decide(request, queryset, 'reject', 'rejected')
