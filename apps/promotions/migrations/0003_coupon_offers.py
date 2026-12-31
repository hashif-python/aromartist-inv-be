from django.db import migrations,models
class Migration(migrations.Migration):
    dependencies=[('promotions','0002_discount_validators')]
    operations=[
        migrations.AddField(model_name='offer',name='requires_coupon',field=models.BooleanField(default=False)),
        migrations.AddField(model_name='offer',name='redemption_limit',field=models.PositiveIntegerField(default=0,help_text='0 means unlimited')),
    ]
