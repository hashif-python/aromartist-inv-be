from django.db import migrations

CODES=('sales.offer.view','sales.offer.create','sales.offer.edit','sales.offer.delete')

def seed(apps,schema_editor):
    Permission=apps.get_model('accounts','Permission')
    for code in CODES:
        Permission.objects.using(schema_editor.connection.alias).get_or_create(
            code=code,defaults={'module':'sales','resource':'sales.offer','action':code.rsplit('.',1)[1]}
        )

class Migration(migrations.Migration):
    dependencies=[('accounts','0007_organization_defaultbranch_and_more')]
    operations=[migrations.RunPython(seed,migrations.RunPython.noop)]
