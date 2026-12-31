from decimal import Decimal
from django.test import TestCase
from apps.erp import models as m
from tests.test_fragrance_autofill import FragranceAutofillTests as AutofillFixtures


class EDAFragranceTests(TestCase):
    """EDA is Aroma's fixed 50% concentration; prices are per bottle setup."""

    def setUp(self):
        AutofillFixtures.setUp(self)
        self.bottle.volumeMl = Decimal('50')
        self.bottle.name = '50 ml'
        self.bottle.save()
        self.auto_payload = {
            'fragranceId': self.rose.pk,
            'bottleSizeId': self.bottle.pk,
            'fragranceType': 'EDA',
            'pricingMode': 'auto',
        }

    def configure(self, profile, price):
        # Web admin uses the same endpoint and retains other type prices.
        prices = {**profile.pricesByType, 'EDA': {self.bottle.pk: price}}
        response = self.api.patch(
            f'/api/v1/fragrances/{profile.pk}/',
            {'pricesByType': prices}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        profile.refresh_from_db()
        self.assertEqual(Decimal(profile.pricesByType['EDA'][self.bottle.pk]), Decimal(price))
        self.assertIn('EDP', profile.pricesByType)

    def quote(self, **extra):
        return self.api.post('/api/v1/perfume-pricing/', {**self.auto_payload, **extra}, format='json')

    def test_workspace_exposes_exact_50_percent_and_configured_eda_prices(self):
        self.configure(self.rose, '1099')
        res = self.api.get('/api/v1/perfume-workspace/')
        self.assertEqual(res.status_code, 200)
        types = {t['code']: t for t in res.data['fragranceTypes']}
        self.assertEqual(len(types), 6)
        self.assertEqual((types['EDA']['minOil'], types['EDA']['maxOil']), (50, 50))
        self.assertEqual(types['EDA']['name'], 'EDA (Aroma Special)')
        self.assertEqual((types['PARFUM']['minOil'], types['EDP']['minOil']), (40, 20))
        profile = next(f for f in res.data['fragrances'] if f['id'] == self.rose.pk)
        self.assertEqual(profile['pricesByType']['EDA'][self.bottle.pk], '1099')
        self.assertIn('EDA', dict(m.Product._meta.get_field('fragranceType').choices))

    def test_single_fragrance_eda_autofill_save_and_stock_deduction(self):
        self.configure(self.rose, '1099')
        quote = self.quote()
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual(quote.data['suggestedName'], 'Rose · EDA · 50 ml')
        self.assertEqual(quote.data['oilPercentage'], 50)
        self.assertEqual(quote.data['totalPercentage'], 100)
        self.assertEqual([r['quantity'] for r in quote.data['recipe']], [25, 25])
        self.assertEqual(quote.data['sellingPrice'], 1099)
        before = list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity'))
        res = self.api.post('/api/v1/perfume-products/', {
            **self.auto_payload, 'formulaNo': '00067', 'pricingToken': quote.data['pricingToken'],
        }, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['formulaNo'], '00067')
        self.assertEqual(list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity')), before)
        product = m.Product.objects.get(pk=res.data['id'])
        self.assertEqual(product.fragranceType, 'EDA')
        self.assertEqual([r['percentage'] for r in product.recipe], ['50', '50'])
        cart = [{'productId': product.pk, 'qty': 1,
                 'recipeRevision': res.data['recipeRevision'], 'pricingToken': res.data['pricingToken']}]
        checkout = self.api.post('/api/v1/sales/pos/checkout/', {
            'branchId': self.br.pk, 'cart': cart, 'checkoutKey': 'eda-test-sale',
            'paymentMethod': 'Cash', 'tendered': 1099,
        }, format='json')
        self.assertEqual(checkout.status_code, 201, checkout.data)
        balances = [m.Stock.objects.get(location=self.br, material=r).quantity for r in self.ingredients]
        self.assertEqual(balances, [975, 1000, 975])

    def test_custom_blend_eda_requires_combined_50_percent(self):
        self.configure(self.rose, '1099')
        self.configure(self.oud, '1299')
        rows = [
            {'fragranceId': self.rose.pk, 'materialId': self.ingredients[0].pk, 'percentage': '30'},
            {'fragranceId': self.oud.pk, 'materialId': self.ingredients[1].pk, 'percentage': '20'},
            {'materialId': self.ingredients[2].pk, 'percentage': '50'},
        ]
        quote = self.quote(recipe=rows)
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual([r['quantity'] for r in quote.data['recipe']], [15, 10, 25])
        self.assertEqual(quote.data['sellingPrice'], 1299)
        self.assertEqual(quote.data['oilPercentage'], 50)
        res = self.api.post('/api/v1/perfume-products/', {
            **self.auto_payload, 'recipe': rows, 'pricingToken': quote.data['pricingToken'],
        }, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['name'], 'Rose + Oud · EDA · 50 ml')
        rows[1]['percentage'] = '19'
        rows[2]['percentage'] = '51'
        bad = self.quote(recipe=rows)
        self.assertEqual(bad.status_code, 400, bad.data)
        self.assertIn('exactly 50%', str(bad.data))

    def test_eda_without_configured_price_rejected_and_no_product_created(self):
        response = self.quote()
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('no price', str(response.data))
        res = self.api.post('/api/v1/perfume-products/', self.auto_payload, format='json')
        self.assertEqual(res.status_code, 400, res.data)
        self.assertFalse(m.Product.objects.exists())

    def test_mobile_and_web_bulk_use_same_single_fragrance_endpoints(self):
        """Every priced size/type combination can use the same automatic recipe API."""
        other = m.BottleSize.objects.create(
            organization=self.org, name='30 ml', volumeMl=30,
            bottleMaterialRef=self.packaging[0], capMaterialRef=self.packaging[1],
            pumpMaterialRef=self.packaging[2], labelMaterialRef=self.packaging[3],
        )
        prices = {'EDA': {self.bottle.pk: '1099', other.pk: '799'},
                  'EDP': {self.bottle.pk: '699', other.pk: '499'}}
        response = self.api.patch(f'/api/v1/fragrances/{self.rose.pk}/',
                                  {'pricesByType': prices}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        stock_before = list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity'))
        for bottle in (self.bottle, other):
            for kind, pct in (('EDA', 50), ('EDP', 20)):
                body = {**self.auto_payload, 'bottleSizeId': bottle.pk,
                        'fragranceType': kind, 'formulaNo': 'AROMA-67',
                        'solventId': self.ingredients[2].pk, 'branchId': self.br.pk}
                quote = self.api.post('/api/v1/perfume-pricing/', body, format='json')
                self.assertEqual(quote.status_code, 200, quote.data)
                self.assertEqual(quote.data['oilPercentage'], pct)
                self.assertEqual(quote.data['totalPercentage'], 100)
                self.assertEqual(quote.data['sellingPrice'], int(prices[kind][bottle.pk]))
                created = self.api.post('/api/v1/perfume-products/',
                    {**body, 'pricingToken': quote.data['pricingToken']}, format='json')
                self.assertEqual(created.status_code, 201, created.data)
                self.assertEqual(created.data['name'], quote.data['suggestedName'])
                self.assertEqual(created.data['formulaNo'], 'AROMA-67')
                self.assertEqual([int(r['percentage']) for r in created.data['recipe']], [pct, 100-pct])
                detail = self.api.get(f"/api/v1/perfume-products/{created.data['id']}/",
                                      {'branchId': self.br.pk})
                self.assertEqual(detail.status_code, 200, detail.data)
                self.assertEqual(detail.data['id'], created.data['id'])
        self.assertEqual(m.Product.objects.count(), 4)
        self.assertEqual(list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity')), stock_before)
