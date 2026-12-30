from decimal import Decimal, InvalidOperation
from rest_framework.exceptions import ValidationError
METHODS = ('Cash', 'UPI', 'Card', 'Bank Transfer')

def validate_payments(rows, total):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 4:
        raise ValidationError('Choose two to four payment methods.')
    result = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get('method') not in METHODS:
            raise ValidationError('Unsupported split payment method.')
        method = row['method']
        if method in seen:
            raise ValidationError('Use each payment method only once.')
        seen.add(method)
        try:
            amount = Decimal(str(row.get('amount')))
            if not amount.is_finite() or amount <= 0 or amount > Decimal('9999999999999') or amount != amount.quantize(Decimal('.01')):
                raise ValueError()
        except (InvalidOperation, ValueError, TypeError):
            raise ValidationError('Enter positive payment amounts with at most two decimal places.')
        result.append({'method': method, 'amount': str(amount.quantize(Decimal('.01')))})
    if sum(Decimal(r['amount']) for r in result) != total:
        raise ValidationError('Split payment amounts must equal the invoice total.')
    return result

def breakdown(invoice):
    return invoice.payments if invoice.paymentMethod == 'Split' else ([{'method': invoice.paymentMethod, 'amount': str(invoice.paid)}] if invoice.paid else [])

def payment_totals(invoices):
    from django.db.models import Sum
    totals = {method: amount for method, amount in invoices.exclude(paymentMethod='Split').values_list('paymentMethod').annotate(amount=Sum('paid'))}
    for rows in invoices.filter(paymentMethod='Split').values_list('payments', flat=True):
        for row in rows:
            method = row['method']
            totals[method] = totals.get(method, Decimal(0)) + Decimal(row['amount'])
    return totals
