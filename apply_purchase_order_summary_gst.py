from pathlib import Path
import shutil
p=Path(__file__).resolve().parent/'apps/erp/services.py'
s=p.read_text()
marker='def create_po(user,data):'
assert marker in s, 'Unsupported purchase service'
if 'def allocate_po_summary(data):' in s:
    print('Already installed'); raise SystemExit(0)
helper = """def allocate_po_summary(data):
    if not any(k in data for k in ('discountMode','discountValue','gstRate')): return data
    rows=[dict(r) for r in data.get('items',[])]
    if not rows: raise ValidationError('At least one line item is required.')
    amounts=[cash(D(r.get('qty'),True)*D(r.get('rate'))) for r in rows]
    subtotal=sum(amounts,ZERO)
    mode=data.get('discountMode','percentage'); value=D(data.get('discountValue',0)); gst=D(data.get('gstRate',0))
    if mode not in ('percentage','fixed') or gst>100 or (mode=='percentage' and value>100): raise ValidationError('Invalid discount or GST rate.')
    discount=cash(subtotal*value/100 if mode=='percentage' else value)
    if discount>subtotal: raise ValidationError('Discount exceeds subtotal.')
    taxable=subtotal-discount; tax=cash(taxable*gst/100)
    def allocate(total,weights):
        denom=sum(weights,ZERO); cumulative=ZERO; previous=ZERO; result=[]
        for w in weights:
            cumulative+=w
            target=cash(total*cumulative/denom) if denom else ZERO
            result.append(target-previous); previous=target
        return result
    discounts=allocate(discount,amounts)
    taxes=allocate(tax,[a-d for a,d in zip(amounts,discounts)])
    for r,d,t in zip(rows,discounts,taxes): r.update(discount=str(d),tax=str(t))
    return dict(data,items=rows)

"""
# Keep original legacy order handling and receipt records.
s=s.replace(marker,helper+marker+'\n    data=allocate_po_summary(data)',1)
# Match monetary rounding for new and legacy order totals.
old='po.subtotal+=qty*rate;po.discountTotal+=disc;po.taxTotal+=tax'
assert old in s, 'Unsupported purchase totals implementation'
s=s.replace(old,'po.subtotal+=cash(qty*rate);po.discountTotal+=disc;po.taxTotal+=tax',1)
s=s.replace('if disc>qty*rate:', 'if disc>cash(qty*rate):',1)
compile(s,str(p),'exec')
shutil.copy2(p,p.with_suffix('.py.before_order_gst'))
p.write_text(s)
print('Purchase order summary GST installed')
