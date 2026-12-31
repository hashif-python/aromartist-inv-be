from django.db import models,transaction
from django.shortcuts import get_object_or_404
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied,ValidationError
from apps.accounts.permissions import has
from apps.erp.models import Location,Product
from .models import Offer
from .serializers import OfferSerializer
from .services import quote_promotions
from .access import offer_scope,visible_offers,management_scopes,can_manage_offer,require_manage_scope
from apps.erp.services import integer, location
from apps.erp.pricing import for_product

def base_queryset(user):
    return Offer.objects.filter(organization=user.organization)

def branch_ids(offer):
    return [b.pk for b in offer.branches.all()]

def offer_data(offer,user,scopes=None):
    data=OfferSerializer(offer).data
    branches=branch_ids(offer)
    scopes=management_scopes(user) if scopes is None else scopes
    data['canEdit']=can_manage_offer(scopes['edit'],branches)
    data['canDelete']=can_manage_offer(scopes['delete'],branches)
    return data

class Offers(APIView):
    def get(self,request):
        allowed=offer_scope(request.user,'view')
        qs=visible_offers(base_queryset(request.user),allowed)
        branch=request.query_params.get('branchId')
        if branch:
            if not Location.objects.filter(organization=request.user.organization,kind='Branch',pk=branch).exists() or (allowed is not None and branch not in allowed):
                raise PermissionDenied('Branch is outside your offer access scope.')
            qs=qs.filter(models.Q(branches__isnull=True)|models.Q(branches__pk=branch)).distinct()
        scopes=management_scopes(request.user)
        qs=qs.prefetch_related('products','branches').order_by('-priority','name','pk')
        if 'page' in request.query_params:
            from apps.erp.pagination import CataloguePagination
            search=request.query_params.get('search','').strip()[:120]
            if search:qs=qs.filter(models.Q(name__icontains=search)|models.Q(code__icontains=search))
            kind=request.query_params.get('kind')
            if kind not in (None,'offers','coupons'):raise ValidationError('Invalid promotion filter.')
            if kind:qs=qs.filter(requires_coupon=(kind=='coupons'))
            paginator=CataloguePagination()
            page=paginator.paginate_queryset(qs,request)
            return paginator.get_paginated_response([offer_data(o,request.user,scopes) for o in page])
        return Response([offer_data(o,request.user,scopes) for o in qs])
    @transaction.atomic
    def post(self,request):
        offer_scope(request.user,'create')
        serializer=OfferSerializer(data=request.data,context={'request':request});serializer.is_valid(raise_exception=True)
        require_manage_scope(request.user,'create',[b.pk for b in serializer.validated_data.get('branches',[])])
        obj=serializer.save(organization=request.user.organization)
        return Response(offer_data(obj,request.user),status=201)

class OfferOptions(APIView):
    def get(self,request):
        # The role explicitly allows creation/editing promotions; expose only the
        # small tenant catalogue needed to choose eligible products and branches.
        action=request.query_params.get('action','create')
        if action not in ('create','edit'):raise ValidationError('Invalid offer action.')
        allowed=offer_scope(request.user,action)
        qs=Location.objects.filter(organization=request.user.organization,kind='Branch',isVirtual=False)
        if allowed is not None:qs=qs.filter(pk__in=allowed)
        products=Product.objects.filter(organization=request.user.organization).order_by('name').values('id','name','status')
        return Response({'allBranchesAllowed':allowed is None,'branches':list(qs.order_by('name').values('id','name','status')),'products':list(products)})

class OfferDetail(APIView):
    def get(self,request,pk):
        allowed=offer_scope(request.user,'view')
        obj=get_object_or_404(visible_offers(base_queryset(request.user),allowed),pk=pk)
        return Response(offer_data(obj,request.user))
    @transaction.atomic
    def delete(self,request,pk):
        offer_scope(request.user,'delete')
        obj=get_object_or_404(base_queryset(request.user).select_for_update(),pk=pk)
        require_manage_scope(request.user,'delete',branch_ids(obj))
        from django.db.models.deletion import ProtectedError
        try:obj.delete()
        except ProtectedError:raise ValidationError('Offer has invoice history. Archive it instead.')
        return Response(status=204)
    @transaction.atomic
    def patch(self,request,pk):
        offer_scope(request.user,'edit')
        obj=get_object_or_404(base_queryset(request.user).select_for_update(),pk=pk)
        old=branch_ids(obj)
        require_manage_scope(request.user,'edit',old)
        serializer=OfferSerializer(obj,data=request.data,partial=True,context={'request':request});serializer.is_valid(raise_exception=True)
        new=[b.pk for b in serializer.validated_data['branches']] if 'branches' in serializer.validated_data else old
        require_manage_scope(request.user,'edit',new)
        serializer.save()
        return Response(offer_data(obj,request.user))

class Preview(APIView):
    def post(self,request):
        if not has(request.user,'sales.invoice.checkout','sales.pos'):raise PermissionDenied('POS checkout permission required.')
        branch=location(request.user,request.data.get('branchId'),'Branch')
        if branch.isVirtual:raise ValidationError('Select a physical branch.')
        rows=request.data.get('cart',[])
        if not isinstance(rows,list) or len(rows)>100 or any(not isinstance(r,dict) for r in rows):raise ValidationError('Invalid cart.')
        ids=[r.get('productId') for r in rows]
        products={str(p.pk):p for p in Product.objects.filter(organization=request.user.organization,pk__in=ids,status='active')}
        if len(products)!=len(set(ids)):raise ValidationError('Invalid products.')
        lines=[{'productId':r['productId'],'qty':integer(r.get('qty')),'volumeMl':products[str(r['productId'])].fillVolumeMl,'rate':for_product(request.user,products[str(r['productId'])])['price'] if products[str(r['productId'])].directBlend else products[str(r['productId'])].sellingPrice} for r in rows]
        result,eligible_offers,selected=quote_promotions(request.user.organization,branch,lines,request.data.get('offerId'),request.data.get('couponCode'))
        subtotal=sum((l['rate']*l['qty'] for l in lines),0)
        return Response({'subtotal':str(subtotal),'discount':str(result['discount'] if result else 0),'total':str(subtotal-(result['discount'] if result else 0)),'offer':selected,'eligibleOffers':eligible_offers})
