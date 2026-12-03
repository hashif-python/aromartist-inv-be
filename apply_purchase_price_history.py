from pathlib import Path
import shutil
p=Path(__file__).resolve().parent/'apps/erp/projections.py'
s=p.read_text()
old="        if mode=='stock': data=reports.stock_rows(u)"
new="""        if mode=='stock':
            receipts=scoped_erp(m.Receipt.objects.filter(organization=u.organization),u)
            lines=m.ReceiptLine.objects.filter(organization=u.organization,receipt__in=receipts,acceptedQty__gt=0).select_related('receipt__order__supplier','receipt__order__warehouse','orderLine__material').order_by('-receipt__receiveDate','-created_at','-pk')
            material_id=request.query_params.get('priceHistory')
            if material_id:
                if not svc.scoped_stocks(u).filter(material_id=material_id).exists():
                    from rest_framework.exceptions import NotFound
                    raise NotFound('Material not found in accessible stock.')
                data=[{'id':l.pk,'date':l.receipt.receiveDate,'reference':l.receipt.grnNumber,'purchaseOrder':l.receipt.order.poNumber,'supplier':l.receipt.order.supplier.name,'warehouse':l.receipt.order.warehouse.name,'quantity':l.acceptedQty,'unit':l.orderLine.material.unit,'unitPrice':l.unitCost} for l in lines.filter(orderLine__material_id=material_id)]
            else:
                data=reports.stock_rows(u)
                latest={}
                for material,price in lines.values_list('orderLine__material_id','unitCost').iterator():
                    latest.setdefault(str(material),price)
                for row in data:
                    if row['itemType']=='Raw Material': row['latestPurchasePrice']=latest.get(str(row['itemId']))"""
if new in s: print('Already installed')
else:
    assert old in s, 'Unsupported projections.py; no changes made'
    s=s.replace(old,new,1)
    compile(s,str(p),'exec')
    shutil.copy2(p,p.with_suffix('.py.before_price_history'))
    p.write_text(s)
    print('Stock price history installed')
