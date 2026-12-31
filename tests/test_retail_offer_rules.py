from decimal import Decimal
from django.test import TestCase
from apps.erp import models as m
from apps.promotions.models import Offer, Redemption
from tests import test_pos_mobile as mobile_fixtures
from tests import test_fragrance_autofill as direct_fixtures


class RetailOffers(TestCase):
    def setUp(self):
        mobile_fixtures.MobilePOS.setUp(self)
        self.api.force_authenticate(self.user)
        self.bottle30=m.BottleSize.objects.create(organization=self.org,name='30 ml',volumeMl=30,bottleMaterialRef=self.bot)
        self.v30=m.Variant.objects.create(organization=self.org,name='Perfume 30 ml',sku='P30',productId=self.prod,fragranceId=self.fr,bottleSizeId=self.bottle30,concentrationId=self.conc,formulaId=self.form,sellingPrice=399,minSellingPrice=350)
        m.Stock.objects.create(organization=self.org,location=self.br,variant=self.v30,quantity=20)
        self.bottle100=m.BottleSize.objects.create(organization=self.org,name='100 ml',volumeMl=100,bottleMaterialRef=self.bot)
        self.v100=m.Variant.objects.create(organization=self.org,name='Perfume 100 ml',sku='P100',productId=self.prod,fragranceId=self.fr,bottleSizeId=self.bottle100,concentrationId=self.conc,formulaId=self.form,sellingPrice=999,minSellingPrice=800)
        m.Stock.objects.create(organization=self.org,location=self.br,variant=self.v100,quantity=20)

    def api_post(self,path,data,status=200):
        result=self.api.post('/api/v1/'+path+'/',data,format='json')
        self.assertEqual(result.status_code,status,result.data)
        return result.data

    def offer(self,rule,**kwargs):
        fields=dict(name=rule,code=rule,rule=rule,status='active',repeatable=False,requires_coupon=False,automatic=True,redemption_limit=0,buy_quantity=2,get_quantity=1,offer_type='BUY_X_GET_Y')
        if rule=='BUY_N_PERCENT_ONE':
            fields.update(offer_type='PERCENTAGE_DISCOUNT',discount_percentage=40)
        elif rule=='SINGLE_ITEM_VOUCHER':
            fields.update(offer_type='FIXED_DISCOUNT',discount_amount=100,requires_coupon=True,automatic=False,redemption_limit=1,code='VOUCHER-100')
        return self.api_post('offers',{**fields,**kwargs},201)

    def cart(self,*rows,**kwargs):
        return dict(branchId=self.br.pk,cart=[dict(id=v.pk,qty=q) for v,q in rows],paymentMethod='Cash',tendered=10000,**kwargs)

    def test_50ml_bogo_rule_and_cheapest_free_mobile_checkout(self):
        offer=self.offer('BUY_50_REWARD_30_50')
        self.api.force_authenticate(self.cashier)
        self.api_post('pos/mobile/shifts',dict(branchId=self.br.pk,registerId=self.reg.pk,opening=100),201)
        for cart in [self.cart((self.v,2)),self.cart((self.v,1),(self.v30,2)),self.cart((self.v30,3))]:
            self.assertEqual(self.api_post('perfume-quote',cart)['promotionDiscount'],0)
        cart=self.cart((self.v,2),(self.v30,1))
        quote=self.api_post('perfume-quote',cart)
        self.assertEqual((quote['subtotal'],quote['promotionDiscount'],quote['total']),(1597,399,1198))
        self.assertEqual(quote['offer']['id'],offer['id'])
        self.assertEqual(quote['offer']['rewardAllocations'],[dict(key=self.v30.pk,discount=399)])
        result=self.api_post('pos/mobile/checkout',{**cart,'expectedTotal':1198,'checkoutKey':'retail-bogo-mobile'},201)
        self.assertEqual(result['invoice']['total'],1198)
        self.assertEqual(m.InvoiceLine.objects.get(variant=self.v30).total,0)
        self.assertEqual(m.Stock.objects.get(variant=self.v30,location=self.br).quantity,19)
        self.assertEqual(m.Stock.objects.get(variant=self.v,location=self.br).quantity,18)
        self.assertEqual(Redemption.objects.get().snapshot['rule'],'BUY_50_REWARD_30_50')

    def test_three_50ml_and_repeatable_groups(self):
        self.offer('BUY_50_REWARD_30_50',repeatable=True)
        for rows,discount in [([(self.v,3)],599), ([(self.v,6)],1198), ([(self.v,4),(self.v30,2)],798), ([(self.v,3),(self.v30,3)],399)]:
            self.assertEqual(self.api_post('perfume-quote',self.cart(*rows))['promotionDiscount'],discount)

    def test_100ml_bundle_eligible_reward_sizes_and_exclusions(self):
        offer=self.offer('BUY_50_REWARD_30_50')
        for rows,discount in [
            ([(self.v100,3)],999),
            ([(self.v100,2),(self.v,1)],599),
            ([(self.v100,2),(self.v30,1)],399),
            ([(self.v100,2)],0),
            ([(self.v,2),(self.v100,1)],0),
            ([(self.v100,1),(self.v,1),(self.v30,1)],0),
            ([(self.v100,1),(self.v30,2)],0),
            ([(self.v100,2),(self.v,1),(self.v30,1)],399),
        ]:
            with self.subTest(rows=[(v.sku,q) for v,q in rows]):
                quote=self.api_post('perfume-quote',self.cart(*rows))
                self.assertEqual(quote['promotionDiscount'],discount)
                if discount:
                    self.assertEqual(quote['offer']['id'],offer['id'])
                else:self.assertIsNone(quote['offer'])

    def test_100ml_mobile_checkout_preserves_paid_units_and_deducts_free_stock(self):
        self.offer('BUY_50_REWARD_30_50')
        self.api.force_authenticate(self.cashier)
        self.api_post('pos/mobile/shifts',dict(branchId=self.br.pk,registerId=self.reg.pk,opening=100),201)
        cart=self.cart((self.v100,2),(self.v,1))
        quote=self.api_post('perfume-quote',cart)
        self.assertEqual((quote['subtotal'],quote['promotionDiscount'],quote['total']),(2597,599,1998))
        self.assertEqual(quote['offer']['rewardAllocations'],[dict(key=self.v.pk,discount=599)])
        inv=self.api_post('pos/mobile/checkout',{**cart,'expectedTotal':1998,'checkoutKey':'retail-100ml-mobile'},201)['invoice']
        self.assertEqual(inv['total'],1998)
        self.assertEqual(m.InvoiceLine.objects.get(variant=self.v).total,0)
        self.assertEqual(m.InvoiceLine.objects.get(variant=self.v100).total,1998)
        self.assertEqual(m.Stock.objects.get(variant=self.v,location=self.br).quantity,19)
        self.assertEqual(m.Stock.objects.get(variant=self.v100,location=self.br).quantity,18)


    def test_repeatable_50_and_100ml_groups_do_not_double_use_units(self):
        self.offer('BUY_50_REWARD_30_50',repeatable=True)
        for rows,discount in [
            ([(self.v100,6)],1998),
            ([(self.v100,4),(self.v,2)],1198),
            ([(self.v100,3),(self.v,2),(self.v30,1)],1398),
            ([(self.v100,1),(self.v,4),(self.v30,1)],399),
            ([(self.v100,2),(self.v,2),(self.v30,2)],798),
            ([(self.v100,3),(self.v,3)],1598),
        ]:
            with self.subTest(rows=[(v.sku,q) for v,q in rows]):
                self.assertEqual(self.api_post('perfume-quote',self.cart(*rows))['promotionDiscount'],discount)

    def test_single_item_voucher_rejects_multi_quantity_and_redeems_once(self):
        offer=self.offer('SINGLE_ITEM_VOUCHER')
        for rows in [[(self.v,2)],[(self.v,1),(self.v30,1)]]:
            self.api_post('perfume-quote',self.cart(*rows,couponCode=offer['code']),400)
        body=self.cart((self.v,1),couponCode=offer['code'])
        self.assertEqual(self.api_post('perfume-quote',body)['total'],499)
        self.api_post('sales/pos/checkout',{**body,'expectedTotal':499,'checkoutKey':'retail-voucher-once'},201)
        self.assertEqual(Redemption.objects.count(),1)
        self.api_post('perfume-quote',body,400)

    def test_percent_discount_only_one_purchased_unit(self):
        self.offer('BUY_N_PERCENT_ONE')
        self.assertEqual(self.api_post('perfume-quote',self.cart((self.v,1)))['promotionDiscount'],0)
        cart=self.cart((self.v,1),(self.v30,1))
        quote=self.api_post('perfume-quote',cart)
        self.assertEqual(Decimal(str(quote['promotionDiscount'])),Decimal('159.60'))
        self.assertEqual(Decimal(str(quote['total'])),Decimal('838.40'))
        self.api_post('sales/pos/checkout',{**cart,'expectedTotal':'838.40','checkoutKey':'retail-percent-one'},201)
        self.assertEqual(m.InvoiceLine.objects.get(variant=self.v30).total,Decimal('239.40'))
        self.assertEqual(m.InvoiceLine.objects.get(variant=self.v).discount,0)
        self.assertEqual(self.api_post('perfume-quote',self.cart((self.v,2)))['promotionDiscount'],239.6)

    def test_special_reward_does_not_enable_unauthorized_extra_manual_discount(self):
        self.offer('BUY_N_PERCENT_ONE')
        cart=self.cart((self.v,1),(self.v30,1),discount=1)
        self.api.force_authenticate(self.cashier)
        self.api_post('perfume-quote',cart,403)
        self.api.force_authenticate(self.user)
        self.api_post('perfume-quote',cart,400)
        self.api_post('sales/pos/checkout',{**cart,'checkoutKey':'extra-discount'},400)
        self.assertFalse(m.Invoice.objects.exists())

    def test_offer_configuration_validation_and_standard_preservation(self):
        self.api_post('offers',dict(name='Bad',code='BAD',rule='BUY_50_REWARD_30_50',offer_type='BUY_X_GET_Y',buy_quantity=1,get_quantity=1),400)
        self.api_post('offers',dict(name='Bad',code='BAD',rule='SINGLE_ITEM_VOUCHER',offer_type='FIXED_DISCOUNT',discount_amount=100),400)
        self.api_post('offers',dict(name='Bad',code='BAD',rule='BUY_N_PERCENT_ONE',offer_type='PERCENTAGE_DISCOUNT',buy_quantity=2,discount_percentage=0),400)
        legacy=self.api_post('offers',dict(name='Existing',code='EXISTING',offer_type='FIXED_DISCOUNT',discount_amount=10,status='active'),201)
        self.assertEqual(legacy['rule'],'STANDARD')
        self.assertEqual(self.api_post('perfume-quote',self.cart((self.v,2)))['promotionDiscount'],20)


class DirectRetailOfferTest(TestCase):
    def setUp(self):
        direct_fixtures.FragranceAutofillTests.setUp(self)

    def test_direct_product_quote_and_invoice_use_stored_volume_and_same_reward(self):
        self.bottle.volumeMl=50;self.bottle.save()
        self.rose.pricesByType={'EDP':{self.bottle.pk:'500'}};self.rose.save()
        p=self.api.post('/api/v1/perfume-products/',{**self.payload,'fillVolumeMl':50},format='json')
        self.assertEqual(p.status_code,201,p.data)
        size30=m.BottleSize.objects.create(organization=self.org,name='30 ml',volumeMl=30,bottleMaterialRef=self.packaging[0],capMaterialRef=self.packaging[1],pumpMaterialRef=self.packaging[2],labelMaterialRef=self.packaging[3])
        self.rose.pricesByType={'EDP':{self.bottle.pk:'500',size30.pk:'300'}};self.rose.save()
        q=self.api.post('/api/v1/perfume-products/',{**self.payload,'bottleSizeId':size30.pk,'fillVolumeMl':30},format='json')
        self.assertEqual(q.status_code,201,q.data)
        Offer.objects.create(organization=self.org,rule='BUY_50_REWARD_30_50',name='50 ml sale',code='B2G1',offer_type='BUY_X_GET_Y',buy_quantity=2,get_quantity=1,status='active',repeatable=False)
        cart=[dict(productId=r.data['id'],qty=qty,recipeRevision=r.data['recipeRevision'],pricingToken=r.data['pricingToken'],volumeMl=1) for r,qty in [(p,2),(q,1)]]
        body=dict(branchId=self.br.pk,cart=cart,paymentMethod='Cash',tendered=10000)
        quote=self.api.post('/api/v1/perfume-quote/',body,format='json')
        self.assertEqual(quote.status_code,200,quote.data)
        self.assertEqual((quote.data['promotionDiscount'],quote.data['total']),(300,1000))
        inv=self.api.post('/api/v1/sales/pos/checkout/',{**body,'expectedTotal':1000,'checkoutKey':'retail-direct-50-30'},format='json')
        self.assertEqual(inv.status_code,201,inv.data)
        self.assertEqual(m.InvoiceLine.objects.get(product_id=q.data['id']).total,0)
        self.assertEqual(m.Stock.objects.get(location=self.br,material=self.packaging[0]).quantity,97)

    def test_direct_100ml_offer_uses_catalogue_sizes_instead_of_client_volume(self):
        self.bottle.volumeMl=100;self.bottle.save()
        size50=m.BottleSize.objects.create(organization=self.org,name='50 ml',volumeMl=50,bottleMaterialRef=self.packaging[0],capMaterialRef=self.packaging[1],pumpMaterialRef=self.packaging[2],labelMaterialRef=self.packaging[3])
        self.rose.pricesByType={'EDP':{self.bottle.pk:'999',size50.pk:'599'}};self.rose.save()
        p=self.api.post('/api/v1/perfume-products/',{**self.payload,'fillVolumeMl':100},format='json')
        self.assertEqual(p.status_code,201,p.data)
        q=self.api.post('/api/v1/perfume-products/',{**self.payload,'bottleSizeId':size50.pk,'fillVolumeMl':50},format='json')
        self.assertEqual(q.status_code,201,q.data)
        Offer.objects.create(organization=self.org,rule='BUY_50_REWARD_30_50',name='Large bottle sale',code='B2G1-LARGE',offer_type='BUY_X_GET_Y',buy_quantity=2,get_quantity=1,status='active',repeatable=False)
        cart=[dict(productId=r.data['id'],qty=qty,recipeRevision=r.data['recipeRevision'],pricingToken=r.data['pricingToken'],volumeMl=1) for r,qty in [(p,2),(q,1)]]
        body=dict(branchId=self.br.pk,cart=cart,paymentMethod='Cash',tendered=10000)
        quote=self.api.post('/api/v1/perfume-quote/',body,format='json')
        self.assertEqual(quote.status_code,200,quote.data)
        self.assertEqual((quote.data['subtotal'],quote.data['promotionDiscount'],quote.data['total']),(2597,599,1998))
        inv=self.api.post('/api/v1/sales/pos/checkout/',{**body,'expectedTotal':1998,'checkoutKey':'retail-direct-100-50'},format='json')
        self.assertEqual(inv.status_code,201,inv.data)
        self.assertEqual(m.InvoiceLine.objects.get(product_id=q.data['id']).total,0)
        self.assertEqual(m.Stock.objects.get(location=self.br,material=self.packaging[0]).quantity,97)
