from decimal import Decimal
from unittest import TestCase
from apps.promotions.coupon_rules import fixed_coupon_allocations

D=Decimal

def line(key, qty, base, floor='0'):
    return dict(key=key,qty=qty,base=D(base),minimum=D(floor))

class FixedCouponAllocationTests(TestCase):
    def test_amount_not_multiplied_by_quantity(self):
        self.assertEqual(fixed_coupon_allocations([line('a',3,'300')],D('50')),{'a':D('50.00')})

    def test_multiple_lines_share_one_fixed_amount(self):
        result=fixed_coupon_allocations([line('a',3,'300','90'),line('b',1,'100','70')],D('50'))
        self.assertEqual(sum(result.values()),D('50'))
        self.assertEqual(result,{'a':D('25.00'),'b':D('25.00')})

    def test_never_partially_redeem_below_floor(self):
        self.assertIsNone(fixed_coupon_allocations([line('a',1,'100','90')],D('50')))

    def test_coupon_larger_than_cart_rejected(self):
        self.assertIsNone(fixed_coupon_allocations([line('a',1,'10')],D('50')))

    def test_remainder_and_small_fractional_headroom(self):
        result=fixed_coupon_allocations([line('a',1,'1.00','.995'),line('b',1,'1.00','.98'),line('c',1,'1.00','.98')],D('.03'))
        self.assertEqual(sum(result.values()),D('.03'))
        self.assertEqual(result['a'],D(0))
        self.assertLessEqual(result['b'],D('.02'))
        self.assertLessEqual(result['c'],D('.02'))

    def test_zero_negative_or_fractional_paise_rejected(self):
        for amount in (D(0),D('-1'),D('1.001')):
            self.assertIsNone(fixed_coupon_allocations([line('a',1,'10')],amount))
