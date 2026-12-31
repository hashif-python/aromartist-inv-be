from django.db import transaction
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from drf_spectacular.utils import extend_schema
from apps.accounts.models import Organization
from apps.accounts.access import scoped_erp
from . import models as m,services as s
from .direct_perfume import permit,save_product,product_data,sale_branch,usage,requirements,suggested_name,available_product_name
from .pricing import TYPES

@extend_schema(exclude=True)
class PerfumeProducts(APIView):
    def get(self,request,pk=None):
        permit(request.user,'inventory.product.view','inventory.view','sales.invoice.checkout','sales.pos','pos.stock.view')
        branch=sale_branch(request.user,request.query_params) if request.query_params.get('branchId') else None
        qs=m.Product.objects.filter(organization=request.user.organization,directBlend=True).order_by('name','pk')
        if request.query_params.get('status') == 'active':qs=qs.filter(status='active')
        if pk:qs=qs.filter(pk=pk)
        elif request.query_params.get('ids'):
            qs=qs.filter(pk__in=request.query_params['ids'].split(',')[:101])
        if request.query_params.get('search'):
            from django.db.models import Q
            query=request.query_params['search'][:120]
            qs=qs.filter(Q(name__icontains=query)|Q(code__icontains=query)|Q(formulaNo__icontains=query)|Q(fragranceId__name__icontains=query))
        # New web consumers opt into a counted, bounded page. Legacy arrays and
        # mobile offset callers remain compatible.
        paginator=None
        if not pk and 'page' in request.query_params:
            from .pagination import CataloguePagination,ordered_queryset
            qs=ordered_queryset(qs,request.query_params.get('ordering'),default='name')
            paginator=CataloguePagination()
            page=paginator.paginate_queryset(qs.select_related('fragranceId'),request)
        if not pk and request.query_params.get('catalogueSummary')=='1' and branch is None:
            from .serializers import ProductSerializer
            records=ProductSerializer(page if paginator else qs,many=True,context={'request':request}).data
            values=[dict(id=p['id'],name=p['name'],code=p['code'],formulaNo=p.get('formulaNo',''),fragranceName=p.get('fragranceName',''),fillVolumeMl=p['fillVolumeMl'],sellingPrice=p['sellingPrice'],status=p['status'],available=p['availableStock']) for p in records]
            return paginator.get_paginated_response(values) if paginator else Response(values)
        if paginator:
            token=s.POS_READ_CACHE.set((request.user,{},{}))
            try:
                values=[product_data(p,request.user,branch) for p in page]
            finally:
                s.POS_READ_CACHE.reset(token)
            return paginator.get_paginated_response(values)
        # Offset pagination is opt-in to preserve existing web consumers.
        try:offset=int(request.query_params.get('offset',0));limit=int(request.query_params.get('limit',200))
        except (ValueError,TypeError):raise ValidationError('Invalid catalogue pagination.')
        if offset<0 or not 1<=limit<=200:raise ValidationError('Invalid catalogue pagination.')
        # Use the request-local cache; never share stock balances between requests.
        token=s.POS_READ_CACHE.set((request.user,{},{}))
        try:
            values=[product_data(p,request.user,branch) for p in qs.select_related('fragranceId')[offset:offset+limit]]
        finally:
            s.POS_READ_CACHE.reset(token)
        if pk:
            if not values:raise ValidationError('Product was not found.')
            return Response(values[0])
        return Response(values)
    @transaction.atomic
    def post(self,request,pk=None):
        product=save_product(request.user,request.data,s.owned(m.Product,pk,request.user) if pk else None)
        branch=sale_branch(request.user,request.data) if request.data.get('branchId') or (request.user.branch_id and request.user.branch.isVirtual) else None
        return Response(product_data(product,request.user,branch),status=200 if pk else 201)
    def patch(self,request,pk):return self.post(request,pk)

@extend_schema(exclude=True)
class BlendWorkspace(APIView):
    def get(self,request):
        permit(request.user,'inventory.product.create','inventory.product.view','inventory.view','sales.invoice.checkout','sales.pos','pos.stock.view')
        branches=scoped_erp(m.Location.objects.filter(organization=request.user.organization,kind='Branch',status='active'),request.user).prefetch_related('physicalBranches')
        branch_rows=[dict(id=b.pk,name=b.name,code=b.code,isVirtual=b.isVirtual,physicalBranches=[p.pk for p in b.physicalBranches.all()]) for b in branches]
        # POS needs only branch options initially; fetch the recipe workspace
        # when the mix editor actually opens.
        if request.query_params.get('branchesOnly')=='1':
            return Response(dict(branches=branch_rows))
        materials=m.Material.objects.filter(organization=request.user.organization,status='active',unit='ml').select_related('categoryRef','subcategoryRef')
        from .category_utils import material_type,active_ingredient
        from .direct_perfume import shared_solvent_configuration
        solvent,solvent_error=shared_solvent_configuration(materials)
        fragrances=m.Fragrance.objects.filter(organization=request.user.organization,status='active').select_related('perfumeOilId__categoryRef','perfumeOilId__subcategoryRef').order_by('name')
        bottles=m.BottleSize.objects.filter(organization=request.user.organization,status='active').order_by('volumeMl','name')
        return Response(dict(sharedSolventId=solvent.pk if solvent else None,sharedSolventError=solvent_error,fragrances=[dict(id=f.pk,name=f.name,code=f.code,perfumeOilId=f.perfumeOilId_id,oilName=f.perfumeOilId.name,pricesByType=f.pricesByType) for f in fragrances if f.perfumeOilId.organization_id==request.user.organization_id and active_ingredient(f.perfumeOilId) and material_type(f.perfumeOilId)=='Perfume Oil'],fragranceTypes=[dict(code=k,name=v[0],minOil=v[1],maxOil=v[2]) for k,v in TYPES.items()],bottleSizes=[dict(id=b.pk,name=b.name,volumeMl=str(b.volumeMl),packaging=[dict(materialId=getattr(b,field+'_id'),name=getattr(b,field).name if getattr(b,field+'_id') else '',role=role) for role,field in [('Bottle','bottleMaterialRef'),('Cap','capMaterialRef'),('Pump / atomizer','pumpMaterialRef'),('Label','labelMaterialRef'),('Dip tube','dipTubeMaterialRef')] if getattr(b,field+'_id')],configured=bool(b.bottleMaterialRef_id and b.capMaterialRef_id and b.pumpMaterialRef_id and b.labelMaterialRef_id)) for b in bottles],branches=branch_rows,materials=[dict(id=x.pk,name=x.name,type=material_type(x),fragrancePrices=x.fragrancePrices) for x in materials if active_ingredient(x) and material_type(x) in {'Perfume Oil','Solvent'}]))

@extend_schema(exclude=True)
class BlendQuote(APIView):
    @transaction.atomic
    def post(self,request):
        from .direct_perfume import perfume_stock_location
        permit(request.user,'sales.invoice.checkout','sales.pos')
        from .direct_perfume import prepare_lines,requirements as product_requirements
        from collections import defaultdict
        from decimal import Decimal
        branch=sale_branch(request.user,request.data);cart=request.data.get('cart')
        if not isinstance(cart,list) or not cart or len(cart)>100 or any(not isinstance(r,dict) for r in cart):raise ValidationError('Add products to the cart.')
        manual=s.manual_order_discount(request.user,request.data,cart)
        blend=bool(cart[0].get('productId'))
        if any(bool(r.get('productId'))!=blend for r in cart):raise ValidationError('Complete one cart type at a time.')
        requirements=defaultdict(lambda:Decimal(0));total=Decimal(0);entries=[]
        if blend:
            products=prepare_lines(request.user,branch,cart,lock=False)
            for row in cart:
                product=products[row['productId']];qty=s.integer(row.get('qty'));rate=product._pricing['price'];base=rate*qty-s.D(row.get('discount',0))
                if base<0 or base/qty<product.minSellingPrice:raise ValidationError('Line discount breaches minimum selling price.')
                total+=base
                entries.append(dict(productId=product.pk,key=product.pk,qty=qty,rate=rate,lineTotal=base,minimum=product.minSellingPrice,volumeMl=product.fillVolumeMl))
                for required in product_requirements(product,qty):requirements[required['materialId']]+=required['quantity']
            stock_location=perfume_stock_location(request.user,branch)
        else:
            stock_location=s.stock_location(request.user,branch)
            seen=set()
            for row in cart:
                v=s.owned(m.Variant,row.get('id') or row.get('variantId'),request.user)
                if v.status!='active' or v.productId.status!='active' or v.pk in seen:raise ValidationError('Invalid or duplicate finished product.')
                seen.add(v.pk);qty=s.integer(row.get('qty'));disc=s.D(row.get('discount',0));base=v.sellingPrice*qty-disc
                if base<0 or base/qty<v.minSellingPrice:raise ValidationError('Line discount breaches minimum selling price.')
                stock=m.Stock.objects.filter(organization=request.user.organization,location=stock_location,variant=v).values_list('quantity',flat=True).first() or Decimal(0)
                if stock<qty:raise ValidationError(f'Insufficient stock for {v.name}.')
                total+=base
                entries.append(dict(productId=v.productId_id,key=v.pk,qty=qty,rate=v.sellingPrice,lineTotal=base,minimum=v.minSellingPrice,volumeMl=v.fillVolumeMl or v.bottleSizeId.volumeMl))
        from apps.promotions.services import quote_promotions
        offer,eligible_offers,selected=quote_promotions(request.user.organization,branch,entries,request.data.get('offerId'),request.data.get('couponCode'))
        promotion=offer['discount'] if offer else Decimal(0)
        if manual>total-promotion:raise ValidationError('Order discount exceeds subtotal after promotions.')
        payable=s.cash(total-promotion-manual)
        # Match the posting service's remaining-price floor before confirming.
        remaining=total-promotion;unallocated=manual
        entries.sort(key=lambda item:(str(item['productId']),str(item['key'])))
        for index,item in enumerate(entries):
            net=item.get('lineTotal',item['rate']*item['qty'])-(offer['allocations'].get(str(item['key']),Decimal(0)) if offer else Decimal(0))
            allocated=unallocated if index==len(entries)-1 else min(unallocated,net,s.cash(manual*net/remaining)) if remaining else Decimal(0)
            unallocated-=allocated
            if allocated and net-allocated<min(net,item['minimum']*item['qty']):raise ValidationError('Order discount breaches minimum selling price.')
        stock_quantities=dict(m.Stock.objects.filter(organization=request.user.organization,location=stock_location,material_id__in=requirements.keys()).values_list('material_id','quantity'))
        missing_stock=[]
        for material_id,required_qty in requirements.items():
            actual=stock_quantities.get(material_id,Decimal(0))
            if actual<required_qty:
                material=m.Material.objects.get(pk=material_id)
                missing_stock.append(f"{material.name}: required {required_qty}, available {actual} {material.unit}")
        if missing_stock:raise ValidationError({'detail':'Insufficient stock at '+stock_location.name,'materials':missing_stock})
        taxes=s.tax_breakdown(payable,request.data)
        return Response(s.json_num(dict(branchId=branch.pk,subtotal=s.cash(total),discount=promotion+manual,manualDiscount=manual,promotionDiscount=promotion,eligibleOffers=eligible_offers,offer=selected,couponApplied=bool(selected and str(request.data.get("couponCode") or "").strip()),total=payable,taxTotal=taxes['tax'],**taxes,ingredients=[dict(materialId=k,name=m.Material.objects.get(pk=k).name,required=q,available=stock_quantities.get(k, Decimal(0)),unit=m.Material.objects.get(pk=k).unit) for k,q in sorted(requirements.items())])))

@extend_schema(exclude=True)
class BlendStatus(APIView):
    def get(self,request):
        permit(request.user,'sales.invoice.checkout','sales.pos')
        key=request.query_params.get('checkoutKey','')
        from apps.accounts.permissions import has
        qs=scoped_erp(m.Invoice.objects.filter(organization=request.user.organization,checkoutKey=key),request.user)
        if not has(request.user,'*'):qs=qs.filter(salesperson=request.user)
        invoice=qs.first() if key else None
        from .serializers import InvoiceSerializer
        return Response(dict(invoice=InvoiceSerializer(invoice,context={'request':request}).data if invoice else None))


@extend_schema(exclude=True)
class FragrancePricing(APIView):
    def post(self,request):
        permit(request.user,'inventory.product.view','inventory.product.create','inventory.product.edit','sales.invoice.checkout','sales.pos')
        if request.data.get('branchId') or (request.user.branch_id and request.user.branch.isVirtual):sale_branch(request.user,request.data)
        from .pricing import calculate
        from .direct_perfume import resolve_product_form,recipe,formulation_preview
        data=resolve_product_form(request.user,request.data)
        rows=recipe(request.user,data.get('recipe'))
        result=calculate(request.user,{**data,'recipe':rows},validate_recipe=False)
        bottle=s.owned(m.BottleSize,data.get('bottleSizeId'),request.user)
        instance=s.owned(m.Product,data['productId'],request.user) if data.get('productId') else None
        name=available_product_name(request.user,suggested_name(request.user,rows,bottle,data['fragranceType']),instance)
        summary=formulation_preview(request.user,rows,bottle)
        return Response(s.json_num(dict(sellingPrice=result['price'],pricing=result['snapshot'],pricingToken=result['token'],suggestedName=name,**summary)))
