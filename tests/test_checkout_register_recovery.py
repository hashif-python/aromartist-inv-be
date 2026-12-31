from datetime import timedelta
from django.utils import timezone
from apps.erp import models as erp
from apps.pos.models import Draft, Register, Sale, Shift
from tests.test_pos_mobile import MobilePOS

# Reuse the existing authenticated cashier, stock and register fixtures without
# inheriting the older tests; each method is a standalone regression.
from django.test import TestCase
class RegisterRecoveryTests(TestCase):
    setUp=MobilePOS.setUp
    mobile=MobilePOS.mobile
    open=MobilePOS.open
    balance=MobilePOS.balance

    def payload(self):
        return {'cart':[{'id':self.v.pk,'qty':1}],'paymentMethod':'Cash','tendered':599,'offerId':'none'}

    def pending_draft(self):
        draft=self.mobile('drafts',{'payload':self.payload()},201)
        return draft,dict(self.payload(),draftId=draft['id'],revision=draft['revision'],checkoutKey='recover-original-key')

    def recovery(self,draft,key='recover-original-key',status=200):
        return self.mobile('checkout-recovery',{'draftId':draft['id'],'checkoutKey':key},status)

    def test_preflight_and_checkout_without_register(self):
        state=self.mobile('register-status')
        self.assertFalse(state['ready'])
        self.assertEqual(state['state'],'open_required')
        self.assertEqual([r['id'] for r in state['registers']],[self.reg.pk])
        draft,request=self.pending_draft()
        error=self.mobile('checkout',request,400)
        self.assertEqual(error['code'],'open_required')
        self.assertEqual(erp.Invoice.objects.count(),0)
        self.assertEqual(self.balance(self.v,self.br),20)
        self.assertEqual(Draft.objects.get(pk=draft['id']).revision,draft['revision'])
        self.open()
        ready=self.mobile('register-status')
        self.assertTrue(ready['ready'])
        self.assertEqual(ready['registerName'],self.reg.name)

    def test_recovery_fences_late_checkout_and_new_revision_posts_once(self):
        draft,request=self.pending_draft()
        self.mobile('checkout',request,400)
        restored=self.recovery(draft)
        self.assertEqual(restored['outcome'],'restored')
        self.assertEqual(restored['draft']['payload'],draft['payload'])
        self.assertEqual(restored['draft']['revision'],draft['revision']+1)
        self.open()
        self.mobile('checkout',request,400) # delayed original request after recovery
        self.assertEqual(erp.Invoice.objects.count(),0)
        new_request={**request,'revision':restored['draft']['revision'],'checkoutKey':'recover-new-key'}
        result=self.mobile('checkout',new_request,201)
        repeat=self.mobile('checkout',new_request,200)
        self.assertEqual(result['invoice']['id'],repeat['invoice']['id'])
        self.assertEqual(Sale.objects.count(),1)
        self.assertEqual(self.balance(self.v,self.br),19)

    def test_posted_checkout_recovery_returns_existing_invoice(self):
        draft,request=self.pending_draft()
        self.open()
        posted=self.mobile('checkout',request,201)
        recovered=self.recovery(draft)
        self.assertEqual(recovered['outcome'],'posted')
        self.assertEqual(recovered['invoice']['id'],posted['invoice']['id'])
        self.assertEqual(recovered['draft']['status'],'Posted')
        self.assertEqual(Sale.objects.count(),1)
        self.assertEqual(self.balance(self.v,self.br),19)
        # A different key on a finalized draft can never unlock it.
        self.recovery(draft,key='another-unposted-key',status=400)

    def test_previous_day_and_pending_settlement_block_checkout(self):
        shift=self.open()
        Shift.objects.filter(pk=shift['id']).update(opened_at=timezone.now()-timedelta(days=1))
        self.assertEqual(self.mobile('register-status')['state'],'settlement_required')
        draft,request=self.pending_draft()
        self.assertEqual(self.mobile('checkout',request,400)['code'],'settlement_required')
        Shift.objects.filter(pk=shift['id']).update(closingRequested=True,opened_at=timezone.now())
        self.assertEqual(self.mobile('register-status')['state'],'approval_pending')
        self.assertEqual(self.mobile('checkout',request,400)['code'],'approval_pending')
        self.assertEqual(erp.Invoice.objects.count(),0)

    def test_other_cashier_and_branch_cannot_recover(self):
        draft,_=self.pending_draft()
        self.api.force_authenticate(self.user)
        self.recovery(draft,status=403)
        self.api.force_authenticate(self.cashier)
        response=self.api.post('/api/v1/pos/mobile/checkout-recovery/',{'branchId':self.br2.pk,'draftId':draft['id'],'checkoutKey':'recover-original-key'},format='json')
        self.assertEqual(response.status_code,403)
        self.assertEqual(Draft.objects.get(pk=draft['id']).revision,draft['revision'])

    def test_register_occupied_by_another_cashier(self):
        Shift.objects.create(organization=self.org,register=self.reg,cashier=self.user,opening=0)
        self.assertEqual(self.mobile('register-status')['state'],'no_register')
        self.mobile('shifts',{'registerId':self.reg.pk,'opening':'0'},400)
        self.assertEqual(Shift.objects.count(),1)

    def test_cashier_open_shift_at_another_branch(self):
        other=Register.objects.create(organization=self.org,branch=self.br2,name='Other till')
        Shift.objects.create(organization=self.org,register=other,cashier=self.cashier,opening=0)
        state=self.mobile('register-status')
        self.assertEqual(state['state'],'other_branch')
        self.assertEqual(state['shiftBranchId'],self.br2.pk)
        self.mobile('shifts',{'registerId':self.reg.pk,'opening':'0'},400)
        self.assertEqual(Shift.objects.count(),1)
