from decimal import Decimal
from django.test import TestCase
from apps.erp import models as m
from tests import test_direct_perfume as fixtures


class FragranceAutofillTests(TestCase):
    def setUp(self):
        fixtures.DirectPerfumeTests.setUp(self)
        for material in self.ingredients:
            material.currentCost = Decimal('.01')
            material.save()
        self.rose = m.Fragrance.objects.create(
            organization=self.org, name='Rose', code='ROSE',
            perfumeOilId=self.ingredients[0],
            pricesByType={'EDP': {self.bottle.pk: '799'}})
        self.oud = m.Fragrance.objects.create(
            organization=self.org, name='Oud', code='OUD',
            perfumeOilId=self.ingredients[1],
            pricesByType={'EDP': {self.bottle.pk: '999'}})
        self.payload = {
            'fragranceId': self.rose.pk,
            'bottleSizeId': self.bottle.pk,
            'fragranceType': 'EDP',
            'pricingMode': 'auto',
            'recipe': [
                {'materialId': self.ingredients[0].pk, 'fragranceId': self.rose.pk, 'percentage': '20'},
                {'materialId': self.ingredients[2].pk, 'percentage': '80'},
            ],
        }

    def create(self, **extra):
        response = self.api.post('/api/v1/perfume-products/', {**self.payload, **extra}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def test_server_generates_name_and_persists_formula_number(self):
        quote = self.api.post('/api/v1/perfume-pricing/', self.payload, format='json')
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual(quote.data['suggestedName'], 'Rose · EDP · 100 ml')
        before = list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity'))
        product = self.create(name='Client cannot set this name', formulaNo='  001-A  ',
                              pricingToken=quote.data['pricingToken'])
        self.assertEqual(product['name'], quote.data['suggestedName'])
        self.assertEqual(product['formulaNo'], '001-A')
        self.assertEqual(product['fragranceId'], self.rose.pk)
        self.assertEqual(product['sellingPrice'], 799)
        self.assertEqual(list(m.Stock.objects.order_by('pk').values_list('pk', 'quantity')), before)
        self.assertEqual(m.Product.objects.get(pk=product['id']).formulaNo, '001-A')
        response = self.api.get(f"/api/v1/perfume-products/{product['id']}/")
        self.assertEqual(response.data['formulaNo'], '001-A')
        self.assertEqual(self.api.get(f"/api/v1/products/{product['id']}/").data['formulaNo'], '001-A')

    def test_edit_preserves_formula_reference_when_omitted(self):
        product = self.create(formulaNo='X-12')
        response = self.api.patch(f"/api/v1/perfume-products/{product['id']}/",
                                  {**self.payload, 'recipeRevision': 1, 'name': 'Renamed'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['formulaNo'], 'X-12')
        self.assertEqual(response.data['name'], 'Rose · EDP · 100 ml')

    def test_blend_name_and_price(self):
        product = self.create(recipe=[
            {'materialId': self.ingredients[0].pk, 'fragranceId': self.rose.pk, 'percentage': '8'},
            {'materialId': self.ingredients[1].pk, 'fragranceId': self.oud.pk, 'percentage': '12'},
            {'materialId': self.ingredients[2].pk, 'percentage': '80'},
        ])
        self.assertEqual(product['name'], 'Rose + Oud · EDP · 100 ml')
        self.assertEqual(product['sellingPrice'], 999)

    def test_duplicate_names_receive_unique_suffix_and_formula_can_be_shared(self):
        first = self.create(formulaNo='F-1')
        second = self.create(formulaNo='F-1')
        self.assertEqual(first['name'], 'Rose · EDP · 100 ml')
        self.assertEqual(second['name'], 'Rose · EDP · 100 ml (2)')
        self.assertEqual(second['formulaNo'], 'F-1')

    def test_invalid_formula_and_primary_fragrance_rejected(self):
        for extra in [{'formulaNo': 'x'*61}, {'formulaNo': {'invalid': True}}, {'fragranceId': self.oud.pk}]:
            result = self.api.post('/api/v1/perfume-products/', {**self.payload, **extra}, format='json')
            self.assertEqual(result.status_code, 400, result.data)
        self.assertFalse(m.Product.objects.exists())

    def test_workspace_includes_search_metadata_of_active_profiles(self):
        self.oud.status = 'inactive'
        self.oud.save()
        data = self.api.get('/api/v1/perfume-workspace/').data
        self.assertEqual(len(data['fragrances']), 1)
        self.assertEqual(data['fragrances'][0]['code'], 'ROSE')
        self.assertEqual(data['fragrances'][0]['oilName'], self.ingredients[0].name)
        self.assertEqual(data['fragrances'][0]['pricesByType']['EDP'][self.bottle.pk], '799')

    def test_formula_number_is_searchable_in_catalogue_summary(self):
        product = self.create(formulaNo='SECRET-001')
        response = self.api.get('/api/v1/perfume-products/', {'catalogueSummary': '1', 'search': 'SECRET-001'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['id'], product['id'])
        self.assertEqual(response.data[0]['formulaNo'], 'SECRET-001')

    def test_generic_product_api_cannot_rename_generated_product(self):
        product = self.create()
        result = self.api.patch(f"/api/v1/products/{product['id']}/", {'name': 'Manual name'}, format='json')
        self.assertEqual(result.status_code, 400, result.data)
        self.assertEqual(m.Product.objects.get(pk=product['id']).name, product['name'])

    def test_single_fragrance_autofill_uses_master_recipe_and_packaging(self):
        self.bottle.volumeMl = Decimal('50')
        self.bottle.save()
        self.rose.pricesByType = {'PARFUM': {self.bottle.pk: '999'}}
        self.rose.save()
        payload = {'fragranceId': self.rose.pk, 'bottleSizeId': self.bottle.pk,
                   'fragranceType': 'PARFUM', 'formulaNo': '00042'}
        quote = self.api.post('/api/v1/perfume-pricing/', payload, format='json')
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual(quote.data['suggestedName'], 'Rose · PARFUM · 50 ml')
        self.assertEqual(quote.data['fillVolumeMl'], 50)
        self.assertEqual(quote.data['oilPercentage'], 40)
        self.assertEqual(quote.data['totalPercentage'], 100)
        self.assertEqual([r['quantity'] for r in quote.data['recipe']], [20, 30])
        self.assertEqual(len(quote.data['packaging']), 4)
        response = self.api.post('/api/v1/perfume-products/',
                                 {**payload, 'pricingToken': quote.data['pricingToken'], 'name': 'ignored'}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        saved = m.Product.objects.get(pk=response.data['id'])
        self.assertEqual(saved.formulaNo, '00042')
        self.assertEqual(saved.name, quote.data['suggestedName'])
        self.assertEqual(saved.sellingPrice, Decimal('999'))
        self.assertTrue(saved.fragranceFirst)
        self.assertEqual([r['percentage'] for r in saved.recipe], ['40', '60'])
        self.assertEqual([r['materialId'] for r in saved.recipe], [self.ingredients[0].pk, self.ingredients[2].pk])

    def test_autofill_refuses_invalid_solvent_or_unconfigured_price(self):
        payload = {k: v for k, v in self.payload.items() if k != 'recipe'}
        for extra in [{'solventId': self.ingredients[1].pk}, {'fragranceType': 'PARFUM'}, {'recipe': []}]:
            for endpoint in ('/api/v1/perfume-pricing/', '/api/v1/perfume-products/'):
                response = self.api.post(endpoint, {**payload, **extra}, format='json')
                self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(m.Product.objects.exists())

    def test_auto_default_solvent_is_current_active_alcohol(self):
        alcohol = m.Material.objects.create(organization=self.org, name='Perfumery Alcohol',
                                          code='ALC', category='Solvent', unit='ml')
        payload = {k: v for k,v in self.payload.items() if k != 'recipe'}
        response = self.api.post('/api/v1/perfume-pricing/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['recipe'][1]['materialId'], alcohol.pk)
        alcohol.status = 'inactive'
        alcohol.save()
        response = self.api.post('/api/v1/perfume-pricing/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['recipe'][1]['materialId'], self.ingredients[2].pk)

    def test_shared_solvent_used_for_single_and_mixed_fragrances(self):
        solvent = self.ingredients[2]
        workspace = self.api.get('/api/v1/perfume-workspace/').data
        self.assertEqual(workspace['sharedSolventId'], solvent.pk)
        self.assertEqual(workspace['sharedSolventError'], '')
        single = {k: v for k, v in self.payload.items() if k != 'recipe'}
        single.update(useSharedSolvent=True, solventId=solvent.pk)
        mix = {**single, 'recipe': [
            {'materialId': self.ingredients[0].pk, 'fragranceId': self.rose.pk, 'percentage': '8'},
            {'materialId': self.ingredients[1].pk, 'fragranceId': self.oud.pk, 'percentage': '12'},
            {'materialId': solvent.pk, 'percentage': '80'},
        ]}
        for index, payload in enumerate((single, mix)):
            quote = self.api.post('/api/v1/perfume-pricing/', payload, format='json')
            self.assertEqual(quote.status_code, 200, quote.data)
            self.assertEqual(quote.data['recipe'][-1]['materialId'], solvent.pk)
            self.assertEqual(quote.data['recipe'][-1]['quantity'], 80)
            saved = self.api.post('/api/v1/perfume-products/',
                                  {**payload, 'pricingToken': quote.data['pricingToken']}, format='json')
            self.assertEqual(saved.status_code, 201, saved.data)
            self.assertEqual(m.Product.objects.get(pk=saved.data['id']).recipe[-1]['materialId'], solvent.pk)
            checkout = self.api.post('/api/v1/sales/pos/checkout/', {
                'branchId': self.br.pk, 'checkoutKey': f'shared-solvent-{index}',
                'cart': [{'productId': saved.data['id'], 'qty': 1,
                          'recipeRevision': saved.data['recipeRevision'],
                          'pricingToken': saved.data['pricingToken']}],
                'paymentMethod': 'Cash', 'tendered': 1000,
            }, format='json')
            self.assertEqual(checkout.status_code, 201, checkout.data)
        balances = [m.Stock.objects.get(location=self.br, material=r).quantity for r in self.ingredients]
        self.assertEqual(balances, [972, 988, 840])

    def test_shared_solvent_rejects_missing_ambiguous_and_changed_configuration(self):
        solvent = self.ingredients[2]
        payload = {k: v for k, v in self.payload.items() if k != 'recipe'}
        payload.update(useSharedSolvent=True, solventId=solvent.pk)

        def rejected(body, solvent_error=True):
            for endpoint in ('/api/v1/perfume-pricing/', '/api/v1/perfume-products/'):
                res = self.api.post(endpoint, body, format='json')
                self.assertEqual(res.status_code, 400, res.data)
                if solvent_error:
                    self.assertIn('solventId', res.data)

        replacement = m.Material.objects.create(organization=self.org, name='Other solvent',
                                                code='OTHER-S', category='Solvent', unit='ml')
        workspace = self.api.get('/api/v1/perfume-workspace/').data
        self.assertIsNone(workspace['sharedSolventId'])
        self.assertIn('Multiple', workspace['sharedSolventError'])
        rejected(payload)

        solvent.status = 'inactive'
        solvent.save()
        workspace = self.api.get('/api/v1/perfume-workspace/').data
        self.assertEqual(workspace['sharedSolventId'], replacement.pk)
        rejected(payload)
        rejected({**payload, 'solventId': replacement.pk, 'recipe': self.payload['recipe']}, solvent_error=False)
        replacement.status = 'inactive'
        replacement.save()
        self.assertIsNone(self.api.get('/api/v1/perfume-workspace/').data['sharedSolventId'])
        rejected(payload)
        self.assertFalse(m.Product.objects.exists())

    def test_shared_solvent_ignores_other_organizations_and_inactive_solvents(self):
        from apps.accounts.models import Organization
        foreign = Organization.objects.create(name='Another perfume shop')
        m.Material.objects.create(organization=foreign, name='Foreign solvent',
                                  code='S', category='Solvent', unit='ml')
        m.Material.objects.create(organization=self.org, name='Inactive solvent',
                                  code='OLD-S', category='Solvent', unit='ml', status='inactive')
        workspace = self.api.get('/api/v1/perfume-workspace/').data
        self.assertEqual(workspace['sharedSolventId'], self.ingredients[2].pk)

    def test_shared_solvent_retains_eda_ratio_automatically(self):
        self.bottle.volumeMl = Decimal('50')
        self.bottle.save()
        self.rose.pricesByType = {'EDA': {self.bottle.pk: '799'}}
        self.rose.save()
        payload = {'fragranceId': self.rose.pk, 'bottleSizeId': self.bottle.pk,
                   'fragranceType': 'EDA', 'useSharedSolvent': True}
        quote = self.api.post('/api/v1/perfume-pricing/', payload, format='json')
        self.assertEqual(quote.status_code, 200, quote.data)
        self.assertEqual([r['quantity'] for r in quote.data['recipe']], [25, 25])
        self.assertEqual(quote.data['recipe'][1]['materialId'], self.ingredients[2].pk)
