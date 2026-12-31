from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies=[('promotions','0005_retail_offer_rules')]
    operations=[
        migrations.AlterField(model_name='offer',name='rule',field=models.CharField(max_length=32,default='STANDARD',choices=[
            ('STANDARD','Standard promotion'),
            ('BUY_50_REWARD_30_50','Buy two 50 or 100 ml, get eligible bottle free'),
            ('SINGLE_ITEM_VOUCHER','Single-product voucher'),
            ('BUY_N_PERCENT_ONE','Buy N, discount one purchased unit'),
        ])),
    ]
