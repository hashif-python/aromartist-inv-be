from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.accounts.access import catalog
from apps.accounts.models import Organization,Permission,Role,UserRoleAssignment
from apps.erp.models import Location
from apps.promotions.models import Offer

class OfferAccessTests(TestCase):
    def setUp(self):
        self.org=Organization.objects.create(name='Promotion shop')
        self.other=Organization.objects.create(name='Other organization')
        self.branch=Location.objects.create(organization=self.org,name='Main',code='MAIN',kind='Branch')
        self.remote=Location.objects.create(organization=self.org,name='Remote',code='REMOTE',kind='Branch')
        self.admin=get_user_model().objects.create_user(username='platform_admin',organization=self.org,is_superuser=True,is_staff=True)
        self.other_admin=get_user_model().objects.create_user(username='other_admin',organization=self.other,is_superuser=True,is_staff=True)
        self.owner=get_user_model().objects.create_user(username='tenant_owner',organization=self.org,role='owner',branch=self.branch)
        self.api=APIClient()
        self.api.force_authenticate(self.owner)
        self.local_offer=self.offer('LOCAL',[self.branch])
        self.remote_offer=self.offer('REMOTE',[self.remote])
        self.global_offer=self.offer('GLOBAL',[])
        self.foreign_offer=Offer.objects.create(organization=self.other,name='Foreign',code='FOREIGN',offer_type='FIXED_DISCOUNT')
    def offer(self,code,branches):
        obj=Offer.objects.create(organization=self.org,name=code,code=code,offer_type='FIXED_DISCOUNT',discount_amount=10,status='active')
        obj.branches.set(branches)
        return obj
    def actor(self,name,permissions,scope='branches'):
        user=get_user_model().objects.create_user(username=name,organization=self.org,role='staff',branch=self.branch)
        role=Role.objects.create(organization=self.org,name=name,permissions=permissions,scope=scope)
        UserRoleAssignment.objects.create(user=user,role=role)
        self.api.force_authenticate(user)
        return user
    def payload(self,code,branches):
        return dict(name=code,code=code,offer_type='FIXED_DISCOUNT',discount_amount=20,status='active',branches=[b.pk for b in branches],products=[])
    def test_catalog_and_role_can_be_created(self):
        codes={'sales.offer.view','sales.offer.create','sales.offer.edit','sales.offer.delete'}
        self.assertTrue(codes.issubset(catalog()))
        self.assertEqual(set(Permission.objects.filter(code__in=codes).values_list('code',flat=True)),codes)
        result=self.api.post('/api/v1/access/roles/',{'name':'Offer manager','permissions':sorted(codes),'scope':'branches'},format='json')
        self.assertEqual(result.status_code,201,result.data)
    def test_superuser_listed_as_protected_admin_only_for_admin(self):
        response=self.api.get('/api/v1/access/users/')
        self.assertEqual(response.status_code,200,response.data)
        rows={u['id']:u for u in response.data}
        account=rows[self.admin.pk]
        self.assertEqual(account['accountType'],'Admin')
        self.assertTrue(account['is_superuser']);self.assertTrue(account['is_admin']);self.assertFalse(account['canEdit'])
        self.assertNotIn(self.other_admin.pk,rows)
        self.assertEqual(self.api.patch(f'/api/v1/access/users/{self.admin.pk}/',{'is_active':False},format='json').status_code,403)
        self.admin.refresh_from_db();self.assertTrue(self.admin.is_active and self.admin.is_superuser)
        self.assertEqual(self.api.post('/api/v1/access/users/',{'username':'forbidden','is_superuser':True},format='json').status_code,403)
        self.actor('limited-user-manager',['access.users.manage'],'organization')
        response=self.api.get('/api/v1/access/users/')
        self.assertEqual(response.status_code,200,response.data)
        self.assertNotIn(self.admin.pk,{u['id'] for u in response.data})
    def test_view_only_manager_and_checkout_access_are_distinct(self):
        self.actor('offer-reader',['sales.offer.view'],'organization')
        self.assertEqual(self.api.get('/api/v1/offers/').status_code,200)
        self.assertEqual(self.api.post('/api/v1/offers/',self.payload('NEW',[self.branch]),format='json').status_code,403)
        self.assertEqual(self.api.patch(f'/api/v1/offers/{self.local_offer.pk}/',{'name':'Not allowed'},format='json').status_code,403)
        self.assertEqual(self.api.delete(f'/api/v1/offers/{self.local_offer.pk}/').status_code,403)
        self.actor('pos-checkout',['sales.invoice.checkout'])
        self.assertEqual(self.api.get('/api/v1/offers/').status_code,403)
        # Checkout promotion preview remains available without management permissions.
        preview=self.api.post('/api/v1/pos/offers/preview/',{'branchId':self.branch.pk,'cart':[]},format='json')
        self.assertEqual(preview.status_code,200,preview.data)
    def test_branch_manager_cannot_change_global_other_branch_or_other_tenant(self):
        self.actor('branch-offer-manager',['sales.offer.view','sales.offer.create','sales.offer.edit','sales.offer.delete'])
        rows=self.api.get('/api/v1/offers/')
        self.assertEqual(rows.status_code,200,rows.data)
        by_code={o['code']:o for o in rows.data}
        self.assertEqual(set(by_code),{'LOCAL','GLOBAL'})
        self.assertTrue(by_code['LOCAL']['canEdit']);self.assertFalse(by_code['GLOBAL']['canEdit'])
        options=self.api.get('/api/v1/offers/options/',{'action':'create'})
        self.assertEqual(options.status_code,200,options.data)
        self.assertFalse(options.data['allBranchesAllowed'])
        self.assertEqual({b['id'] for b in options.data['branches']},{self.branch.pk})
        self.assertEqual(self.api.post('/api/v1/offers/',self.payload('NO-BRANCH',[]),format='json').status_code,403)
        self.assertEqual(self.api.post('/api/v1/offers/',self.payload('REMOTE-ONLY',[self.remote]),format='json').status_code,403)
        created=self.api.post('/api/v1/offers/',self.payload('SCOPED',[self.branch]),format='json')
        self.assertEqual(created.status_code,201,created.data)
        url='/api/v1/offers/'+created.data['id']+'/'
        self.assertEqual(self.api.patch(url,{'branches':[]},format='json').status_code,403)
        self.assertEqual(self.api.patch(f'/api/v1/offers/{self.global_offer.pk}/',{'name':'No'},format='json').status_code,403)
        self.assertEqual(self.api.get(f'/api/v1/offers/{self.remote_offer.pk}/').status_code,404)
        self.assertEqual(self.api.delete(f'/api/v1/offers/{self.foreign_offer.pk}/').status_code,404)
        edited=self.api.patch(url,{'name':'Updated'},format='json');self.assertEqual(edited.status_code,200,edited.data)
        self.assertEqual(self.api.delete(url).status_code,204)
