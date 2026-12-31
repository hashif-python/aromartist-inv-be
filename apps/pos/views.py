"""Mobile adapters: ERP remains the sole stock, invoice and accounting authority."""
import hashlib,json,logging
from decimal import Decimal
from datetime import datetime,date
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db import transaction
from django.db.models import Q,Sum,Exists,OuterRef
from django.utils import timezone
from django.contrib.auth import authenticate
from drf_spectacular.utils import extend_schema
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions
from rest_framework.exceptions import APIException,ValidationError,PermissionDenied,AuthenticationFailed
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from apps.accounts.permissions import has
from apps.accounts.access import location_ids,scope
from apps.accounts.scope_context import permission_context
from apps.accounts.serializers import ProfileSerializer
from apps.accounts.models import Organization
from apps.erp import models as e,services as s
from apps.erp.serializers import CustomerSerializer
from apps.erp.receipt_details import invoice_receipt_details
from apps.erp.pagination import CataloguePagination
from . import models as p

logger=logging.getLogger(__name__)
from apps.erp.split_payments import breakdown, payment_totals
METHODS=['Cash','Card','UPI','Bank Transfer']

def require(user,*codes):
    if not has(user,*codes):raise PermissionDenied('Your account does not have permission for this action.')

def branches(user):
    qs=e.Location.objects.filter(organization=user.organization,kind='Branch',status='active')
    key='pos.access' if has(user,'pos.access') else 'sales.invoice.checkout' if has(user,'sales.invoice.checkout') else 'sales.pos'
    token=permission_context.set(key)
    try:return qs if scope(user)=='organization' else qs.filter(pk__in=location_ids(user))
    finally:permission_context.reset(token)

def branch(user,identifier):
    if user.organization.singleLocationMode:identifier=identifier or user.organization.defaultBranch_id
    item=branches(user).filter(pk=identifier).first()
    if not item:raise PermissionDenied('Branch is outside your authorized scope.')
    return item

def invoices(user,b):
    qs=e.Invoice.objects.filter(organization=user.organization,branch=b).select_related('salesperson','branch','organization').prefetch_related('lines')
    return qs if has(user,'pos.orders.branch') else qs.filter(salesperson=user)

def receipt(inv):
    sale=p.Sale.objects.filter(invoice=inv).first()
    tendered=sale.tendered if sale else inv.paid
    # Deliberately excludes formulation/cost snapshots and sensitive customer notes.
    returns=list(e.SalesReturn.objects.filter(line__invoice=inv).values('returnRef','qty','refundAmount','condition','reason','created_at','line__sku'))
    return dict(**invoice_receipt_details(inv),id=inv.pk,invoiceNumber=inv.invoiceNumber,branchId=inv.branch_id,branchName=inv.branch.name,business=inv.organization.name,tendered=tendered,change=max(Decimal("0"),tendered-inv.paid) if inv.paymentMethod=="Cash" else Decimal("0"),customerName=inv.customerName,customerMobile=inv.customerMobile,cashier=inv.salesperson.first_name or inv.salesperson.username,date=inv.date,createdAt=inv.created_at,status=inv.status,paymentMethod=inv.paymentMethod,payments=breakdown(inv),subtotal=inv.subtotal,discount=inv.discount,tax=inv.tax,gstRate=inv.gstRate,taxableAmount=inv.taxableAmount,cgst=inv.cgst,sgst=inv.sgst,igst=inv.igst,total=inv.total,paid=inv.paid,stockPosted=True,returns=returns,lines=[dict(id=l.pk,variantId=l.variant_id or l.product_id,name=l.productName,sku=l.sku,qty=l.qty,rate=l.rate,discount=l.discount,total=l.total,returned=l.returned) for l in inv.lines.all()])

def shift_summary(shift):
    inv=e.Invoice.objects.filter(pos_sale__shift=shift)
    methods=payment_totals(inv)
    cash=methods.get('Cash',s.ZERO)
    noncash=sum(methods.values(),s.ZERO)-cash
    refs=e.SalesReturn.objects.filter(pos_refund__shift=shift,refundMethod='Cash').values_list('returnRef',flat=True)
    refunds=e.LedgerEntry.objects.filter(organization=shift.organization,source='sales_return',reference__in=refs).aggregate(n=Sum('amount'))['n'] or s.ZERO
    ins=shift.movements.filter(kind='In').aggregate(n=Sum('amount'))['n'] or s.ZERO
    outs=shift.movements.filter(kind='Out').aggregate(n=Sum('amount'))['n'] or s.ZERO
    return dict(id=shift.pk,register=shift.register.name,branchId=shift.register.branch_id,openedAt=shift.opened_at,closedAt=shift.closed_at,closingRequested=shift.closingRequested,closedBy=shift.closedBy_id,opening=shift.opening,cashSales=cash,nonCash=noncash,paymentTotals=methods,cashRefunds=refunds,cashIn=ins,cashOut=outs,expected=shift.expected if shift.closed_at else shift.opening+cash-refunds+ins-outs,counted=shift.counted,difference=shift.difference)

def register_status(user, b, lock=False):
    """One authoritative checkout preflight for the cashier's own shift."""
    shifts=p.Shift.objects.filter(organization=user.organization,cashier=user,closed_at=None).select_related('register__branch')
    if lock:
        shifts=shifts.select_for_update()
    shift=shifts.first()
    can_open=has(user,'pos.register.open')
    state='open_required';detail='Open your register shift before checkout.'
    if shift:
        if shift.register.branch_id!=b.pk:
            state='other_branch';detail='Your register is open at '+shift.register.branch.name+'. Settle that session before opening another branch.'
        elif shift.closingRequested:
            state='approval_pending';detail='Register reconciliation is awaiting supervisor approval.'
        elif timezone.localdate(shift.opened_at)!=timezone.localdate():
            state='settlement_required';detail='Settle your previous-day register session before starting today’s sales.'
        elif not shift.register.active:
            state='register_inactive';detail='Your register is inactive. Settle it and open an active register.'
        else:
            state='ready';detail='Register is open for today.'
    registers=[]
    if can_open and not shift:
        occupied=p.Shift.objects.filter(organization=user.organization,closed_at=None).values_list('register_id',flat=True)
        registers=list(p.Register.objects.filter(organization=user.organization,branch=b,active=True).exclude(pk__in=occupied).order_by('name').values('id','name'))
        if not registers:
            state='no_register';detail='No free active register at this branch. Ask a supervisor to configure or settle a register.'
    return dict(ready=state=='ready',state=state,detail=detail,canOpen=can_open,registers=registers,
                businessDate=timezone.localdate(),shiftId=shift.pk if shift else None,
                shiftBranchId=shift.register.branch_id if shift else None,
                registerName=shift.register.name if shift else None),shift


def mobile_page(queryset, request, legacy_limit):
    """Opt-in counted pages without changing legacy arrays or detail responses."""
    if 'page' not in request.query_params:
        return queryset[:legacy_limit], None
    paginator = CataloguePagination()
    return paginator.paginate_queryset(queryset, request), paginator


def page_response(rows, paginator):
    rows = s.json_num(rows)
    return paginator.get_paginated_response(rows) if paginator else Response(rows)


def draft_data(d):
    return dict(id=d.pk,label=d.label,payload=d.payload,revision=d.revision,status=d.status)


@extend_schema(exclude=True)
class Login(APIView):
    permission_classes=[permissions.AllowAny];authentication_classes=[]
    throttle_classes=[ScopedRateThrottle];throttle_scope='login'
    def get_authenticate_header(self,request): return 'Cookie'
    def post(self,request):
        from apps.accounts.cookie_auth import check_origin,revoke_cookie,issue_refresh,session_metadata,set_session_cookies
        check_origin(request)
        if request.headers.get('X-Perfumosol-Client')!='mobile':raise PermissionDenied('Use the mobile sign-in endpoint.')
        user=authenticate(username=request.data.get('username'),password=request.data.get('password'))
        if not user or not user.organization_id:raise AuthenticationFailed('Invalid ERP username or password.')
        require(user,'pos.access','sales.pos','sales.invoice.checkout')
        if not user.is_superuser and not has(user,'*') and not user.employees.filter(organization=user.organization,status='active').exists():raise PermissionDenied('Link this active cashier account to an employee first.')
        revoke_cookie(request)
        token=issue_refresh(user,mobile=True)
        return set_session_cookies(Response(dict(user=ProfileSerializer(user).data,**session_metadata(token))),token,True)

@extend_schema(exclude=True)
class Mobile(APIView):
    def initial(self,request,*args,**kwargs):
        super().initial(request,*args,**kwargs)
        require(request.user,'pos.access','sales.pos','sales.invoice.checkout')
        if not request.user.organization_id:raise PermissionDenied('Organization assignment is required.')
        if not request.user.is_superuser and not has(request.user,'*') and not request.user.employees.filter(organization=request.user.organization,status='active').exists():raise PermissionDenied('An active linked employee is required.')
    @transaction.atomic
    def post(self,request,section,pk=None):
        try:
            Organization.objects.select_for_update().get(pk=request.user.organization_id)
            return self.mutate(request,section,pk)
        except APIException as exc:
            if section == 'checkout':
                # Log the actual DRF validation/permission reason for HTTP 4xx.
                # Do not log request bodies, access tokens, or customer details.
                logger.warning(
                    'Mobile POS checkout rejected: status=%s reason=%s branch=%s checkoutKey=%s userId=%s',
                    exc.status_code, exc.detail, request.data.get('branchId'),
                    request.data.get('checkoutKey'), request.user.pk,
                )
            raise  # Keep DRF's original response/status; never falsely report success.
        except Exception:
            if section == 'checkout':
                logger.exception(
                    'Unexpected mobile POS checkout failure: branch=%s checkoutKey=%s userId=%s',
                    request.data.get('branchId'), request.data.get('checkoutKey'), request.user.pk,
                )
            raise  # Transaction rolls back; status recovery remains authoritative.
    @transaction.atomic
    def patch(self,request,section,pk=None):
        Organization.objects.select_for_update().get(pk=request.user.organization_id)
        return self.mutate(request,section,pk)
    def get(self,request,section,pk=None):
        u=request.user
        if section=='workspace':
            return Response(s.json_num(dict(timezone=settings.TIME_ZONE,businessDate=timezone.localdate(),paymentMethods=METHODS+['Split'],permissions=ProfileSerializer(u).data['permissions'],branches=[dict(id=b.pk,name=b.name,warehouse=b.warehouse_id,warehouseName=b.warehouse.name if b.warehouse else None,salesLocation=b.pk) for b in branches(u).select_related('warehouse')])))
        b=branch(u,request.query_params.get('branchId'))
        search=request.query_params.get('search','').strip()[:120]
        if section=='register-status':
            require(u,'sales.invoice.checkout','sales.pos')
            state,_=register_status(u,b)
            return Response(s.json_num(state))
        if section in ['products','stock']:
            require(u,'pos.stock.view','inventory.stock.view')
            if section == 'stock' and request.query_params.get('kind'):
                from .stock_catalogue import stock_page
                # Respect the selected stock permission scope, not a broader unrelated role.
                key = 'pos.stock.view' if has(u,'pos.stock.view') else 'inventory.stock.view'
                token = permission_context.set(key)
                try:
                    s.enforce_location(u,b)
                    return Response(stock_page(u,b,request.query_params))
                finally:
                    permission_context.reset(token)
            qs=e.Variant.objects.filter(organization=u.organization,status='active',productId__status='active').select_related('productId__fragranceId','bottleSizeId','concentrationId')
            if search:qs=qs.filter(Q(productId__name__icontains=search)|Q(sku__icontains=search)|Q(barcode__icontains=search)|Q(productId__fragranceId__name__icontains=search)|Q(bottleSizeId__name__icontains=search))
            if request.query_params.get('ids'):qs=qs.filter(pk__in=request.query_params['ids'].split(',')[:100])
            if request.query_params.get('category'):qs=qs.filter(productId__category=request.query_params['category'])
            if section=='products' and request.query_params.get('categoriesOnly')=='1':
                return Response(list(qs.exclude(productId__category='').order_by('productId__category').values_list('productId__category',flat=True).distinct()))
            variants,paginator=mobile_page(qs.order_by('productId__name','sku','pk'),request,200)
            variants=list(variants)
            stocks=dict(e.Stock.objects.filter(location=s.stock_location(u,b),variant_id__in=[v.pk for v in variants]).values_list('variant_id','quantity'))
            rows=[dict(id=v.pk,name=v.productId.name,fragrance=v.productId.fragranceId.name if v.productId.fragranceId else '',sku=v.sku,barcode=v.barcode,bottleSize=v.bottleSizeId.name,concentration=v.concentrationId.name,category=v.productId.category,price=v.sellingPrice,available=stocks.get(v.pk,0),location=b.name) for v in variants]
            return page_response(rows,paginator)
        if section in ['orders','today','receipt','status']:
            require(u,'pos.order.view','sales.invoice.view','sales.view')
            qs=invoices(u,b)
            if section=='status':
                inv=qs.filter(checkoutKey=request.query_params.get('key')).first()
                return Response(s.json_num(dict(invoice=receipt(inv) if inv else None)))
            if pk:
                require(u,'pos.receipt.view','sales.invoice.view','sales.view')
                inv=qs.filter(pk=pk).first()
                if not inv:raise PermissionDenied('Invoice is outside your authorized scope.')
                return Response(s.json_num(receipt(inv)))
            if section=='today':qs=qs.filter(created_at__date=timezone.localdate())
            else:
                require(u,'pos.sales_history.view')
                for key,lookup in [('fromDate','date__gte'),('toDate','date__lte')]:
                    if request.query_params.get(key):
                        try:day=date.fromisoformat(request.query_params[key])
                        except ValueError:raise ValidationError('Use YYYY-MM-DD dates.')
                        qs=qs.filter(**{lookup:day})
            if search:qs=qs.filter(Q(invoiceNumber__icontains=search)|Q(customerName__icontains=search)|Q(lines__productName__icontains=search)).distinct()
            if request.query_params.get('returned')=='1':
                qs=qs.filter(Exists(e.SalesReturn.objects.filter(line__invoice_id=OuterRef('pk'))))
            page,paginator=mobile_page(qs.order_by('-created_at','-pk'),request,100)
            return page_response([receipt(i) for i in page],paginator)
        if section=='dashboard':
            require(u,'pos.dashboard.view')
            scope=invoices(u,b)
            qs=scope.filter(date=timezone.localdate())
            from apps.erp.collection_reports import collection_summary
            collections=collection_summary(qs,scope,timezone.localdate(),timezone.localdate())
            methods=collections['paymentTotals']
            return Response(s.json_num(dict(collections=collections,scope='branch' if has(u,'pos.orders.branch') else 'cashier',businessDate=timezone.localdate(),timezone=settings.TIME_ZONE,sales=qs.aggregate(n=Sum('total'))['n'] or 0,orders=qs.count(),cash=methods.get('Cash',s.ZERO),other=sum(methods.values(),s.ZERO)-methods.get('Cash',s.ZERO),paymentTotals=methods,drafts=p.Draft.objects.filter(cashier=u,branch=b,status='Draft').count(),returns=collections['refunds'],recent=[receipt(i) for i in qs.order_by('-created_at')[:5]])))
        if section=='customers':
            require(u,'sales.customer.view','customers.quick_add','customers.manage')
            qs=e.Customer.objects.filter(organization=u.organization)
            if search:qs=qs.filter(Q(name__icontains=search)|Q(mobile__icontains=search))
            page,paginator=mobile_page(qs.order_by('name','pk').values('id','name','mobile','email','address'),request,100)
            return page_response(list(page),paginator)
        if section=='drafts':
            require(u,'pos.order.edit_draft')
            rows=p.Draft.objects.filter(organization=u.organization,cashier=u,branch=b,status='Draft')
            if search and 'page' in request.query_params:rows=rows.filter(label__icontains=search)
            page,paginator=mobile_page(rows.order_by('-updated_at','-pk'),request,100)
            return page_response([draft_data(d) for d in page],paginator)
        if section in ['registers','shifts']:
            require(u,'pos.register.open','pos.register.close')
            if section=='registers':return Response(list(p.Register.objects.filter(organization=u.organization,branch=b,active=True).values('id','name','discrepancyLimit')))
            return Response(s.json_num([shift_summary(x) for x in p.Shift.objects.filter(organization=u.organization,register__branch=b).filter(Q(cashier=u)|Q(closingRequested=True) if has(u,'pos.register.approve_discrepancy') else Q(cashier=u)).select_related('register').order_by('-opened_at')[:30]]))
        raise ValidationError('Unsupported POS resource.')

    def mutate(self,request,section,pk):
        u=request.user;data=request.data;b=branch(u,data.get('branchId'))
        if section=='customers':
            require(u,'sales.customer.create','customers.quick_add','customers.manage')
            if request.method=='PATCH':require(u,'sales.customer.edit','customers.manage')
            instance=e.Customer.objects.filter(organization=u.organization,pk=pk).first() if pk else None
            if pk and not instance:raise PermissionDenied('Customer not found.')
            serializer=CustomerSerializer(instance,data={k:v for k,v in data.items() if k in ['name','mobile','email','address']},partial=bool(pk),context={'request':request})
            serializer.is_valid(raise_exception=True);obj=serializer.save(organization=u.organization)
            return Response(s.json_num(dict(id=obj.pk,name=obj.name,mobile=obj.mobile,email=obj.email,address=obj.address)),status=200 if pk else 201)
        if section=='drafts':
            require(u,'pos.order.edit_draft')
            d=p.Draft.objects.select_for_update().filter(pk=pk,cashier=u,branch=b,organization=u.organization).first() if pk else None
            if pk and not d:raise PermissionDenied('Draft not found.')
            if d and (d.status!='Draft' or data.get('revision')!=d.revision):raise ValidationError('Draft changed or is finalized. Reload before editing.')
            if data.get('cancel'):
                require(u,'pos.order.cancel')
                if not d:raise ValidationError('Select a saved draft.')
                d.status='Cancelled'
            else:
                payload=data.get('payload')
                if not isinstance(payload,dict) or not isinstance(payload.get('cart'),list) or not 1<=len(payload['cart'])<=100:raise ValidationError('A draft needs 1–100 cart lines.')
                for row in payload['cart']:
                    if not isinstance(row,dict):raise ValidationError('Invalid cart line.')
                    s.integer(row.get('qty'))
                    if row.get('productId'):
                        if not e.Product.objects.filter(organization=u.organization,pk=row['productId'],directBlend=True,status='active').exists():raise ValidationError('Unknown or inactive perfume product.')
                        if row.get('recipeRevision') is None or not row.get('pricingToken'):raise ValidationError('Refresh the perfume product before saving this draft.')
                    elif not e.Variant.objects.filter(organization=u.organization,pk=row.get('id')).exists():raise ValidationError('Unknown variant.')
                s.manual_order_discount(u,payload,payload['cart'])
                s.validate_invoice_contact(payload)
                if not d:d=p.Draft(organization=u.organization,cashier=u,branch=b)
                d.payload=payload;d.label=str(data.get('label','Held sale'))[:100]
            if pk:d.revision+=1
            d.save();return Response(s.json_num(dict(id=d.pk,label=d.label,payload=d.payload,revision=d.revision,status=d.status)),status=200 if pk else 201)
        if section=='checkout-recovery':
            require(u,'sales.invoice.checkout','sales.pos')
            key=data.get('checkoutKey')
            draft_id=data.get('draftId')
            if not isinstance(key,str) or not 8<=len(key)<=64 or not isinstance(draft_id,str) or not draft_id:
                raise ValidationError('Original checkout key and draft are required.')
            # Mobile POST acquires the organization lock before entering this method.
            # Resolve committed sales before releasing the cart; otherwise fence out
            # any delayed original checkout by increasing its saved draft revision.
            d=p.Draft.objects.select_for_update().filter(organization=u.organization,cashier=u,branch=b,pk=draft_id).first()
            if not d:
                raise PermissionDenied('The original sale draft was not found in this branch.')
            inv=e.Invoice.objects.filter(organization=u.organization,checkoutKey=key).first()
            if inv:
                if inv.salesperson_id!=u.pk or inv.branch_id!=b.pk or d.invoice_id!=inv.pk:
                    raise PermissionDenied('The checkout key does not match this draft.')
                return Response(s.json_num(dict(outcome='posted',invoice=receipt(inv),draft=draft_data(d))))
            if d.status!='Draft' or d.invoice_id:
                raise ValidationError('The draft has been finalized or cancelled. Ask a supervisor to review before retrying.')
            require(u,'pos.order.edit_draft')
            d.revision+=1
            d.save(update_fields=['revision','updated_at'])
            customer=e.Customer.objects.filter(organization=u.organization,pk=d.payload.get('customerId')).values('id','name','mobile','email','address').first()
            return Response(s.json_num(dict(outcome='restored',invoice=None,draft=draft_data(d),customer=customer)))
        if section=='checkout':
            require(u,'sales.invoice.checkout','sales.pos')
            if not b.warehouse_id or b.warehouse.status!='active':raise ValidationError('Configure an active warehouse for this branch before checkout.')
            key=data.get('checkoutKey')
            if not isinstance(key,str) or not 8<=len(key)<=64:raise ValidationError('A stable checkout idempotency key is required.')
            if data.get('paymentMethod') not in METHODS+['Split']:raise ValidationError('Mobile supports Cash, Card, UPI and Bank Transfer. These record externally collected payments.')
            if not isinstance(data.get('cart'),list) or len(data['cart'])>100 or any(not isinstance(row,dict) for row in data['cart']):raise ValidationError('Invalid cart.')
            s.manual_order_discount(u,data,data['cart'])
            existing=e.Invoice.objects.filter(organization=u.organization,checkoutKey=key).first()
            state,shift=register_status(u,b,lock=True)
            if not existing and not state['ready']:
                raise ValidationError({'code':state['state'],'detail':state['detail']})
            draft=p.Draft.objects.select_for_update().filter(pk=data.get('draftId'),cashier=u,branch=b).first() if data.get('draftId') else None
            if data.get('draftId') and (not draft or (draft.status!='Draft' and not (existing and draft.invoice_id==existing.pk))):raise ValidationError('Draft is unavailable or finalized.')
            if draft and draft.status=='Draft' and data.get('revision')!=draft.revision:raise ValidationError('Draft changed. Reload before checkout.')
            inv=s.checkout(u,{**data,'branchId':b.pk})
            tendered=inv.total if inv.paymentMethod=='Split' else s.D(data.get('tendered',inv.total))
            if inv.paymentMethod=='Cash' and tendered<inv.total:raise ValidationError('Cash received is less than the invoice total.')
            if not existing:
                sale,_=p.Sale.objects.get_or_create(invoice=inv,defaults=dict(organization=u.organization,shift=shift,tendered=tendered))
                sale.tendered=tendered;sale.save(update_fields=['tendered'])
            if draft and draft.status=='Draft':draft.status='Posted';draft.invoice=inv;draft.revision+=1;draft.save()
            return Response(s.json_num(dict(invoice=receipt(inv))),status=200 if existing else 201)
        if section=='returns':
            require(u,'sales.return.create','sales.returns');require(u,'pos.refund.process')
            inv=invoices(u,b).filter(invoiceNumber=data.get('invoiceNumber')).first()
            if not inv:raise PermissionDenied('Original invoice is outside your authorized scope.')
            shift=p.Shift.objects.select_for_update().filter(cashier=u,register__branch=b,closed_at=None).first()
            if not shift:raise ValidationError('Open a register shift before refunding.')
            if data.get('refundMethod','Cash') not in METHODS:raise ValidationError('Unsupported refund method.')
            key=data.get('returnKey')
            if not isinstance(key,str) or not 8<=len(key)<=64:raise ValidationError('A stable refund request key is required.')
            fingerprint=hashlib.sha256(json.dumps({k:data.get(k) for k in ['invoiceNumber','sku','qty','reason','condition','refundMethod']},sort_keys=True).encode()).hexdigest()
            prior=p.Refund.objects.filter(organization=u.organization,requestKey=key).first()
            if prior:
                if prior.cashier_id!=u.pk or prior.fingerprint!=fingerprint:raise ValidationError('Refund request key was already used for another return.')
                return Response(s.json_num(dict(id=prior.returned_id,reference=prior.returned.returnRef,refund=prior.returned.refundAmount)))
            ret=s.sales_return(u,data)
            journal=p.Refund.objects.get(returned=ret);journal.requestKey=key;journal.fingerprint=fingerprint;journal.save()
            return Response(s.json_num(dict(id=ret.pk,reference=ret.returnRef,refund=ret.refundAmount)),status=201)
        if section=='shifts':
            if not pk:
                require(u,'pos.register.open')
                reg=p.Register.objects.select_for_update().filter(pk=data.get('registerId'),organization=u.organization,branch=b,active=True).first()
                if not reg:raise ValidationError('Choose an authorized active register.')
                if p.Shift.objects.filter(organization=u.organization,cashier=u,closed_at=None).exists():raise ValidationError('You already have an open shift. Return to its branch and settle it before opening another register.')
                if p.Shift.objects.filter(register=reg,closed_at=None).exists():raise ValidationError('This register already has an open shift. Ask the assigned cashier or supervisor to settle it, or select another active register.')
                shift=p.Shift.objects.create(organization=u.organization,register=reg,cashier=u,opening=s.D(data.get('opening',0)))
                return Response(s.json_num(shift_summary(shift)),status=201)
            shift=p.Shift.objects.select_for_update().filter(pk=pk,organization=u.organization,register__branch=b,closed_at=None).filter(Q(cashier=u)|Q(closingRequested=True) if has(u,'pos.register.approve_discrepancy') else Q(cashier=u)).first()
            if not shift:raise ValidationError('Your active shift was not found.')
            if data.get('action')=='cash':
                if shift.closingRequested:raise ValidationError('Cash adjustments are locked while reconciliation is pending.')
                require(u,'pos.register.cash_adjust')
                amount=s.D(data.get('amount'),True);kind=data.get('kind');reason=str(data.get('reason','')).strip()
                if kind not in ['In','Out'] or not reason or len(reason)>250:raise ValidationError('Choose In/Out and a reason up to 250 characters.')
                if kind=='Out' and amount>shift_summary(shift)['expected']:raise ValidationError('Cash out exceeds expected cash.')
                entry=e.LedgerEntry.objects.create(organization=u.organization,date=timezone.localdate(),account='Cash',type='Inflow' if kind=='In' else 'Outflow',description=reason,amount=amount)
                p.CashMovement.objects.create(organization=u.organization,shift=shift,cashier=u,kind=kind,amount=amount,reason=reason,ledger=entry)
            elif data.get('action')=='close':
                require(u,'pos.register.close')
                expected=shift_summary(shift)['expected'];counted=shift.counted if shift.closingRequested and shift.cashier_id!=u.pk else s.D(data.get('counted'));diff=counted-expected
                shift.expected=expected;shift.counted=counted;shift.difference=diff
                if abs(diff)>shift.register.discrepancyLimit and not has(u,'pos.register.approve_discrepancy'):
                    shift.closingRequested=True
                else:
                    shift.closed_at=timezone.now();shift.closedBy=u;shift.closingRequested=False
                shift.save()
            else:raise ValidationError('Choose cash or close.')
            return Response(s.json_num(shift_summary(shift)))
        raise ValidationError('This finalized resource is read-only; use an authorized return.')
