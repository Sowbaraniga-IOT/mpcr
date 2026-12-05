from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('plant', '0007_machine_tool_live_alerts'),
    ]

    operations = [
        migrations.AddField(
            model_name='machine',
            name='live_part',
            field=models.CharField(blank=True, max_length=100),
        ),
    ]
