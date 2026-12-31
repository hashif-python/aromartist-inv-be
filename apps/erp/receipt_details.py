"""Shared invoice presentation metadata (no changes to posted financial records)."""
from django.utils import timezone


def receipt_business_name(invoice):
    name = (invoice.organization.name or '').strip()
    if not name or name.casefold() in {
        'perfumosol demonstration', 'aromartist', 'aroma artist',
        'aromartist perfume', 'aroma artist perfume',
    }:
        return 'Aromartist Perfume'
    return name


def receipt_time(invoice):
    return timezone.localtime(invoice.created_at).strftime('%I:%M %p') if invoice.created_at else ''


def invoice_receipt_details(invoice):
    return {
        'receiptBusinessName': receipt_business_name(invoice),
        'branchAddress': invoice.branch.location,
        'branchPhone': invoice.branch.phone,
        'receiptDate': invoice.date.strftime('%d-%m-%Y') if invoice.date else '',
        'receiptTime': receipt_time(invoice),
        'orderType': 'Sale',
    }
