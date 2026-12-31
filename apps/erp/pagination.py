"""Opt-in bounded list pagination, preserving legacy lookup response arrays."""
from django.db import models
from django.db.models import Q
from django.db.models.functions import Coalesce
from rest_framework.pagination import PageNumberPagination
from rest_framework.exceptions import ValidationError

class CataloguePagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200

# Public display fields mapped to trusted ORM paths; never accept arbitrary joins.
RELATED = {
    'Material': {'subcategoryName': 'subcategoryRef__name', 'categoryName': 'categoryRef__name'},
    'Formula': {'fragranceId': 'fragranceId__name', 'fragranceName': 'fragranceId__name',
                'bottleSizeId': 'bottleSizeId__volumeMl', 'concentrationId': 'concentrationId__code'},
    'Movement': {'location': 'stock__location__name', 'user': 'user__username'},
    'Wastage': {'location': 'stock__location__name', 'user': 'user__username'},
    'Invoice': {'branchName': 'branch__name', 'salesperson': 'salesperson__username',
                'paymentStatus': 'status', 'taxTotal': 'tax'},
    'PurchaseOrder': {'supplierName': 'supplier__name', 'warehouseName': 'warehouse__name'},
    'PurchaseReturn': {'returnRef': 'returnNumber','supplierName': 'supplier__name','item': 'material__name'},
    'Receipt': {'supplierName': 'order__supplier__name', 'warehouseName': 'order__warehouse__name', 'poNumber': 'order__poNumber'},
    'Bill': {'supplierName': 'supplier__name'},
    'Transfer': {'sourceName': 'source__name', 'destName': 'destination__name'},
    'Product': {'fragranceName': 'fragranceId__name'},
    'Supplier': {'contact': 'contactPerson'},
}
EXTRA_SEARCH = {
    'Material': ['subcategoryRef__name', 'categoryRef__name'],
    'Formula': ['fragranceId__name', 'fragranceId__code', 'bottleSizeId__name', 'concentrationId__name', 'concentrationId__code'],
    'Movement': ['stock__material__name', 'stock__variant__name', 'stock__location__name', 'user__username'],
    'Wastage': ['stock__material__name', 'stock__variant__name', 'stock__location__name', 'user__username'],
    'Invoice': ['branch__name', 'salesperson__username'],
    'PurchaseOrder': ['supplier__name', 'warehouse__name'],
    'PurchaseReturn': ['supplier__name','material__name','warehouse__name'],
    'Receipt': ['order__supplier__name', 'order__warehouse__name', 'order__poNumber'],
    'Bill': ['supplier__name'],
    'Transfer': ['source__name', 'destination__name'],
    'Product': ['fragranceId__name'],
}

def search_queryset(qs, search, related=True):
    fields = [f.name for f in qs.model._meta.fields
              if isinstance(f, (models.CharField, models.TextField)) and f.name != 'id']
    if related:
        fields += EXTRA_SEARCH.get(qs.model.__name__, [])
    if not fields:
        return qs
    q = Q()
    for field in fields:
        q |= Q(**{field + '__icontains': search[:160]})
    return qs.filter(q)

def ordered_queryset(qs, ordering, default='-created_at'):
    if not ordering:
        return qs.order_by(default, 'pk')
    descending = ordering.startswith('-')
    key = ordering[1:] if descending else ordering
    name = qs.model.__name__
    fields = {f.name: f.name for f in qs.model._meta.fields
              if isinstance(f, (models.CharField, models.TextField, models.DecimalField,
                                models.IntegerField, models.DateField, models.BooleanField))}
    fields.update(RELATED.get(name, {}))
    if key == 'item' and name in ('Movement', 'Wastage'):
        qs = qs.annotate(_list_item=Coalesce('stock__material__name', 'stock__variant__name'))
        fields['item'] = '_list_item'
    if key not in fields:
        raise ValidationError({'ordering': 'This field cannot be sorted server-side.'})
    return qs.order_by(('-' if descending else '') + fields[key], 'pk')
