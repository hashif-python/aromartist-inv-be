from django.test import TestCase
from apps.erp import models as m
from tests import test_workflows as fixtures


class MobileStockCatalogueTests(TestCase):
    def setUp(self):
        fixtures.Workflows.setUp(self)
        self.br.warehouse = self.wh
        self.br.save()
        materials = []
        for i, name in enumerate(('Cap', 'Pump', 'Label')):
            item = m.Material.objects.create(organization=self.org, name=name, code=f'STK-{i}', category='Packaging', unit='pcs', packagingType=name)
            m.Stock.objects.create(organization=self.org, location=self.wh, material=item, quantity=5 if i == 0 else 100)
            materials.append(item)
        self.product = m.Product.objects.create(
            organization=self.org, code='BLEND-STK', name='Test formulated perfume', directBlend=True,
            bottleSizeRef=self.size, fillVolumeMl=50, sellingPrice=599, fragranceType='EDP',
            recipe=[{'materialId': self.oil.pk, 'percentage': '20'}, {'materialId': self.sol.pk, 'percentage': '80'}],
            packagingRecipe=[{'materialId': item.pk, 'quantity': '1', 'role': role} for item, role in zip([self.bot, *materials], ['Bottle', 'Cap', 'Pump / atomizer', 'Label'])],
        )
        self.cap = materials[0]

    def get_page(self, kind='formulated', **params):
        r = self.api.get('/api/v1/pos/mobile/stock/', {'branchId': self.br.pk, 'kind': kind, **params})
        self.assertEqual(r.status_code, 200, r.data)
        return r.data

    def test_capacity_uses_ingredient_and_packaging_warehouse(self):
        row = self.get_page()['results'][0]
        self.assertEqual(row['id'], self.product.pk)
        self.assertEqual(row['available'], 5)
        self.assertEqual(row['location'], self.wh.name)
        self.assertNotIn('recipe', row)
        m.Stock.objects.filter(location=self.wh, material=self.cap).update(quantity=0)
        self.assertEqual(self.get_page(availability='available')['results'], [])
        self.assertEqual(self.get_page(availability='out')['results'][0]['available'], 0)

    def test_finished_stock_and_pagination(self):
        page = self.get_page('finished', search=self.v.sku, limit=1)
        self.assertEqual(page['results'][0]['available'], 20)
        self.assertFalse(page['hasMore'])
        self.assertEqual(self.get_page('finished', offset=1)['results'], [])

    def test_foreign_branch_cannot_be_used(self):
        foreign = m.Location.objects.create(organization=self.other, name='Foreign', code='FOREIGN', kind='Branch')
        response = self.api.get('/api/v1/pos/mobile/stock/', {'branchId': foreign.pk, 'kind': 'formulated'})
        self.assertEqual(response.status_code, 403)
