"""Validate aggregated size-group rewards against an independent small-cart oracle."""
from decimal import Decimal
from itertools import product, permutations
from types import SimpleNamespace
from unittest import TestCase
from apps.promotions.retail_rules import reward_allocations


class BottleBundleRulesTests(TestCase):
    def test_all_small_cart_combinations_match_bruteforce_grouping(self):
        sizes=(30,50,100)
        rule=SimpleNamespace(rule='BUY_50_REWARD_30_50',repeatable=True)
        for counts in product(range(5),repeat=3):
            # Brute force: explicitly enumerate numbers of 50/100 paid pairs
            # and three reward-size counts; validate disjoint units.
            feasible=[]
            for pairs50,pairs100 in product(range(counts[1]//2+1),range(counts[2]//2+1)):
                groups=pairs50+pairs100
                for r30,r50 in product(range(counts[0]+1),range(counts[1]-2*pairs50+1)):
                    r100=groups-r30-r50
                    if 0<=r100<=min(pairs100,counts[2]-2*pairs100):
                        feasible.append((r30,r50,r100))
            maxgroups=max(map(sum,feasible),default=0)
            candidates=[r for r in feasible if sum(r)==maxgroups]
            for order in permutations(sizes):
                prices={size:Decimal((index+1)*100) for index,size in enumerate(order)}
                lines=[dict(volume=size,qty=count,base=prices[size]*count,key=str(size))
                       for size,count in zip(sizes,counts) if count]
                actual=reward_allocations(rule,lines)
                actual_rewards=tuple(int(actual.get(str(size),0)/prices[size]) for size in sizes)
                # Most units at the cheapest available price, then next price.
                expected=max(candidates,key=lambda r:tuple(r[sizes.index(size)] for size in order))
                self.assertEqual(actual_rewards,expected,(counts,order))

    def test_cheap_100ml_cannot_be_rewarded_by_50ml_pairs(self):
        rule=SimpleNamespace(rule='BUY_50_REWARD_30_50',repeatable=False)
        lines=[dict(volume=100,qty=1,base=Decimal(10),key='too-big'),
               dict(volume=50,qty=2,base=Decimal(200),key='paid'),
               dict(volume=30,qty=1,base=Decimal(50),key='eligible')]
        self.assertEqual(reward_allocations(rule,lines),{'eligible':Decimal('50.00')})

    def test_large_quantity_remains_aggregated(self):
        rule=SimpleNamespace(rule='BUY_50_REWARD_30_50',repeatable=True)
        lines=[dict(volume=100,qty=3_000_000,base=Decimal(3_000_000)*999,key='100')]
        self.assertEqual(reward_allocations(rule,lines),{'100':Decimal(999_000_000)})
