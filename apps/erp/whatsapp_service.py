import base64
"""Tenant-isolated Evolution API integration adapted from Fitque's WhatsApp architecture."""
import base64
import io
import os
import re
from urllib.parse import quote
import requests
from django.utils import timezone
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
from xml.sax.saxutils import escape
from .models import WhatsAppConnection, WhatsAppInvoiceDelivery

def configuration():
    url=os.environ.get('WHATSAPP_API_BASE_URL','').strip().rstrip('/')
    key=os.environ.get('WHATSAPP_API_KEY','').strip()
    if not url.startswith('https://') or not key:
        raise ValueError('Configure WHATSAPP_API_BASE_URL (HTTPS) and WHATSAPP_API_KEY on the server.')
    return url,key

def request_provider(method,path,**kwargs):
    base,key=configuration()
    try:
        response=requests.request(method,base+path,headers={'apikey':key,'Content-Type':'application/json'},timeout=35,**kwargs)
    except requests.RequestException as exc:
        raise RuntimeError('Unable to reach WhatsApp provider.') from exc
    if not response.ok:
        raise RuntimeError(f'WhatsApp provider returned HTTP {response.status_code}.')
    try:return response.json()
    except ValueError:return {}

def get_connection(org):
    obj,_=WhatsAppConnection.objects.get_or_create(organization=org,defaults={'instance_name':f'perfumosol-{org.pk}'[:100]})
    return obj

def instance_path(obj):return quote(obj.instance_name,safe='')

def state(obj):
    data=request_provider('GET',f'/instance/connectionState/{instance_path(obj)}')
    instance=data.get('instance') or {}
    state=instance.get('state') or data.get('state') or 'close'
    return {'configured':True,'connected':str(state).lower()=='open','state':state,'instance_name':obj.instance_name,'auto_send':obj.auto_send}

def connect(obj):
    name=instance_path(obj)
    try:request_provider('GET',f'/instance/connectionState/{name}')
    except RuntimeError:
        request_provider('POST','/instance/create',json={'instanceName':obj.instance_name,'integration':'WHATSAPP-BAILEYS','qrcode':True})
    info=state(obj)
    if not info['connected']:
        qr=request_provider('GET',f'/instance/connect/{name}')
        value=qr.get('qrcode') or qr.get('qrCode') or qr.get('qr') or qr
        if isinstance(value,dict):value=value.get('base64') or value.get('code')
        info['qr']=value if isinstance(value,str) else None
    return info

def normalize_phone(value):
    digits=re.sub(r'\D','',str(value or ''))
    if len(digits)==10:digits='91'+digits
    if not 10<=len(digits)<=15:raise ValueError('Enter a valid international WhatsApp phone number.')
    return digits

def invoice_pdf(invoice):
    from .receipt_details import invoice_receipt_details
    from .split_payments import breakdown
    details=invoice_receipt_details(invoice)
    from decimal import Decimal
    fmt=lambda value: f'{Decimal(str(value)):.2f}'
    out=io.BytesIO()
    doc=SimpleDocTemplate(out,pagesize=A4,rightMargin=42,leftMargin=42,topMargin=42,bottomMargin=42)
    styles=getSampleStyleSheet()
    normal=styles['Normal']
    def paragraph(value,style=normal):
        return Paragraph(escape(str(value)),style)
    story=[paragraph(details['receiptBusinessName'],styles['Title'])]
    for text in (details['branchAddress'],
                 f"Phone: {details['branchPhone']}" if details['branchPhone'] else '',
                 invoice.branch.name,'TAX INVOICE' if invoice.tax else 'SALES RECEIPT'):
        if text:story.append(paragraph(text))
    story.append(Spacer(1,12))
    for text in [f'Bill No: {invoice.invoiceNumber}',f"Date: {details['receiptDate']}",
                 f"Time: {details['receiptTime']}",f'Payment: {invoice.paymentMethod}',
                 f'Customer: {invoice.customerName or "Walk-in customer"}',f'Phone: {invoice.customerMobile or "-"}',
                 f"Order Type: {details['orderType']}",f'Cashier: {invoice.salesperson.get_full_name() or invoice.salesperson.username}']:
        story.append(paragraph(text))
    if invoice.paymentMethod=='Split':
        for payment in breakdown(invoice):
            story.append(paragraph(f"{payment['method']}: INR {fmt(payment['amount'])}"))
    data=[['Item','Qty','Rate','Amount']]
    for line in invoice.lines.all():
        name=escape(line.productName)
        if line.sku:name+='<br/>'+escape(line.sku)
        if line.discount:name+='<br/>Discount: '+fmt(line.discount)
        data.append([Paragraph(name,normal),str(line.qty),fmt(line.rate),fmt(line.total)])
    data.extend([['','','Sub Total',fmt(invoice.subtotal)],['','','(-) Discount',fmt(invoice.discount)]])
    if invoice.tax:
        data.append(['','','Taxable value',fmt(invoice.taxableAmount or invoice.total-invoice.tax)])
        if invoice.igst:data.append(['','','IGST',fmt(invoice.igst)])
        elif invoice.cgst or invoice.sgst:
            data.extend([['','','CGST',fmt(invoice.cgst)],['','','SGST',fmt(invoice.sgst)]])
        else:data.append(['','','GST recorded',fmt(invoice.tax)])
    data.extend([['','','Grand Total',fmt(invoice.total)],['','','Paid',fmt(invoice.paid)]])
    table=Table(data,colWidths=[238,45,110,111],repeatRows=1,hAlign='LEFT')
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#172B4D')),('TEXTCOLOR',(0,0),(-1,0),colors.white),
        ('ALIGN',(1,0),(-1,-1),'RIGHT'),('BOTTOMPADDING',(0,0),(-1,-1),8),('TOPPADDING',(0,0),(-1,-1),8),
        ('LINEBELOW',(0,0),(-1,-1),.3,colors.lightgrey),('VALIGN',(0,0),(-1,-1),'TOP'),('FONTNAME',(2,-2),(-1,-2),'Helvetica-Bold')]))
    story.extend([Spacer(1,18),table,Spacer(1,20),paragraph('Thank you. Visit Again!'),paragraph('Powered by Perfumosol')])
    doc.build(story)
    return out.getvalue()

def send_invoice(obj,invoice,phone):
    phone=normalize_phone(phone)
    if not state(obj)['connected']:raise ValueError('WhatsApp is not connected.')
    delivery=WhatsAppInvoiceDelivery.objects.create(organization=invoice.organization,invoice=invoice,phone=phone,status='pending')
    try:
        pdf=base64.b64encode(invoice_pdf(invoice)).decode('ascii')
        result=request_provider('POST',f'/message/sendMedia/{instance_path(obj)}',json={'number':phone,'mediatype':'document','mimetype':'application/pdf','media':pdf,'fileName':f'Invoice-{invoice.invoiceNumber}.pdf','caption':f'Aroma Artist | Invoice {invoice.invoiceNumber} | Total INR {invoice.total}. Thank you for shopping with us!'})
        delivery.status='sent';delivery.provider_message_id=str((result.get('key') or {}).get('id') or result.get('id') or '')[:160];delivery.sent_at=timezone.now()
    except Exception as exc:
        delivery.status='failed';delivery.error=str(exc)[:500];delivery.save(update_fields=['status','error','updated_at']);raise
    delivery.save(update_fields=['status','provider_message_id','sent_at','updated_at'])
    return delivery
