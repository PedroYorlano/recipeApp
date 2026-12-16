"""Pasa las unidades de los ingredientes ya guardados a su forma preferida ("cucharada" → "cda")."""
from django.db import migrations

from recetas.units import preferred_unit


def normalizar(apps, schema_editor):
    Ingredient = apps.get_model('recetas', 'Ingredient')
    cambiados = []
    for ingredient in Ingredient.objects.exclude(unit='').only('id', 'unit').iterator(chunk_size=2000):
        unit = preferred_unit(ingredient.unit)
        if unit != ingredient.unit:
            ingredient.unit = unit
            cambiados.append(ingredient)
    Ingredient.objects.bulk_update(cambiados, ['unit'], batch_size=1000)


class Migration(migrations.Migration):

    dependencies = [
        ('recetas', '0023_tope_de_gondolas_por_usuario'),
    ]

    operations = [
        migrations.RunPython(normalizar, migrations.RunPython.noop),
    ]
