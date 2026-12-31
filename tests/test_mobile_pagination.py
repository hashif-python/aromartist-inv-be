"""Mobile paging is opt-in and preserves scoped legacy responses and checkout details."""
from datetime import timedelta
from django.test import TestCase
from django.utils import timezone
from unittest.mock import patch
from apps.erp import models as m
from apps.pos.models import Draft
from apps.promotions.models import Offer
from tests import test_workflows as fixtures


class MobilePaginationTests(TestCase):
    def setUp(self):
        fixtures.Workflows.setUp(self)
        self.br.warehouse = self.wh
        self.br.save()

    def mobile(self, resource, **params):
        response = self.api.get('/api/v1/pos/mobile/'+resource+'/', {'branchId':self.br.pk, **params})
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_customer_search_and_bounded_pages(self):
        m.Customer.objects.bulk_create([
            m.Customer(organization=self.org,name=f'Customer {i:03}',mobile=f'999{i:04}') for i in range(205)
        ])
        m.Customer.objects.create(organization=self.other,name='Customer foreign',mobile='12345')
        first=self.mobile('customers',page=1,page_size=20)
        second=self.mobile('customers',page=2,page_size=20)
        self.assertEqual(first['count'],205)
        self.assertEqual(len(first['results']),20)
        self.assertEqual(len(second['results']),20)
        self.assertFalse(set(r['id'] for r in first['results'])&set(r['id'] for r in second['results']))
        self.assertEqual(self.mobile('customers',page=1,page_size=20,search='204')['count'],1)
        self.assertEqual(len(self.mobile('customers',page=1,page_size=1000)['results']),200)
        self.assertEqual(len(self.mobile('customers')),100)

    def test_variant_pages_categories_and_exact_ids(self):
        self.prod.category='Original'
        self.prod.save()
        other=m.Product.objects.create(organization=self.org,name='Zebra perfume',code='ZZ',category='Zebra')
        variant=m.Variant.objects.create(organization=self.org,name='Zebra 50',productId=other,fragranceId=self.fr,formulaId=self.form,bottleSizeId=self.size,concentrationId=self.conc,sku='ZZ50',sellingPrice=300)
        m.Stock.objects.create(organization=self.org,location=self.br,variant=variant,quantity=7)
        first=self.mobile('products',page=1,page_size=1)
        second=self.mobile('products',page=2,page_size=1)
        self.assertEqual(first['count'],2)
        self.assertEqual(second['results'][0]['id'],variant.pk)
        self.assertEqual(second['results'][0]['available'],7)
        self.assertNotIn('costPrice',second['results'][0])
        self.assertEqual(self.mobile('products',categoriesOnly=1),['Original','Zebra'])
        self.assertEqual(self.mobile('products',page=1,page_size=1,search='ZZ50')['results'][0]['id'],variant.pk)
        self.assertEqual(self.mobile('products',ids=variant.pk)[0]['id'],variant.pk)

    def test_drafts_are_searchable_paginated_and_cashier_scoped(self):
        for i in range(5):
            Draft.objects.create(organization=self.org,cashier=self.user,branch=self.br,label=f'Held {i}',payload={'cart':[{'id':self.v.pk,'qty':1}]})
        Draft.objects.create(organization=self.org,cashier=self.user,branch=self.br2,label='Other branch')
        Draft.objects.create(organization=self.org,cashier=self.user,branch=self.br,label='Cancelled',status='Cancelled')
        first=self.mobile('drafts',page=1,page_size=2)
        self.assertEqual(first['count'],5)
        self.assertEqual(len(first['results']),2)
        self.assertEqual(self.mobile('drafts',page=1,search='Held 0')['count'],1)
        self.assertEqual(len(self.mobile('drafts')),5)
        self.assertEqual(first['results'][0]['payload']['cart'][0]['id'],self.v.pk)

    def test_invoice_pagination_history_and_return_filter(self):
        for i in range(3):
            row=m.Invoice.objects.create(organization=self.org,branch=self.br,salesperson=self.user,invoiceNumber=f'MOBILE-{i}',customerName=f'Customer {i}',date=timezone.localdate(),paymentMethod='Cash',total=100,paid=100)
            if i==0:
                line=m.InvoiceLine.objects.create(organization=self.org,invoice=row,variant=self.v,productName='Returned perfume',sku='RETURNED',qty=1,rate=100,total=100)
                m.SalesReturn.objects.create(organization=self.org,line=line,returnRef='RETURN-MOBILE',date=timezone.localdate(),qty=1,condition='Damaged',reason='Test',refundMethod='Cash',refundAmount=100)
        m.Invoice.objects.create(organization=self.org,branch=self.br2,salesperson=self.user,invoiceNumber='FOREIGN-BRANCH',customerName='Other',date=timezone.localdate(),paymentMethod='Cash')
        first=self.mobile('today',page=1,page_size=1)
        self.assertEqual(first['count'],3)
        self.assertEqual(len(first['results']),1)
        self.assertEqual(self.mobile('today',page=1,returned=1)['count'],1)
        self.assertEqual(self.mobile('today',page=1,search='Returned perfume')['count'],1)
        self.assertEqual(self.mobile('orders',page=1,fromDate=str(timezone.localdate()-timedelta(days=1)))['count'],3)
        self.assertIsInstance(self.mobile('today'),list)
        self.assertEqual(self.mobile('receipt/'+first['results'][0]['id'])['id'],first['results'][0]['id'])

    def test_perfume_pages_and_exact_cart_ids_only(self):
        products=[m.Product.objects.create(organization=self.org,name=f'Blend {i}',code=f'BLEND{i}',directBlend=True,status='active') for i in range(5)]
        m.Product.objects.create(organization=self.other,name='Foreign',code='FOREIGN',directBlend=True,status='active')
        def get(**params):
            r=self.api.get('/api/v1/perfume-products/', {'branchId':self.br.pk,**params})
            self.assertEqual(r.status_code,200,r.data)
            return r.data
        with patch('apps.erp.direct_views.product_data',side_effect=lambda product,*args:{'id':product.pk,'name':product.name}) as serializer:
            data=get(page=1,page_size=2,status='active')
            self.assertEqual(data['count'],5)
            self.assertEqual(serializer.call_count,2)
            exact=get(ids=','.join([products[-1].pk,products[0].pk]),limit=101)
            self.assertEqual({r['id'] for r in exact},{products[-1].pk,products[0].pk})

    def test_promotions_filter_before_pagination(self):
        for i in range(3):
            Offer.objects.create(organization=self.org,name=f'Coupon {i}',code=f'CP{i}',offer_type='FIXED_DISCOUNT',discount_amount=50,requires_coupon=True,automatic=False,repeatable=False,redemption_limit=1)
        Offer.objects.create(organization=self.org,name='Regular offer',code='REG',offer_type='FIXED_DISCOUNT',discount_amount=30)
        def get(**params):
            r=self.api.get('/api/v1/offers/',{'branchId':self.br.pk,**params})
            self.assertEqual(r.status_code,200,r.data)
            return r.data
        page=get(page=1,page_size=1,kind='coupons')
        self.assertEqual(page['count'],3)
        self.assertEqual(len(page['results']),1)
        self.assertEqual(get(page=1,kind='coupons',search='CP2')['count'],1)
        self.assertEqual(get(page=1,kind='offers')['count'],1)
        self.assertIsInstance(get(),list)

    def test_stock_default_page_skips_unrequested_formulas(self):
        for i in range(5):
            m.Product.objects.create(organization=self.org,name=f'Blend {i}',code=f'BLEND{i}',directBlend=True,status='active')
        with patch('apps.pos.stock_catalogue.producible_stock',return_value=1) as calc:
            page=self.mobile('stock',kind='formulated',offset=2,limit=2)
            self.assertEqual(len(page['results']),2)
            self.assertTrue(page['hasMore'])
            self.assertEqual(calc.call_count,3)
