"""Retail reward calculations. Volumes and prices come from server catalogue."""
from decimal import Decimal, ROUND_HALF_UP

ZERO=Decimal(0)
CENT=Decimal('.01')
BUNDLE_SIZES=(30,50,100)


def money(n):
    return n.quantize(CENT,rounding=ROUND_HALF_UP)


def _largest_feasible(limit, allowed):
    """Binary search a monotone predicate without expanding individual units."""
    low,high=0,limit
    while low<high:
        mid=(low+high+1)//2
        if allowed(mid):low=mid
        else:high=mid-1
    return low


def _size_bundle_rewards(lines,repeatable):
    """Two paid bottles of the same size (50/100 ml) plus one reward.

    50 ml pairs can fund 30/50 ml rewards; 100 ml pairs can fund 30/50/100 ml.
    Find the largest feasible number of disjoint groups, then the cheapest
    feasible reward units. All counts come from server-validated line volumes.
    """
    eligible=[line for line in lines if line['volume'] in BUNDLE_SIZES]
    counts={size:sum(l['qty'] for l in eligible if l['volume']==size) for size in BUNDLE_SIZES}
    maximum=min(sum(counts.values())//3,counts[50]//2+counts[100]//2)
    if not repeatable:maximum=min(maximum,1)

    def feasible(groups,rewards):
        # Let big_pairs be the number of paid 100 ml groups, the rest are 50 ml.
        # Existing selected rewards must remain disjoint from purchased units.
        if sum(rewards.values())>groups or any(rewards[s]>counts[s] for s in BUNDLE_SIZES):
            return False
        lower=max(rewards[100],groups-(counts[50]-rewards[50])//2,0)
        upper=min(groups,(counts[100]-rewards[100])//2)
        if lower>upper:return False
        # At the maximum feasible number of big pairs, total reward capacity
        # is maximal: replacing a small pair releases two 50 ml units while
        # consuming at most two of the available 100 ml reward units.
        capacity=counts[30]+counts[50]-2*(groups-upper)+min(upper,counts[100]-2*upper)
        return capacity>=groups

    chosen=dict.fromkeys(BUNDLE_SIZES,0)
    groups=_largest_feasible(maximum,lambda g:feasible(g,chosen))
    if not groups:return {}
    remaining=groups
    result={}
    # Every greedy selection preserves the ability to finish the required
    # groups, even when an unusually cheap 100 ml unit cannot be a reward.
    for line in sorted(eligible,key=lambda l:(l['base']/l['qty'],l['key'])):
        size=line['volume']
        take=_largest_feasible(min(remaining,line['qty']),
            lambda q:feasible(groups,{**chosen,size:chosen[size]+q}))
        if not take:continue
        chosen[size]+=take
        result[line['key']]=min(line['base'],money(line['base']*take/line['qty']))
        remaining-=take
        if not remaining:break
    return result if not remaining else {}


def reward_allocations(offer, lines):
    """Return per-line rewards, without expanding quantity into individual units.

    Paid and rewarded units are disjoint. Choose the cheapest feasible reward,
    with a stable key tie break. Special manager-authorized promotions may
    reduce a reward unit below its normal price floor, but never below zero.
    """
    rule=offer.rule
    # Keep the existing stored/API rule ID so already-created offers continue
    # working; its supported qualifying and reward sizes are now broader.
    if rule=='BUY_50_REWARD_30_50':
        return _size_bundle_rewards(lines,offer.repeatable)
    elif rule=='BUY_N_PERCENT_ONE':
        eligible=lines
        groups=sum(l['qty'] for l in eligible)//offer.buy_quantity
        if not offer.repeatable:groups=min(groups,1)
        count=groups
        rate=offer.discount_percentage/100
    else:
        raise ValueError('Unsupported retail reward rule.')
    if count<=0:return {}
    allocations={}
    # Net unit price reflects an authorized line discount, if any, so a reward
    # never exceeds the value of that line. The selection is deterministic.
    for line in sorted(eligible,key=lambda l:(l['base']/l['qty'],l['key'])):
        reward=min(count,line['qty'])
        if not reward:continue
        portion=min(line['base'],money(line['base']*reward/line['qty']*rate))
        allocations[line['key']]=portion
        count-=reward
        if not count:break
    return allocations if count==0 else {}
