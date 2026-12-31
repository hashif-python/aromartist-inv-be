"""Server-authoritative, single non-stacking promotion and coupon engine."""
from decimal import Decimal,ROUND_HALF_UP
from django.utils import timezone
from django.db import models
from rest_framework.exceptions import ValidationError
from .models import Offer,Redemption
from .coupon_rules import fixed_coupon_allocations
from .retail_rules import reward_allocations
CENT=Decimal('.01')
def rounded(n):return n.quantize(CENT,rounding=ROUND_HALF_UP)
def available(organization,branch):
    now=timezone.now()
    return (Offer.objects.filter(organization=organization,status='active')
      .filter(models.Q(starts_at__isnull=True)|models.Q(starts_at__lte=now))
      .filter(models.Q(ends_at__isnull=True)|models.Q(ends_at__gte=now))
      .prefetch_related('products','branches').order_by('-priority','id'))

def normalize_coupon(code):
    if code is None or code=='':return ''
    if not isinstance(code,str) or len(code.strip())>50:
        raise ValidationError('Invalid coupon code.')
    return code.strip().upper()

def eligible(organization,branch,lines,coupon_code=None,lock=False):
    coupon=normalize_coupon(coupon_code)
    normalized=[]
    for line in lines:
        qty=int(line['qty']);rate=Decimal(str(line['rate']))
        if qty<=0 or rate<0:raise ValidationError('Invalid offer quote line.')
        normalized.append(dict(productId=str(line['productId']),qty=qty,rate=rate,
            key=str(line.get('key',line['productId'])),base=Decimal(str(line.get('lineTotal',rate*qty))),
            minimum=Decimal(str(line.get('minimum',0))),volume=Decimal(str(line.get('volumeMl') or 0))))
    normalized.sort(key=lambda row:(row['productId'],row['key']))
    qs=available(organization,branch)
    if lock:qs=qs.select_for_update()
    results=[]
    for offer in qs:
        requires_coupon=getattr(offer,'requires_coupon',False)
        if coupon:
            if not requires_coupon or str(offer.code).upper()!=coupon:continue
        elif requires_coupon:continue
        limit=1 if requires_coupon else getattr(offer,'redemption_limit',0)
        if limit and Redemption.objects.filter(offer=offer).count()>=limit:continue
        branch_ids={str(x.pk) for x in offer.branches.all()}
        if branch_ids and str(branch.pk) not in branch_ids:continue
        ids={str(x.pk) for x in offer.products.all()}
        applicable=[x for x in normalized if not ids or x['productId'] in ids]
        if not applicable:continue
        rule=getattr(offer,'rule','STANDARD')
        if rule=='SINGLE_ITEM_VOUCHER' and sum(x['qty'] for x in normalized)!=1:continue
        if rule in ('BUY_50_REWARD_30_50','BUY_N_PERCENT_ONE'):
            allocations=reward_allocations(offer,applicable)
            amount=sum(allocations.values(),Decimal(0))
            if amount>0:
                results.append(dict(offer=offer,discount=amount,eligibleIds={x['productId'] for x in applicable},allocations=allocations))
            continue
        if requires_coupon:
            # One fixed face value per checkout, not a discount per unit.
            # Never consume a coupon for a partial amount or breach a line's minimum price.
            if offer.offer_type!='FIXED_DISCOUNT':continue
            amount=offer.discount_amount
            # These explicitly configured retail vouchers may cross the normal
            # minimum price, but never exceed one eligible product's value.
            # Standard coupons retain their existing minimum-price protection.
            coupon_lines=[dict(x,minimum=Decimal(0)) for x in applicable] if rule=='SINGLE_ITEM_VOUCHER' else applicable
            allocations=fixed_coupon_allocations(coupon_lines,amount)
            if allocations is None:continue
            results.append(dict(offer=offer,discount=amount,eligibleIds={x['productId'] for x in applicable},allocations=allocations))
            continue
        discount=Decimal(0);rewards={}
        if offer.offer_type=='BUY_X_GET_Y':
            if not offer.buy_quantity or not offer.get_quantity:continue
            groups=sum(x['qty'] for x in applicable)//(offer.buy_quantity+offer.get_quantity)
            free=(groups if offer.repeatable else min(groups,1))*offer.get_quantity
            for line in sorted(applicable,key=lambda x:(x['rate'],x['key'])):
                units=min(free,line['qty']);discount+=line['rate']*units;free-=units
                rewards[line['key']]=units
                if not free:break
        elif offer.offer_type=='PERCENTAGE_DISCOUNT':
            if not 0<=offer.discount_percentage<=100:continue
            discount=sum((x['rate']*x['qty'] for x in applicable),Decimal(0))*offer.discount_percentage/100
        elif offer.offer_type=='FIXED_DISCOUNT':
            discount=sum((min(x['rate'],offer.discount_amount)*x['qty'] for x in applicable),Decimal(0))
        base=sum((x['base'] for x in applicable),Decimal(0))
        amount=min(rounded(discount),base)
        if amount<=0:continue
        remaining=amount;allocations={};valid=True
        for index,line in enumerate(applicable):
            portion=remaining if index==len(applicable)-1 else min(remaining,line['base'],rounded(amount*line['base']/base))
            if offer.offer_type=='BUY_X_GET_Y':
                portion=min(remaining,line['rate']*rewards.get(line['key'],0))
            portion=min(portion,line['base'])
            if (line['base']-portion)/line['qty']<line['minimum']:
                valid=False;break
            allocations[line['key']]=portion;remaining-=portion
        applied=amount-remaining
        if valid and applied>0:
            results.append(dict(offer=offer,discount=applied,eligibleIds={x['productId'] for x in applicable},allocations=allocations))
    return results

def calculate(organization,branch,lines,offer_id=None,coupon_code=None,lock=False,results=None):
    coupon=normalize_coupon(coupon_code)
    if coupon and offer_id not in (None,'','auto'):
        raise ValidationError('A coupon cannot be combined with another promotion.')
    if not coupon and offer_id=='none':return None
    candidates=results if results is not None else eligible(organization,branch,lines,coupon,lock)
    if coupon:
        if not candidates:raise ValidationError('Coupon is invalid, expired, fully redeemed or not eligible for this cart.')
        return max(candidates,key=lambda x:x['discount'])
    if offer_id not in (None,'','auto'):
        candidates=[x for x in candidates if str(x['offer'].pk)==str(offer_id)]
        if not candidates:raise ValidationError('Selected offer is not eligible for this cart.')
    else:candidates=[x for x in candidates if getattr(x['offer'],'automatic',True)]
    return max(candidates,key=lambda x:x['discount'],default=None)

def quote_promotions(organization,branch,entries,offer_id=None,coupon_code=None):
    coupon=normalize_coupon(coupon_code)
    candidates=eligible(organization,branch,entries,coupon)
    selected=calculate(organization,branch,entries,offer_id,coupon,results=candidates)
    def info(row):
        data=dict(id=row['offer'].pk,name=row['offer'].name,discount=row['discount'],automatic=row['offer'].automatic)
        rule=getattr(row['offer'],'rule','STANDARD')
        if rule!='STANDARD':
            data.update(rule=rule,rewardAllocations=[dict(key=key,discount=amount) for key,amount in row['allocations'].items() if amount>0])
        return data
    return selected,[info(x) for x in candidates if not coupon],info(selected) if selected else None

def apply_to_invoice(invoice,offer_id=None,coupon_code=None):
    lines=list(invoice.lines.select_related('product','variant__productId','variant__bottleSizeId').order_by('pk'))
    entries=[dict(productId=line.product_id or line.variant.productId_id,key=line.variant_id or line.product_id,
        qty=line.qty,rate=line.rate,lineTotal=line.total,volumeMl=line.product.fillVolumeMl if line.product_id else (line.variant.fillVolumeMl or line.variant.bottleSizeId.volumeMl),
        minimum=line.product.minSellingPrice if line.product_id else line.variant.minSellingPrice) for line in lines]
    result=calculate(invoice.organization,invoice.branch,entries,offer_id,coupon_code,lock=True)
    if not result:return None
    applied=Decimal(0)
    for line in lines:
        portion=result['allocations'].get(str(line.variant_id or line.product_id),Decimal(0))
        if not portion:continue
        line.discount+=portion;line.total-=portion
        line.save(update_fields=['discount','total']);applied+=portion
    invoice.discount+=applied;invoice.total-=applied
    Redemption.objects.create(organization=invoice.organization,offer=result['offer'],invoice=invoice,discount=applied,
        snapshot={'name':result['offer'].name,'code':result['offer'].code,'type':result['offer'].offer_type,
                  'coupon':bool(normalize_coupon(coupon_code)), 'rule':getattr(result['offer'],'rule','STANDARD')})
    return applied
