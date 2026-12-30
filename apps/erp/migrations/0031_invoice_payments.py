from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies = [('erp', '0030_remove_legacy_fragrance_defaults')]
    operations = [migrations.AddField(model_name='invoice', name='payments', field=models.JSONField(default=list, blank=True))]
