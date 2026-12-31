from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies=[('promotions','0004_single_use_fixed_coupons')]
    operations=[
        migrations.AddField(model_name='offer',name='rule',field=models.CharField(max_length=32,default='STANDARD',choices=[('STANDARD','Standard promotion'),('BUY_50_REWARD_30_50','Buy two 50 ml, get 30/50 ml free'),('SINGLE_ITEM_VOUCHER','Single-product voucher'),('BUY_N_PERCENT_ONE','Buy N, discount one purchased unit')])),
        migrations.AddConstraint(model_name='offer',constraint=models.CheckConstraint(condition=(
            models.Q(rule='STANDARD') |
            models.Q(rule='BUY_50_REWARD_30_50',offer_type='BUY_X_GET_Y',requires_coupon=False,buy_quantity=2,get_quantity=1) |
            models.Q(rule='SINGLE_ITEM_VOUCHER',offer_type='FIXED_DISCOUNT',requires_coupon=True) |
            models.Q(rule='BUY_N_PERCENT_ONE',offer_type='PERCENTAGE_DISCOUNT',requires_coupon=False,buy_quantity__gte=2,get_quantity=1,discount_percentage__gt=0,discount_percentage__lte=100)
        ),name='promotion_rule_valid')),
    ]
