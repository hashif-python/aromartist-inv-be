"""Read-only, branch-scoped mobile stock catalogue with independent perfume capacity."""
from itertools import islice
from decimal import Decimal
from django.db.models import Q,OuterRef,Subquery,Value,DecimalField
from django.db.models.functions import Coalesce
from rest_framework.exceptions import ValidationError
from apps.erp import models as m, services as s
from apps.erp.direct_perfume import perfume_stock_location, producible_stock


def _matches(quantity, availability):
    return (availability == 'all' or
            availability == 'available' and quantity > 0 or
            availability == 'low' and 0 < quantity < 5 or
            availability == 'out' and quantity <= 0)


def stock_page(user, branch, params):
    kind = params.get('kind')
    availability = params.get('availability', 'all')
    try:
        offset = int(params.get('offset', 0))
        limit = int(params.get('limit', 40))
    except (ValueError, TypeError):
        raise ValidationError('Invalid stock pagination.')
    if offset < 0 or not 1 <= limit <= 100:
        raise ValidationError('Invalid stock pagination.')
    if kind not in {'formulated', 'finished'} or availability not in {'all', 'available', 'low', 'out'}:
        raise ValidationError('Invalid stock filter.')
    if branch.isVirtual:
        raise ValidationError('Select an authorized physical branch to view stock.')
    search = params.get('search', '').strip()[:120]

    def formulated_rows():
        # Exactly the same physical ingredient/packaging source as perfume POS.
        location = perfume_stock_location(user, branch)
        qs = m.Product.objects.filter(organization=user.organization, directBlend=True, status='active').select_related('fragranceId').order_by('name', 'pk')
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search) | Q(formulaNo__icontains=search) | Q(fragranceId__name__icontains=search))
        if availability=='all':qs=qs[offset:offset+limit+1]
        for product in qs.iterator(chunk_size=100):
            issue = ''
            try:
                available = producible_stock(product, user, location)
            except (ValidationError, ArithmeticError, KeyError, TypeError, ValueError):
                available = 0
                issue = 'Check the saved formulation or packaging configuration.'
            if _matches(available, availability):
                yield dict(id=product.pk, name=product.name, sku=product.code,
                           fragrance=product.fragranceId.name if product.fragranceId_id else '',
                           bottleSize=f'{product.fillVolumeMl.normalize():f} ml',
                           concentration=product.fragranceType or 'Formulated',
                           category='Perfume', available=available, location=location.name,
                           kind='formulated', stockIssue=issue)

    def finished_rows():
        # Finished variants follow the existing POS finished-stock location.
        location = s.stock_location(user, branch)
        s.enforce_location(user, location)
        qs = m.Variant.objects.filter(organization=user.organization, status='active',
              productId__status='active', productId__directBlend=False).select_related(
                  'productId__fragranceId', 'bottleSizeId', 'concentrationId').order_by('productId__name', 'sku', 'pk')
        if search:
            qs = qs.filter(Q(productId__name__icontains=search) | Q(sku__icontains=search) |
                           Q(barcode__icontains=search) | Q(productId__fragranceId__name__icontains=search) |
                           Q(bottleSizeId__name__icontains=search))
        quantities=m.Stock.objects.filter(organization=user.organization,location=location,variant_id=OuterRef('pk')).values('quantity')[:1]
        qs=qs.annotate(_available=Coalesce(Subquery(quantities),Value(Decimal('0')),output_field=DecimalField(max_digits=18,decimal_places=4)))
        if availability=='available':qs=qs.filter(_available__gt=0)
        elif availability=='low':qs=qs.filter(_available__gt=0,_available__lt=5)
        elif availability=='out':qs=qs.filter(_available__lte=0)
        for variant in qs[offset:offset+limit+1].iterator(chunk_size=100):
            yield dict(id=variant.pk, name=variant.productId.name, sku=variant.sku,
                       fragrance=variant.productId.fragranceId.name if variant.productId.fragranceId_id else '',
                       bottleSize=variant.bottleSizeId.name, concentration=variant.concentrationId.name,
                       category=variant.productId.category, price=variant.sellingPrice,
                       available=variant._available, location=location.name, kind='finished')

    token = s.POS_READ_CACHE.set((user, {}, {}))
    try:
        start=0 if kind=='finished' or availability=='all' else offset
        records = list(islice(formulated_rows() if kind == 'formulated' else finished_rows(), start, start + limit + 1))
    finally:
        s.POS_READ_CACHE.reset(token)
    return s.json_num(dict(results=records[:limit], hasMore=len(records) > limit, offset=offset, limit=limit, kind=kind))
