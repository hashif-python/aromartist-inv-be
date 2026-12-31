"""Regression coverage for invoice snapshots and the existing print/PDF APIs."""
from io import BytesIO
from decimal import Decimal
from django.test import TestCase
from apps.erp import models as m
from tests import test_workflows as workflows
from tests import test_pos_mobile as mobile_tests


class InvoiceCustomerCheckout(TestCase):
    setUp=workflows.Workflows.setUp
    post=workflows.Workflows.post
    get=workflows.Workflows.get
    balance=workflows.Workflows.balance

    def checkout(self,**kwargs):
        return self.post('sales/pos/checkout/',{'branchId':self.br.pk,'cart':[{'id':self.v.pk,'qty':1}],'paymentMethod':'Cash',**kwargs})['invoice']

    def test_walk_in_name_and_phone_snapshot_and_pdf(self):
        inv=self.checkout(customerId='cust-walkin',customerName='Receipt Guest',customerMobile='9876543210',checkoutKey='invoice-contact-test')
        self.assertEqual(inv['customerName'],'Receipt Guest')
        self.assertEqual(inv['customerMobile'],'9876543210')
        stored=m.Invoice.objects.get(pk=inv['id'])
        self.assertIsNone(stored.customer_id)
        self.assertEqual(m.Customer.objects.filter(organization=self.org).count(),0)
        self.assertEqual(stored.total,Decimal('599'))
        detail=self.get('sales/invoices/'+inv['id']+'/')
        self.assertEqual((detail['customerName'],detail['customerMobile']),('Receipt Guest','9876543210'))
        pdf=self.api.get('/api/v1/sales/invoices/'+inv['id']+'/whatsapp/pdf/')
        self.assertEqual(pdf.status_code,200)
        self.assertTrue(pdf.content.startswith(b'%PDF-'))
        try:
            from pypdf import PdfReader
        except ImportError:
            return
        text='\n'.join(p.extract_text() for p in PdfReader(BytesIO(pdf.content)).pages)
        self.assertIn('Customer name: Receipt Guest',text)
        self.assertIn('Customer phone: 9876543210',text)

    def test_legacy_phone_only_checkout_keeps_entered_phone(self):
        inv=self.checkout(customerMobile='9876543210')
        self.assertEqual((inv['customerName'],inv['customerMobile']),('Walk-in Customer','9876543210'))

    def test_registered_record_is_not_edited_by_checkout_or_future_master_edits(self):
        customer=m.Customer.objects.create(organization=self.org,name='Registered Customer',mobile='9876543210')
        inv=self.checkout(customerId=customer.pk,customerName='Other name',customerMobile='1234567890')
        self.assertEqual((inv['customerName'],inv['customerMobile']),('Registered Customer','9876543210'))
        customer.name='Later name';customer.mobile='9876543211';customer.save()
        stored=m.Invoice.objects.get(pk=inv['id'])
        self.assertEqual((stored.customerName,stored.customerMobile),('Registered Customer','9876543210'))

    def test_no_contact_is_required_and_invalid_phone_does_not_post(self):
        inv=self.checkout()
        self.assertEqual((inv['customerName'],inv['customerMobile']),('Walk-in Customer',''))
        before=self.balance(self.v,self.br)
        self.post('sales/pos/checkout/',{'branchId':self.br.pk,'cart':[{'id':self.v.pk,'qty':1}],'paymentMethod':'Cash','customerMobile':'invalid'},400)
        self.assertEqual(self.balance(self.v,self.br),before)

    def test_reusing_new_checkout_key_with_different_name_is_rejected(self):
        payload={'customerName':'First name','customerMobile':'9876543210','checkoutKey':'contact-name-fingerprint'}
        inv=self.checkout(**payload)
        repeated=self.checkout(**payload)
        self.assertEqual(inv['id'],repeated['id'])
        self.post('sales/pos/checkout/',{'branchId':self.br.pk,'cart':[{'id':self.v.pk,'qty':1}],'paymentMethod':'Cash',**payload,'customerName':'Different name'},400)
        self.assertEqual(m.Invoice.objects.filter(organization=self.org).count(),1)

    def test_correct_old_invoice_contact_without_changing_amounts(self):
        inv=self.checkout()
        update=self.api.patch('/api/v1/sales/invoices/'+inv['id']+'/',{'customerName':'Corrected name','customerMobile':'9876543210'},format='json')
        self.assertEqual(update.status_code,200,update.data)
        stored=m.Invoice.objects.get(pk=inv['id'])
        self.assertEqual((stored.customerName,stored.customerMobile),('Corrected name','9876543210'))
        self.assertEqual(stored.total,Decimal('599'))


class InvoiceCustomerMobile(TestCase):
    setUp=mobile_tests.MobilePOS.setUp
    post=mobile_tests.MobilePOS.post
    mobile=mobile_tests.MobilePOS.mobile
    open=mobile_tests.MobilePOS.open
    checkout=mobile_tests.MobilePOS.checkout

    def test_walk_in_contact_survives_hold_and_posted_receipt(self):
        self.open()
        payload={'cart':[{'id':self.v.pk,'qty':1}],'customerName':'Held Guest','customerMobile':'9876543210','paymentMethod':'Cash','expectedTotal':599}
        draft=self.mobile('drafts',{'payload':payload},201)
        self.assertEqual(draft['payload']['customerName'],'Held Guest')
        self.assertEqual(draft['payload']['customerMobile'],'9876543210')
        inv=self.checkout(key='held-contact-checkout',draftId=draft['id'],revision=draft['revision'],**draft['payload'])['invoice']
        self.assertEqual((inv['customerName'],inv['customerMobile']),('Held Guest','9876543210'))
        receipt=self.mobile('receipt/'+inv['id'])
        self.assertEqual((receipt['customerName'],receipt['customerMobile']),('Held Guest','9876543210'))
