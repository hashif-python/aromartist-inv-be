from django.db import models
from apps.erp.models import TenantModel, Product, Location, Invoice, money

class Offer(TenantModel):
    TYPES=[('BUY_X_GET_Y','Buy X Get Y'),('PERCENTAGE_DISCOUNT','Percentage discount'),('FIXED_DISCOUNT','Fixed discount')]
    RULES=[('STANDARD','Standard promotion'),('BUY_50_REWARD_30_50','Buy two 50 or 100 ml, get eligible bottle free'),('SINGLE_ITEM_VOUCHER','Single-product voucher'),('BUY_N_PERCENT_ONE','Buy N, discount one purchased unit')]
    rule=models.CharField(max_length=32,choices=RULES,default='STANDARD')
    name=models.CharField(max_length=160)
    code=models.CharField(max_length=50)
    description=models.TextField(blank=True)
    offer_type=models.CharField(max_length=40,choices=TYPES)
    status=models.CharField(max_length=12,choices=[('draft','Draft'),('active','Active'),('paused','Paused'),('archived','Archived')],default='draft')
    starts_at=models.DateTimeField(null=True,blank=True)
    ends_at=models.DateTimeField(null=True,blank=True)
    buy_quantity=models.PositiveIntegerField(default=1)
    get_quantity=models.PositiveIntegerField(default=1)
    discount_percentage=models.DecimalField(max_digits=6,decimal_places=2,default=0)
    discount_amount=money()
    repeatable=models.BooleanField(default=True)
    automatic=models.BooleanField(default=True)
    requires_coupon=models.BooleanField(default=False)
    redemption_limit=models.PositiveIntegerField(default=0,help_text="0 means unlimited")
    priority=models.IntegerField(default=0)
    products=models.ManyToManyField(Product,blank=True,related_name='offers')
    branches=models.ManyToManyField(Location,blank=True,related_name='offers')
    class Meta:
        constraints=[
            models.UniqueConstraint(fields=['organization','code'],name='promotion_code_org'),
            models.CheckConstraint(condition=(
                models.Q(rule='STANDARD') |
                models.Q(rule='BUY_50_REWARD_30_50',offer_type='BUY_X_GET_Y',requires_coupon=False,buy_quantity=2,get_quantity=1) |
                models.Q(rule='SINGLE_ITEM_VOUCHER',offer_type='FIXED_DISCOUNT',requires_coupon=True) |
                models.Q(rule='BUY_N_PERCENT_ONE',offer_type='PERCENTAGE_DISCOUNT',requires_coupon=False,buy_quantity__gte=2,get_quantity=1,discount_percentage__gt=0,discount_percentage__lte=100)
            ),name='promotion_rule_valid'),
            models.CheckConstraint(condition=(
                models.Q(requires_coupon=False) |
                models.Q(offer_type='FIXED_DISCOUNT',redemption_limit=1,automatic=False,repeatable=False,discount_percentage=0)
            ),name='promotion_coupon_fixed_single'),
            models.CheckConstraint(condition=(
                models.Q(requires_coupon=False) | ~models.Q(status='active') | models.Q(discount_amount__gt=0)
            ),name='promotion_active_coupon_positive'),
        ]
    def __str__(self): return self.name

class Redemption(TenantModel):
    offer=models.ForeignKey(Offer,on_delete=models.PROTECT)
    invoice=models.ForeignKey(Invoice,on_delete=models.PROTECT,related_name='offer_redemptions')
    discount=money()
    snapshot=models.JSONField(default=dict)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['offer','invoice'],name='promotion_once_per_invoice')]
