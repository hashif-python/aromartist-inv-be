from decimal import Decimal
from django.db import migrations, models

def normalize_existing(apps, schema_editor):
    Offer=apps.get_model('promotions','Offer')
    coupons=Offer.objects.using(schema_editor.connection.alias).filter(requires_coupon=True)
    for coupon in coupons.iterator():
        # Keep the original code and all invoice/redemption history. Never invent
        # a rupee value for previously percentage-based or BOGO coupons.
        amount=coupon.discount_amount
        if coupon.offer_type!='FIXED_DISCOUNT' or amount<=0 or amount!=amount.quantize(Decimal('.01')):
            coupon.discount_amount=Decimal(0)
            if coupon.status=='active':
                coupon.status='paused'
        coupon.offer_type='FIXED_DISCOUNT'
        coupon.redemption_limit=1
        coupon.automatic=False
        coupon.repeatable=False
        coupon.discount_percentage=Decimal(0)
        coupon.save(update_fields=['offer_type','redemption_limit','automatic','repeatable','discount_percentage','discount_amount','status'],using=schema_editor.connection.alias)

class Migration(migrations.Migration):
    dependencies=[('promotions','0003_coupon_offers')]
    operations=[
        migrations.RunPython(normalize_existing,migrations.RunPython.noop),
        migrations.AddConstraint(model_name='offer',constraint=models.CheckConstraint(condition=(
            models.Q(requires_coupon=False) |
            models.Q(offer_type='FIXED_DISCOUNT',redemption_limit=1,automatic=False,repeatable=False,discount_percentage=0)
        ),name='promotion_coupon_fixed_single')),
        migrations.AddConstraint(model_name='offer',constraint=models.CheckConstraint(condition=(
            models.Q(requires_coupon=False) | ~models.Q(status='active') | models.Q(discount_amount__gt=0)
        ),name='promotion_active_coupon_positive')),
    ]
