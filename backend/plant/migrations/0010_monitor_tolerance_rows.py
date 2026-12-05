"""Monitor rows for the machine's process-monitor tolerances (upper / lower tol set value of cushion,
injection time, peak pressure and recovery time): added to every existing recipe version, blank
(no standard, so nothing is checked) and shown on the sheet."""
from django.db import migrations

CODES = ['MON_CUSH_UT', 'MON_CUSH_LT', 'MON_INJT_UT', 'MON_INJT_LT',
         'MON_PEAKP_UT', 'MON_PEAKP_LT', 'MON_RCVT_UT', 'MON_RCVT_LT']


def add_rows(apps, schema_editor):
    RecipeVersion = apps.get_model('plant', 'RecipeVersion')
    for v in RecipeVersion.objects.all():
        rows = list(v.rows or [])
        have = {r.get('code') for r in rows}
        new = [{'code': c, 'check': 'EXACT', 'lower': None, 'std': None, 'upper': None, 'applies': True}
               for c in CODES if c not in have]
        if new:
            v.rows = rows + new
            v.save(update_fields=['rows'])


def remove_rows(apps, schema_editor):
    RecipeVersion = apps.get_model('plant', 'RecipeVersion')
    for v in RecipeVersion.objects.all():
        rows = [r for r in (v.rows or []) if r.get('code') not in CODES]
        if len(rows) != len(v.rows or []):
            v.rows = rows
            v.save(update_fields=['rows'])


class Migration(migrations.Migration):

    dependencies = [
        ('plant', '0009_parameterlog_auto_tries'),
    ]

    operations = [
        migrations.RunPython(add_rows, remove_rows),
    ]
