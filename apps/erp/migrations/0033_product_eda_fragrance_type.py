from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("erp", "0032_product_formula_no")]

    operations = [
        migrations.AlterField(
            model_name="product",
            name="fragranceType",
            field=models.CharField(
                blank=True, default="", max_length=20,
                choices=[
                    ("PARFUM", "Parfum / Extrait"),
                    ("EDP", "Eau de Parfum"),
                    ("EDT", "Eau de Toilette"),
                    ("EDC", "Eau de Cologne"),
                    ("EAU_FRAICHE", "Eau Fraiche"),
                    ("EDA", "EDA (Aroma Special)"),
                ],
            ),
        ),
    ]
