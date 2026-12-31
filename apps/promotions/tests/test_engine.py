from decimal import Decimal
from unittest.mock import patch
from django.test import SimpleTestCase
from apps.promotions.services import calculate

class FakeRelation:
    def __init__(self,items):self.items=items
    def all(self):return self.items
class FakeOffer:
    def __init__(self,buy,get,kind='BUY_X_GET_Y',percent=0):
        self.pk='offer-1';self.buy_quantity=buy;self.get_quantity=get
        self.offer_type=kind;self.discount_percentage=Decimal(percent)
        self.repeatable=True;self.discount_amount=Decimal(0)
        self.branches=FakeRelation([])
        self.products=FakeRelation([type('Product',(),{'pk':'rose'})()])
class PromotionCalculationTests(SimpleTestCase):
    @patch('apps.promotions.services.available')
    def test_bogo_two(self,offers):
        offers.return_value=[FakeOffer(1,1)]
        result=calculate(None,type('Branch',(),{'pk':'main'})(),[{'productId':'rose','qty':2,'rate':'1000'}])
        self.assertEqual(result['discount'],Decimal('1000.00'))
    @patch('apps.promotions.services.available')
    def test_buy_two_get_one_six(self,offers):
        offers.return_value=[FakeOffer(2,1)]
        result=calculate(None,type('Branch',(),{'pk':'main'})(),[{'productId':'rose','qty':6,'rate':'800'}])
        self.assertEqual(result['discount'],Decimal('1600.00'))
    @patch('apps.promotions.services.available')
    def test_unrelated_product_not_discounted(self,offers):
        offers.return_value=[FakeOffer(1,1)]
        self.assertIsNone(calculate(None,type('Branch',(),{'pk':'main'})(),[{'productId':'musk','qty':2,'rate':'800'}]))


    @patch('apps.promotions.services.Redemption')
    @patch('apps.promotions.services.available')
    def test_fixed_coupon_is_once_across_multiple_units_and_lines(self,offers,redemptions):
        coupon=FakeOffer(1,1,'FIXED_DISCOUNT')
        coupon.requires_coupon=True;coupon.code='GIFT50';coupon.redemption_limit=1
        coupon.discount_amount=Decimal('50.00')
        coupon.products=FakeRelation([])
        redemptions.objects.filter.return_value.count.return_value=0
        offers.return_value=[coupon]
        lines=[{'productId':'rose','key':'a','qty':3,'rate':'100','minimum':'90'},
               {'productId':'musk','key':'b','qty':1,'rate':'100','minimum':'70'}]
        result=calculate(None,type('Branch',(),{'pk':'main'})(),lines,coupon_code='gift50')
        self.assertEqual(result['discount'],Decimal('50.00'))
        self.assertEqual(sum(result['allocations'].values()),Decimal('50.00'))
        self.assertLessEqual(result['allocations']['a'],Decimal('30.00'))
        self.assertLessEqual(result['allocations']['b'],Decimal('30.00'))
        self.assertIsNone(calculate(None,type('Branch',(),{'pk':'main'})(),lines))

    @patch('apps.promotions.services.Redemption')
    @patch('apps.promotions.services.available')
    def test_coupon_requires_full_value_and_rejects_repeat(self,offers,redemptions):
        from rest_framework.exceptions import ValidationError
        coupon=FakeOffer(1,1,'FIXED_DISCOUNT');coupon.requires_coupon=True;coupon.code='GIFT50'
        coupon.redemption_limit=0 # legacy malformed configuration must still be one-time
        coupon.discount_amount=Decimal('50.00')
        offers.return_value=[coupon]
        branch=type('Branch',(),{'pk':'main'})()
        redemptions.objects.filter.return_value.count.return_value=0
        with self.assertRaises(ValidationError):
            calculate(None,branch,[{'productId':'rose','qty':1,'rate':'100','minimum':'90'}],coupon_code='GIFT50')
        redemptions.objects.filter.return_value.count.return_value=1
        with self.assertRaises(ValidationError):
            calculate(None,branch,[{'productId':'rose','qty':10,'rate':'100','minimum':'90'}],coupon_code='GIFT50')
