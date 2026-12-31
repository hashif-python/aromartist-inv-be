from datetime import date, datetime, timezone as utc
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from apps.accounts.models import Organization
from apps.erp import models as m
from apps.erp.receipt_details import invoice_receipt_details
from apps.erp.whatsapp_service import invoice_pdf


class ReceiptDetailsTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Perfumosol Demonstration')
        self.branch = m.Location.objects.create(organization=self.org, name='Royal branch', code='B1',
            kind='Branch', location='Ground floor Royal Hypermarket', phone='8086325717')
        self.other = m.Location.objects.create(organization=self.org, name='Other branch', code='B2',
            kind='Branch', location='Other shop address', phone='1111111111')
        self.user = get_user_model().objects.create_user(username='receipt_owner',organization=self.org,
            role='owner',branch=self.branch)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.invoice = m.Invoice.objects.create(organization=self.org, branch=self.branch, salesperson=self.user,
            invoiceNumber='', customerName='Test Customer',customerMobile='9999999999',
            date=date(2026,12,31),subtotal=699,discount=100,tax=0,total=599,paid=599,paymentMethod='Cash')
        m.Invoice.objects.filter(pk=self.invoice.pk).update(created_at=datetime(2026,12,31,5,34,tzinfo=utc.utc))
        self.invoice.refresh_from_db()
        m.InvoiceLine.objects.create(organization=self.org,invoice=self.invoice,productName='Classic Brut 30ml',
            sku='TEST-30',qty=1,rate=699,discount=0,total=699)

    def check_header(self, data):
        self.assertEqual(data['receiptBusinessName'],'Aromartist Perfume')
        self.assertEqual(data['branchAddress'],'Ground floor Royal Hypermarket')
        self.assertEqual(data['branchPhone'],'8086325717')
        self.assertEqual(data['receiptDate'],'31-12-2026')
        self.assertEqual(data['receiptTime'],'11:04 AM')
        self.assertEqual(data['orderType'],'Sale')
        self.assertEqual(data['customerMobile'],'9999999999')
        self.assertEqual(Decimal(str(data['total'])),Decimal(599))

    def test_web_and_mobile_receipt_use_same_details(self):
        web=self.client.get(f'/api/v1/sales/invoices/{self.invoice.pk}/')
        self.assertEqual(web.status_code,200,web.data)
        self.check_header(web.data)
        self.assertEqual(Decimal(str(web.data['items'][0]['rate'])),Decimal(699))
        mobile=self.client.get(f'/api/v1/pos/mobile/receipt/{self.invoice.pk}/',{'branchId':self.branch.pk})
        self.assertEqual(mobile.status_code,200,mobile.data)
        self.check_header(mobile.data)
        self.assertEqual(Decimal(str(mobile.data['lines'][0]['rate'])),Decimal(699))
        # No sample branch address is injected into other branches.
        self.invoice.branch=self.other
        self.assertEqual(invoice_receipt_details(self.invoice)['branchAddress'],'Other shop address')
        self.assertEqual(invoice_receipt_details(self.invoice)['branchPhone'],'1111111111')

    def test_whatsapp_pdf_uses_recorded_details_and_totals(self):
        from io import BytesIO
        pdf=invoice_pdf(self.invoice)
        self.assertTrue(pdf.startswith(b'%PDF-'))
        try:
            from pypdf import PdfReader
        except ImportError:
            return  # PDF generation is still tested without the optional text-extraction tool.
        text='\n'.join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
        for detail in ['Aromartist Perfume','Ground floor Royal Hypermarket','8086325717',
                self.invoice.invoiceNumber,'31-12-2026','11:04 AM','Test Customer','9999999999',
                'Order Type: Sale','Payment: Cash','Classic Brut 30ml','699.00','100.00','599.00',
                'Thank you. Visit Again!']:
            self.assertIn(detail,text)

    def test_unknown_shop_does_not_use_aromartist_brand(self):
        self.invoice.organization.name='Different shop'
        self.assertEqual(invoice_receipt_details(self.invoice)['receiptBusinessName'],'Different shop')

    def test_customer_pdf_hides_tax_but_preserves_recorded_tax_and_total(self):
        from io import BytesIO
        self.invoice.tax=Decimal('91.37')
        self.invoice.taxableAmount=Decimal('507.63')
        self.invoice.cgst=Decimal('45.69')
        self.invoice.sgst=Decimal('45.68')
        self.invoice.save()
        pdf=invoice_pdf(self.invoice)
        self.assertTrue(pdf.startswith(b'%PDF-'))
        try:
            from pypdf import PdfReader
        except ImportError:
            return
        text='\n'.join(p.extract_text() for p in PdfReader(BytesIO(pdf)).pages)
        self.assertIn('SALES RECEIPT',text)
        self.assertIn('599.00',text)
        for label in ('Taxable value','GST','TAX INVOICE','91.37','507.63'):
            self.assertNotIn(label,text)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.tax,Decimal('91.37'))
