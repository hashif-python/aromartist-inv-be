from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("erp", "0031_invoice_payments")]

    operations = [
        migrations.AddField(
            model_name="product",
            name="formulaNo",
            field=models.CharField(blank=True, default="", max_length=60),
        ),
    ]
