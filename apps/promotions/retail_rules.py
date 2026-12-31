"""Retail reward calculations. Volumes and prices come from server catalogue."""
from decimal import Decimal, ROUND_HALF_UP

ZERO=Decimal(0)
CENT=Decimal('.01')

def money(n):
    return n.quantize(CENT,rounding=ROUND_HALF_UP)

def reward_allocations(offer, lines):
    """Return per-line rewards, without expanding quantity into individual units.

    Paid and rewarded units are disjoint. Choose the cheapest feasible reward,
    with a stable key tie break. Special manager-authorized promotions may
    reduce a reward unit below its normal price floor, but never below zero.
    """
    rule=offer.rule
    if rule=='BUY_50_REWARD_30_50':
        qualifying=[line for line in lines if line['volume']==50]
        eligible=[line for line in lines if line['volume'] in (30,50)]
        fifty=sum(l['qty'] for l in qualifying)
        units=sum(l['qty'] for l in eligible)
        groups=min(fifty//2,units//3)
        if not offer.repeatable:groups=min(groups,1)
        count=groups
        spare_fifty=fifty-2*groups
        rate=Decimal(1)
    elif rule=='BUY_N_PERCENT_ONE':
        eligible=lines
        groups=sum(l['qty'] for l in eligible)//offer.buy_quantity
        if not offer.repeatable:groups=min(groups,1)
        count=groups
        spare_fifty=None
        rate=offer.discount_percentage/100
    else:
        raise ValueError('Unsupported retail reward rule.')
    if count<=0:return {}
    allocations={}
    # Net unit price reflects an authorized line discount, if any, so a reward
    # never exceeds the value of that line. The selection is deterministic.
    for line in sorted(eligible,key=lambda l:(l['base']/l['qty'],l['key'])):
        reward=min(count,line['qty'])
        if spare_fifty is not None and line['volume']==50:
            reward=min(reward,spare_fifty)
            spare_fifty-=reward
        if not reward:continue
        portion=min(line['base'],money(line['base']*reward/line['qty']*rate))
        allocations[line['key']]=portion
        count-=reward
        if not count:break
    return allocations if count==0 else {}
