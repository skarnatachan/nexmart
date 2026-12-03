import uuid

from django.conf import settings
from django.db import models, transaction
from django.db.models import F
from django.utils import timezone

from store.models import Product


def generate_order_number():
    return uuid.uuid4().hex[:10].upper()


class Order(models.Model):
    STATUS_CHOICES = (
        ('awaiting_payment', 'Awaiting payment'),
        ('new', 'New'),
        ('processing', 'Processing'),
        ('shipped', 'Shipped'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled'),
    )
    PAYMENT_CHOICES = (
        ('paypal', 'PayPal'),
        ('credit_card', 'Credit Card'),
        ('bank_transfer', 'Bank Transfer'),
    )

    PAYMENT_STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('paid', 'Paid'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='orders')
    order_number = models.CharField(max_length=20, unique=True, default=generate_order_number, editable=False)
    order_date = models.DateTimeField(auto_now_add=True, blank=True, null=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    email = models.EmailField()
    phone_number = models.CharField(max_length=20)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    country = models.CharField(max_length=100)
    zip_code = models.CharField(max_length=20)
    order_note = models.TextField(blank=True)
    carrier = models.CharField(max_length=100, blank=True)
    tracking_number = models.CharField(max_length=100, blank=True)
    paid = models.BooleanField(default=False)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_CHOICES, default='paypal')
    paypal_order_id = models.CharField(max_length=64, blank=True)
    transaction_id = models.CharField(max_length=64, blank=True)
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')
    subtotal = models.DecimalField(max_digits=12, decimal_places=2)
    tax_total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='awaiting_payment')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-order_date']

    def __str__(self):
        return self.order_number

    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def can_cancel(self):
        return self.status in ('awaiting_payment', 'new') and self.payment_status != 'paid'

    def cancel(self):
        """Cancel the order and put its items back in stock."""
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)
            if not order.can_cancel:
                return False
            if order.status == 'new':  # stock is only taken once the order is confirmed
                for item in order.items.select_related('product'):
                    if item.product_id:
                        Product.objects.filter(pk=item.product_id).update(stock=F('stock') + item.quantity)
            order.status = 'cancelled'
            order.save(update_fields=['status', 'updated_at'])
            self.status = order.status
            return True

    @property
    def has_tracking(self):
        return bool(self.carrier and self.tracking_number)

    @property
    def tracking_data(self):
        """Latest known shipment status for this order's tracking_number, if any has been recorded."""
        if not self.tracking_number:
            return None
        return TrackingData.objects.filter(tracking_number=self.tracking_number).order_by('-last_update').first()


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True)
    # Snapshot of the product at purchase time.
    product_name = models.CharField(max_length=200)
    size = models.CharField(max_length=50, blank=True)
    color = models.CharField(max_length=50, blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveIntegerField()

    def sub_total(self):
        return self.price * self.quantity

    def __str__(self):
        return f"{self.product_name} x {self.quantity}"

    @property
    def requested_refund_quantity(self):
        """Quantity of this item already covered by a pending or approved refund request."""
        total = self.refund_requests.filter(status__in=['pending', 'approved']).aggregate(
            total=models.Sum('quantity'))['total']
        return total or 0

    @property
    def refundable_quantity(self):
        return max(self.quantity - self.requested_refund_quantity, 0)

    @property
    def can_refund(self):
        return self.order.payment_status == 'paid' and self.refundable_quantity > 0

    @property
    def active_refund_request(self):
        """Most recent non-rejected refund request for this item, if any."""
        return self.refund_requests.exclude(status='reject').order_by('-refund_date').first()


class RefundRequest(models.Model):
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('reject', 'Reject'),
    )
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='refund_requests')
    order_item = models.ForeignKey(OrderItem, on_delete=models.CASCADE, related_name='refund_requests')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='refund_requests')
    refund_date = models.DateTimeField(auto_now_add=True, blank=True, null=True)
    quantity = models.PositiveIntegerField()
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-refund_date']

    def __str__(self):
        return f"Refund for Order# {self.order.order_number} - {self.status}"


class TrackingData(models.Model):
    STATUS_CHOICES = (
        ('in_transit', 'In transit'),
        ('delay', 'Delay'),
        ('delivered', 'Delivered'),
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    last_location = models.CharField(max_length=100, blank=True, null=True)
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='tracking_data', blank=True, null=True)
    tracking_number = models.CharField(max_length=100, blank=True)
    last_update = models.DateTimeField(default=timezone.now, blank=True, null=True)
    estimated_delivery = models.CharField(max_length=20, blank=True, null=True)
    delay_reason = models.CharField(max_length=100, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-last_update']

    def __str__(self):
        return f"{self.tracking_number} - {self.estimated_delivery}"
