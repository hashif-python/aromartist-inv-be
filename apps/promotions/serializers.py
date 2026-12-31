from rest_framework import serializers
from .models import Offer,Redemption
import secrets,re
from decimal import Decimal
class OfferSerializer(serializers.ModelSerializer):
    code=serializers.CharField(max_length=50,required=False,allow_blank=True)
    redemption_count=serializers.SerializerMethodField()
    def get_redemption_count(self,obj):return Redemption.objects.filter(offer=obj).count()
    class Meta:
        model=Offer
        fields=['id','name','code','description','rule','offer_type','status','starts_at','ends_at','buy_quantity','get_quantity','discount_percentage','discount_amount','repeatable','automatic','requires_coupon','redemption_limit','redemption_count','priority','products','branches']
    def validate(self,data):
        kind=data.get('offer_type',getattr(self.instance,'offer_type',None))
        rule=data.get('rule',getattr(self.instance,'rule','STANDARD'))
        coupon=data.get('requires_coupon',getattr(self.instance,'requires_coupon',False))
        if rule=='BUY_50_REWARD_30_50':
            if kind!='BUY_X_GET_Y' or coupon or data.get('buy_quantity',getattr(self.instance,'buy_quantity',1))!=2 or data.get('get_quantity',getattr(self.instance,'get_quantity',1))!=1:
                raise serializers.ValidationError({'rule':'The 50/100 ml offer requires Buy 2 Get 1, without coupon activation.'})
        elif rule=='SINGLE_ITEM_VOUCHER':
            if kind!='FIXED_DISCOUNT' or not coupon:
                raise serializers.ValidationError({'rule':'A single-product voucher must be a fixed-amount coupon.'})
        elif rule=='BUY_N_PERCENT_ONE':
            if kind!='PERCENTAGE_DISCOUNT' or coupon or data.get('buy_quantity',getattr(self.instance,'buy_quantity',1))<2 or data.get('get_quantity',getattr(self.instance,'get_quantity',1))!=1 or not 0<data.get('discount_percentage',getattr(self.instance,'discount_percentage',0))<=100:
                raise serializers.ValidationError({'rule':'Select at least two purchased items and a positive percentage discount on one item.'})
        if self.instance and self.instance.redemption_set.exists() and rule!=self.instance.rule:
            raise serializers.ValidationError({'rule':'The rule cannot change after redemption. Create a new promotion instead.'})
        if kind=='BUY_X_GET_Y' and (data.get('buy_quantity',getattr(self.instance,'buy_quantity',1))<1 or data.get('get_quantity',getattr(self.instance,'get_quantity',1))<1):raise serializers.ValidationError('Buy and reward quantities must be positive.')
        if kind=='PERCENTAGE_DISCOUNT' and not 0<=data.get('discount_percentage',getattr(self.instance,'discount_percentage',0))<=100:raise serializers.ValidationError('Percentage must be between 0 and 100.')
        start=data.get('starts_at',getattr(self.instance,'starts_at',None));end=data.get('ends_at',getattr(self.instance,'ends_at',None))
        if start and end and end<=start:raise serializers.ValidationError('End must be after start.')
        user=self.context.get('request').user if self.context.get('request') else None
        coupon=data.get('requires_coupon',getattr(self.instance,'requires_coupon',False))
        code=data.get('code',getattr(self.instance,'code','')).strip()
        if coupon:
            if kind!='FIXED_DISCOUNT':
                raise serializers.ValidationError({'offer_type':'Coupons must use a fixed amount discount.'})
            if data.get('redemption_limit',1)!=1:
                raise serializers.ValidationError({'redemption_limit':'A coupon can be redeemed only once.'})
            if data.get('repeatable',False) or data.get('automatic',False):
                raise serializers.ValidationError('Coupons are single-use and must be entered at checkout.')
            amount=data.get('discount_amount',getattr(self.instance,'discount_amount',Decimal(0)))
            status=data.get('status',getattr(self.instance,'status','draft'))
            if amount!=amount.quantize(Decimal('.01')) or amount<0 or (amount<=0 and (not self.instance or status=='active' or 'discount_amount' in data)):
                raise serializers.ValidationError({'discount_amount':'Enter a positive coupon amount with up to two decimal places.'})
            data.update(offer_type='FIXED_DISCOUNT',redemption_limit=1,automatic=False,repeatable=False,discount_percentage=Decimal(0))
            if not code:
                code='PROMO-'+secrets.token_hex(6).upper()
            code=code.upper()
            if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{2,49}',code):
                raise serializers.ValidationError({'code':'Use 3–50 letters, numbers, hyphens or underscores.'})
            data['automatic']=False
            data['code']=code
        elif not code:
            if self.instance:
                code=self.instance.code
            else:
                code='OFFER-'+secrets.token_hex(8).upper()
            data['code']=code
        if self.instance and self.instance.redemption_set.exists() and (coupon!=self.instance.requires_coupon or code!=self.instance.code):
            raise serializers.ValidationError('Coupon type and code cannot change after redemption.')
        if user:
            duplicate=Offer.objects.filter(organization=user.organization,code__iexact=code)
            if self.instance:duplicate=duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():raise serializers.ValidationError({'code':'This code already exists.'})
            for field in ('products','branches'):
                for item in data.get(field,[]):
                    if item.organization_id!=user.organization_id:raise serializers.ValidationError({field:'Selection must belong to your organization.'})
                    if field=='branches' and (item.kind!='Branch' or item.isVirtual):raise serializers.ValidationError({field:'Select physical branches only.'})
        return data
