from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('plant', '0008_machine_live_part'),
    ]

    operations = [
        migrations.AddField(
            model_name='parameterlog',
            name='auto_tries',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
