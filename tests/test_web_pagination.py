"""Regression coverage for counted web lists and legacy clients."""
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase
from apps.erp import models as m
from tests import test_workflows as fixtures


class WebPaginationTests(TestCase):
    def setUp(self):
        fixtures.Workflows.setUp(self)

    def get(self, path, **params):
        response = self.api.get('/api/v1/' + path, params)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_customer_pages_search_order_and_isolation(self):
        for i, name in enumerate(['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo']):
            m.Customer.objects.create(organization=self.org, name=name, mobile=f'5550{i}')
        m.Customer.objects.create(organization=self.other, name='Alpha foreign', mobile='55599')
        first = self.get('customers/', page=1, page_size=2, ordering='name')
        second = self.get('customers/', page=2, page_size=2, ordering='name')
        self.assertEqual(first['count'], 5)
        self.assertEqual([r['name'] for r in first['results']], ['Alpha', 'Bravo'])
        self.assertEqual([r['name'] for r in second['results']], ['Charlie', 'Delta'])
        self.assertTrue(first['next'])
        self.assertTrue(second['previous'])
        filtered = self.get('customers/', page=1, page_size=2, search='Echo')
        self.assertEqual(filtered['count'], 1)
        self.assertEqual(filtered['results'][0]['name'], 'Echo')
        self.assertIsInstance(self.get('customers/'), list)
        self.assertEqual(self.api.get('/api/v1/customers/', {'page':1,'ordering':'organization__name'}).status_code, 400)

    def test_material_filters_before_paginating(self):
        category = m.MaterialCategory.objects.create(organization=self.org, name='Filtered')
        sub = m.MaterialSubcategory.objects.create(organization=self.org, name='Chosen subtype', parent=category, unit='ml')
        for i in range(3):
            m.Material.objects.create(organization=self.org, name=f'Filtered item {i}', code=f'FILTER{i}', category=category.name, categoryRef=category, subcategoryRef=sub)
        result = self.get('inventory/raw-materials/', page=1, page_size=2, categoryRef=category.pk, subcategoryRef=sub.pk, search='Chosen subtype', ordering='name')
        self.assertEqual(result['count'], 3)
        self.assertEqual(len(result['results']), 2)
        self.assertEqual(result['results'][0]['name'], 'Filtered item 0')

    def test_product_summary_and_pos_serialize_only_the_page(self):
        for i in range(5):
            m.Product.objects.create(organization=self.org, name=f'Blend {i}', code=f'BLEND{i}', directBlend=True, fillVolumeMl=50, sellingPrice=400)
        m.Product.objects.create(organization=self.other, name='Blend foreign', code='FOREIGN', directBlend=True)
        data = self.get('perfume-products/', catalogueSummary=1, page=2, page_size=2, ordering='name')
        self.assertEqual(data['count'], 5)
        self.assertEqual([r['name'] for r in data['results']], ['Blend 2', 'Blend 3'])
        self.assertEqual(len(self.get('perfume-products/', catalogueSummary=1)), 5)
        with patch('apps.erp.direct_views.product_data', side_effect=lambda product,*args: {'id':product.pk,'name':product.name}) as serializer:
            page = self.get('perfume-products/', page=1, page_size=2, status='active')
            self.assertEqual(serializer.call_count, 2)
            self.assertEqual(page['count'], 5)
            self.assertEqual(len(self.get('perfume-products/', offset=2, limit=2)), 2)

    def test_adjustment_history_search_and_stock_totals(self):
        stock = m.Stock.objects.get(material=self.oil, location=self.wh)
        m.Movement.objects.create(organization=self.org, stock=stock, transaction='STOCK_ADJUSTMENT', reference='IN', delta=30, previousStock=970, newStock=1000, user=self.user)
        m.Movement.objects.create(organization=self.org, stock=stock, transaction='STOCK_ADJUSTMENT', reference='OUT', delta=-5, previousStock=1000, newStock=995, user=self.user)
        stock.quantity = Decimal(995)
        stock.save(update_fields=['quantity'])
        adjustments = self.get('inventory/adjustments/', page=1, page_size=1, search=self.oil.name, ordering='item')
        self.assertEqual(adjustments['count'], 2)
        self.assertEqual(len(adjustments['results']), 1)
        stock_page = self.get('inventory/stock-overview/', page=1, page_size=1, search=self.oil.name, location=self.wh.name)
        self.assertEqual(stock_page['count'], 1)
        row=stock_page['results'][0]
        self.assertEqual(row['incoming'], 30)
        self.assertEqual(row['outgoing'], 5)
        self.assertEqual(row['opening'], 970)
        self.assertIn(self.wh.name, stock_page['facets']['warehouses'])
        self.assertIsInstance(self.get('inventory/stock-overview/'), list)

    def test_pos_loads_only_branch_options_until_mix_editor_opens(self):
        page = self.get('perfume-workspace/', branchesOnly=1)
        self.assertEqual(set(page), {'branches'})
        self.assertIn(self.br.pk, [b['id'] for b in page['branches']])
        full = self.get('perfume-workspace/')
        self.assertEqual(full['branches'], page['branches'])
        self.assertIn('fragrances', full)
        self.assertIn('bottleSizes', full)

    def test_page_size_limit(self):
        m.Customer.objects.bulk_create([
            m.Customer(organization=self.org, name=f'Customer {i}', mobile=f'999{i:04}')
            for i in range(205)
        ])
        data = self.get('customers/', page=1, page_size=999)
        self.assertEqual(data['count'], 205)
        self.assertEqual(len(data['results']), 200)

    def test_supported_sort_columns(self):
        endpoints = {
            'fragrances/': ['code','name','refBrand','status'],
            'inventory/raw-materials/': ['name','subcategoryName'],
            'inventory/movements/': ['date','transaction','reference','item','location','user'],
            'inventory/adjustments/': ['reference','date','item','location','reason','user'],
            'purchases/grn/': ['grnNumber','receiveDate','supplierName','warehouseName','poNumber','status'],
            'purchases/orders/': ['poNumber','orderDate','expectedDate','supplierName','warehouseName','status','grandTotal'],
            'purchases/returns/': ['returnRef','supplierName','linkedRef','date','item','reason'],
            'suppliers/': ['code','name','contact','phone','status'],
            'transfers/': ['transferNo','sourceName','destName','date','status'],
            'sales/invoices/': ['invoiceNumber','date','customerName','branchName','subtotal','discount','total','paymentStatus','salesperson'],
        }
        for path, columns in endpoints.items():
            for column in columns:
                with self.subTest(path=path, column=column):
                    self.assertIn('results', self.get(path, page=1, page_size=2, ordering=column))

    def test_supported_list_endpoints_accept_page(self):
        for path in ['fragrances/', 'inventory/movements/', 'inventory/adjustments/', 'purchases/grn/', 'purchases/orders/', 'purchases/returns/', 'suppliers/', 'transfers/', 'sales/invoices/', 'inventory/low-stock/']:
            with self.subTest(path=path):
                data = self.get(path, page=1, page_size=2)
                self.assertIn('count', data)
                self.assertLessEqual(len(data['results']), 2)
