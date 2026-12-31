from django.contrib import admin
from .models import Offer,Redemption
@admin.register(Offer)
class OfferAdmin(admin.ModelAdmin):
    list_display=('name','code','organization','offer_type','rule','status','starts_at','ends_at')
    list_filter=('status','offer_type','rule')
    search_fields=('name','code')
    filter_horizontal=('products','branches')
    def get_readonly_fields(self,request,obj=None):
        if obj and obj.redemption_set.exists():
            return ('code','requires_coupon','rule','organization')
        return ()
@admin.register(Redemption)
class RedemptionAdmin(admin.ModelAdmin):
    list_display=('offer','invoice','discount','created_at')
    readonly_fields=('offer','invoice','discount','snapshot','organization')
    def has_add_permission(self,request):return False
    def has_delete_permission(self,request,obj=None):return False
