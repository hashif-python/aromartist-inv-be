from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied,ValidationError
from django.shortcuts import get_object_or_404
from apps.accounts.permissions import has
from apps.erp.models import Location,Product
from .models import Offer
from .serializers import OfferSerializer
from .services import available,calculate
from apps.erp.services import integer, location
from apps.erp.pricing import for_product

def manager(user):
    if not (user.is_superuser or has(user,'*')):raise PermissionDenied('Offer management permission required.')
class Offers(APIView):
    def get(self,request):
        branch=request.query_params.get('branchId')
        qs=Offer.objects.filter(organization=request.user.organization)
        if not (request.user.is_superuser or has(request.user,'*')):
            qs=qs.filter(status='active')
        if branch:
            qs=qs.filter(models.Q(branches__isnull=True)|models.Q(branches__pk=branch)).distinct()
        return Response(OfferSerializer(qs.order_by('-priority','name'),many=True).data)
    def post(self,request):
        manager(request.user)
        serializer=OfferSerializer(data=request.data,context={"request":request});serializer.is_valid(raise_exception=True)
        obj=serializer.save(organization=request.user.organization)
        return Response(OfferSerializer(obj).data,status=201)
from django.db import models
class OfferDetail(APIView):
    def get(self,request,pk):
        manager(request.user)
        return Response(OfferSerializer(get_object_or_404(Offer,pk=pk,organization=request.user.organization)).data)
    def delete(self,request,pk):
        manager(request.user)
        obj=get_object_or_404(Offer,pk=pk,organization=request.user.organization)
        from django.db.models.deletion import ProtectedError
        try:obj.delete()
        except ProtectedError:raise ValidationError('Offer has invoice history. Archive it instead.')
        return Response(status=204)
    def patch(self,request,pk):
        manager(request.user)
        obj=get_object_or_404(Offer,pk=pk,organization=request.user.organization)
        serializer=OfferSerializer(obj,data=request.data,partial=True,context={"request":request});serializer.is_valid(raise_exception=True);serializer.save()
        return Response(serializer.data)
class Preview(APIView):
    def post(self,request):
        branch=location(request.user,request.data.get('branchId'),'Branch')
        if branch.isVirtual:raise ValidationError('Select a physical branch.')
        rows=request.data.get('cart',[])
        if not isinstance(rows,list) or len(rows)>100 or any(not isinstance(r,dict) for r in rows):raise ValidationError('Invalid cart.')
        ids=[r.get('productId') for r in rows]
        products={str(p.pk):p for p in Product.objects.filter(organization=request.user.organization,pk__in=ids,status='active')}
        if len(products)!=len(set(ids)):raise ValidationError('Invalid products.')
        lines=[{'productId':r['productId'],'qty':integer(r.get('qty')),'rate':for_product(request.user,products[str(r['productId'])])['price'] if products[str(r['productId'])].directBlend else products[str(r['productId'])].sellingPrice} for r in rows]
        result=calculate(request.user.organization,branch,lines,request.data.get("offerId"))
        subtotal=sum((l['rate']*l['qty'] for l in lines),0)
        return Response({'subtotal':str(subtotal),'discount':str(result['discount'] if result else 0),'total':str(subtotal-(result['discount'] if result else 0)),'offer':{'id':result['offer'].pk,'name':result['offer'].name} if result else None})
