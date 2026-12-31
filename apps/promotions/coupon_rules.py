"""Fixed-value coupon allocation, independent of storage and HTTP."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

CENT=Decimal('.01')

def fixed_coupon_allocations(lines, amount):
    """Return exact allocations or None; never partially redeem a coupon."""
    if amount<=0 or amount!=amount.quantize(CENT,rounding=ROUND_HALF_UP):
        return None
    caps={
        line['key']:max(Decimal(0),(line['base']-line['minimum']*line['qty']).quantize(CENT,rounding=ROUND_DOWN))
        for line in lines
    }
    capacity=sum(caps.values(),Decimal(0))
    if amount>capacity:
        return None
    allocations={};remaining=amount
    for key,cap in caps.items():
        portion=min(cap,remaining,(amount*cap/capacity).quantize(CENT,rounding=ROUND_HALF_UP))
        allocations[key]=portion;remaining-=portion
    # Put rounding residue into available headroom without crossing price floors.
    for key,cap in caps.items():
        if not remaining:break
        extra=min(remaining,cap-allocations[key]);allocations[key]+=extra;remaining-=extra
    return allocations if not remaining else None
