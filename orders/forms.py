from django import forms

from account.forms import StyledFormMixin
from .models import Order, RefundRequest


class CheckoutForm(StyledFormMixin, forms.ModelForm):
    save_to_profile = forms.BooleanField(
        required=False, initial=True, label='Save this shipping address to my profile',
        widget=forms.CheckboxInput(attrs={'class': 'h-4 w-4 rounded border-default-medium text-brand focus:ring-brand'}),
    )

    class Meta:
        model = Order
        fields = [
            'first_name', 'last_name', 'email', 'phone_number',
            'address', 'city', 'country', 'zip_code',
            'payment_method', 'order_note',
        ]
        widgets = {
            'order_note': forms.Textarea(attrs={'rows': 3}),
            'payment_method': forms.RadioSelect,
        }
        labels = {'zip_code': 'ZIP / postal code', 'order_note': 'Order note (optional)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # StyledFormMixin gives every widget `.input`; a checkbox must not use it.
        self.fields['save_to_profile'].widget.attrs['class'] = (
            'h-4 w-4 rounded border-default-medium text-brand focus:ring-brand')


class RefundRequestForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = RefundRequest
        fields = ['quantity', 'reason']
        widgets = {
            'reason': forms.Textarea(attrs={'rows': 4, 'placeholder': 'Tell us why you want to refund this item...'}),
        }

    def __init__(self, *args, order_item=None, **kwargs):
        self.order_item = order_item
        super().__init__(*args, **kwargs)
        if order_item is not None:
            self.fields['quantity'].initial = order_item.refundable_quantity
            self.fields['quantity'].widget.attrs.update({'min': 1, 'max': order_item.refundable_quantity})

    def clean_quantity(self):
        quantity = self.cleaned_data['quantity']
        if quantity < 1:
            raise forms.ValidationError('Quantity must be at least 1.')
        if self.order_item is not None and quantity > self.order_item.refundable_quantity:
            raise forms.ValidationError(
                f'You can request a refund for at most {self.order_item.refundable_quantity} unit(s) of this item.')
        return quantity
