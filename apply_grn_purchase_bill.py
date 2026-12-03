from pathlib import Path
import shutil
p=Path(__file__).resolve().parent/'apps/erp/views.py'
s=p.read_text()
marker="        data=dict(request.data);sup=svc.owned(m.Supplier,data.get('supplierName'),request.user,'name');data['supplier']=sup.pk"
assert marker in s,'Unsupported BillViewSet source'
if 'GRN_BILL_LINK_V1' not in s:
    new='''        # GRN_BILL_LINK_V1
        data=dict(request.data)
        if data.get('grnId'):
            from apps.accounts.access import scoped_erp
            org=request.user.organization
            receipt=scoped_erp(m.Receipt.objects.filter(organization=org),request.user).select_for_update().filter(pk=data.pop('grnId')).first()
            if receipt is None: raise ValidationError('GRN not found or not accessible.')
            if not receipt.lines.filter(acceptedQty__gt=0).exists(): raise ValidationError('GRN has no accepted materials.')
            order=receipt.order
            ref=f'{order.poNumber} / {receipt.grnNumber}'
            if m.Bill.objects.filter(organization=org,linkedRef=ref).exists(): raise ValidationError('This GRN is already billed.')
            invoice=str(data.get('supplierInvoiceNo') or '').strip()
            if not invoice: raise ValidationError('Supplier invoice number is required.')
            data.update(supplierInvoiceNo=invoice,supplierName=order.supplier.name,linkedRef=ref,paid=0)
            sup=order.supplier
            data['supplier']=sup.pk
        else:
            sup=svc.owned(m.Supplier,data.get('supplierName'),request.user,'name');data['supplier']=sup.pk'''
    s=s.replace(marker,new,1);compile(s,str(p),'exec');shutil.copy2(p,p.with_suffix('.py.before_grn_bill'));p.write_text(s)
print('GRN bill support installed')
