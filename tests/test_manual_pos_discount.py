from decimal import Decimal
from django.test import TestCase
from apps.erp import models as m
from apps.pos.models import Draft, Sale
from apps.promotions.models import Offer, Redemption
from tests import test_pos_mobile as mobile_fixtures
from tests import test_fragrance_autofill as blend_fixtures


class ManualPOSDiscountTests(TestCase):
    def setUp(self):
        mobile_fixtures.MobilePOS.setUp(self)
        self.payload={'branchId':self.br.pk,'cart':[{'id':self.v.pk,'qty':1}],
                      'paymentMethod':'Cash','discount':50,'tendered':600}
        self.api.post('/api/v1/pos/mobile/shifts/',{
            'branchId':self.br.pk,'registerId':self.reg.pk,'opening':100
        },format='json')

    def post_api(self,path,body,code):
        r=self.api.post('/api/v1/'+path+'/',body,format='json')
        self.assertEqual(r.status_code,code,r.data)
        return r.data

    def authorize(self):
        self.role.permissions += ['pos.discount.apply']
        self.role.save()

    def test_discount_permission_required_on_quote_hold_and_both_checkout_routes(self):
        self.post_api('perfume-quote',self.payload,403)
        self.post_api('pos/mobile/drafts',{'branchId':self.br.pk,'payload':self.payload},403)
        self.post_api('pos/mobile/checkout',{**self.payload,'checkoutKey':'unauthorized-mobile'},403)
        self.post_api('sales/pos/checkout',{**self.payload,'checkoutKey':'unauthorized-web'},403)
        self.assertFalse(m.Invoice.objects.exists())
        self.assertEqual(m.Stock.objects.get(location=self.br,variant=self.v).quantity,20)

    def test_authorized_cashier_quote_held_cart_post_and_retry(self):
        self.authorize()
        quote=self.post_api('perfume-quote',self.payload,200)
        self.assertEqual((quote['subtotal'],quote['manualDiscount'],quote['promotionDiscount'],quote['total']),(599,50,0,549))
        request={**self.payload,'expectedTotal':quote['total']}
        held=self.post_api('pos/mobile/drafts',{'branchId':self.br.pk,'payload':request},201)
        self.assertEqual(Draft.objects.get(pk=held['id']).payload['discount'],50)
        body={**held['payload'],'draftId':held['id'],'revision':held['revision'],'checkoutKey':'manual-mobile-retry'}
        posted=self.post_api('pos/mobile/checkout',body,201)['invoice']
        self.assertEqual((posted['discount'],posted['total'],posted['change']),(50,549,51))
        self.assertEqual(Draft.objects.get(pk=held['id']).status,'Posted')
        again=self.post_api('pos/mobile/checkout',body,200)['invoice']
        self.assertEqual(posted['id'],again['id'])
        self.assertEqual(Sale.objects.count(),1)
        self.assertEqual(m.Stock.objects.get(location=self.br,variant=self.v).quantity,19)

    def test_coupon_and_manual_discount_respect_minimum_and_rollback(self):
        self.authorize()
        coupon=Offer.objects.create(organization=self.org,name='Test coupon',code='GIFT20',status='active',
            offer_type='FIXED_DISCOUNT',discount_amount=20,requires_coupon=True,automatic=False,
            repeatable=False,redemption_limit=1)
        too_much={**self.payload,'couponCode':coupon.code,'discount':80,'checkoutKey':'invalid-floor'}
        self.post_api('perfume-quote',too_much,400)
        self.post_api('sales/pos/checkout',too_much,400)
        self.assertFalse(m.Invoice.objects.exists())
        self.assertFalse(Redemption.objects.exists())
        self.assertEqual(m.Stock.objects.get(location=self.br,variant=self.v).quantity,20)
        valid={**too_much,'discount':30,'checkoutKey':'valid-coupon-discount'}
        quote=self.post_api('perfume-quote',valid,200)
        self.assertEqual((quote['manualDiscount'],quote['promotionDiscount'],quote['total']),(30,20,549))
        inv=self.post_api('sales/pos/checkout',{**valid,'expectedTotal':549},201)['invoice']
        self.assertEqual(Decimal(str(inv['discount'])),Decimal('50'))
        self.assertEqual(Decimal(str(inv['total'])),Decimal('549'))
        self.assertEqual(Redemption.objects.count(),1)
        self.assertEqual(m.Stock.objects.get(location=self.br,variant=self.v).quantity,19)

    def test_invalid_amounts_never_post(self):
        self.authorize()
        for i,discount in enumerate([-1,600,'1.001','NaN','Infinity']):
            body={**self.payload,'discount':discount,'checkoutKey':f'invalid-discount-{i}'}
            self.post_api('perfume-quote',body,400)
            self.post_api('sales/pos/checkout',body,400)
        self.assertFalse(m.Invoice.objects.exists())


class ManualBlendDiscountTests(TestCase):
    def setUp(self):
        blend_fixtures.FragranceAutofillTests.setUp(self)

    def test_direct_perfume_quote_and_checkout_agree_and_deduct_stock_once(self):
        result=self.api.post('/api/v1/perfume-products/',self.payload,format='json')
        self.assertEqual(result.status_code,201,result.data)
        p=result.data
        body={'branchId':self.br.pk,'cart':[{'productId':p['id'],'qty':1,
            'recipeRevision':p['recipeRevision'],'pricingToken':p['pricingToken']}],
            'discount':100,'paymentMethod':'Cash','tendered':700,'checkoutKey':'manual-blend-test'}
        quote=self.api.post('/api/v1/perfume-quote/',body,format='json')
        self.assertEqual(quote.status_code,200,quote.data)
        self.assertEqual((quote.data['subtotal'],quote.data['manualDiscount'],quote.data['total']),(799,100,699))
        posted=self.api.post('/api/v1/sales/pos/checkout/',{**body,'expectedTotal':699},format='json')
        self.assertEqual(posted.status_code,201,posted.data)
        self.assertEqual(Decimal(str(posted.data['invoice']['total'])),Decimal('699'))
        self.assertEqual(m.Stock.objects.get(location=self.br,material=self.ingredients[0]).quantity,980)
        self.assertEqual(m.Stock.objects.get(location=self.br,material=self.ingredients[2]).quantity,920)
