from collections import defaultdict
from decimal import Decimal
from django.db.models import Sum
from .models import SalesReturn, InvoiceLine
from .split_payments import breakdown

ZERO = Decimal('0')
METHODS = ('Cash', 'UPI', 'Card', 'Bank Transfer')

def collection_summary(invoices, refund_scope=None, start=None, end=None):
    def row():
        return dict(sales=ZERO, collected=ZERO, refunds=ZERO, netCollections=ZERO, discounts=ZERO, tax=ZERO, orders=0, splitOrders=0, outstanding=ZERO, paymentTotals={k:ZERO for k in METHODS}, refundTotals={k:ZERO for k in METHODS})
    total=row(); daily=defaultdict(row)
    for inv in invoices.defer(None).iterator(chunk_size=1000):
        for target in (total,daily[str(inv.date)]):
            target['sales']+=inv.total; target['orders']+=1
            target['discounts']+=inv.discount; target['tax']+=inv.tax
            target['outstanding']+=max(ZERO,inv.total-inv.paid)
            target['splitOrders']+=int(inv.paymentMethod=='Split')
            for payment in breakdown(inv):
                method=payment['method']; amount=Decimal(str(payment['amount']))
                target['paymentTotals'][method]=target['paymentTotals'].get(method,ZERO)+amount
                target['collected']+=amount
    refunds=SalesReturn.objects.filter(line__invoice__in=refund_scope if refund_scope is not None else invoices)
    if start: refunds=refunds.filter(date__gte=start)
    if end: refunds=refunds.filter(date__lte=end)
    for day,method,amount in refunds.values_list('date','refundMethod').annotate(amount=Sum('refundAmount')):
        for target in (total,daily[str(day)]):
            target['refunds']+=amount
            target['refundTotals'][method]=target['refundTotals'].get(method,ZERO)+amount
    for target in [total,*daily.values()]:
        target['netCollections']=target['collected']-target['refunds']
    total['unitsSold']=InvoiceLine.objects.filter(invoice__in=invoices).aggregate(n=Sum('qty'))['n'] or 0
    total['daily']=[dict(date=k,**v) for k,v in sorted(daily.items())]
    return total
