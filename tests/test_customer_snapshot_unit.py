import unittest
from types import SimpleNamespace
from apps.erp.customer_snapshot import submitted_contact, invoice_contact


class CustomerSnapshotUnitTests(unittest.TestCase):
    def test_walk_in_contact_is_not_discarded(self):
        name, mobile = submitted_contact({'customerName':'  Test Customer  ','customerMobile':' +91 98765 43210 '})
        self.assertEqual(invoice_contact(name,mobile),('Test Customer','+91 98765 43210'))

    def test_phone_only_legacy_sale_and_blank_sale(self):
        self.assertEqual(invoice_contact(*submitted_contact({'customerMobile':'9876543210'})),('Walk-in Customer','9876543210'))
        for data in ({},{'customerName':'','customerMobile':'0000000000'}):
            self.assertEqual(invoice_contact(*submitted_contact(data)),('Walk-in Customer',''))

    def test_selected_customer_is_authoritative(self):
        customer=SimpleNamespace(name='Saved name',mobile='9876543210')
        self.assertEqual(invoice_contact('wrong name','1234567890',customer,True),('Saved name','9876543210'))
        self.assertEqual(invoice_contact('Walk-in name','9876543210',customer),('Walk-in name','9876543210'))
        self.assertEqual(invoice_contact('','9876543210',customer),('Saved name','9876543210'))

    def test_validation_rejects_invalid_contact(self):
        for data in ({'customerName':123},{'customerName':'x'*161},{'customerName':'name\x1btest'},
                     {'customerMobile':'invalid'},{'customerMobile':'123'},{'customerMobile':'1'*41}):
            with self.subTest(data=data),self.assertRaises(ValueError):
                submitted_contact(data)

    def test_unicode_names_remain_exact_in_snapshot(self):
        self.assertEqual(invoice_contact(*submitted_contact({'customerName':'Renée സാറ'})),('Renée സാറ',''))
