from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from ..models import AuditEntry, Machine, Mold, Part, Recipe, RecipeVersion, User
from .base import PlantTestCase


class RemoveDemoDataTests(PlantTestCase):
    def run_it(self, *args):
        out = StringIO()
        call_command('remove_demo_data', *args, stdout=out)
        return out.getvalue()

    def test_without_apply_nothing_changes(self):
        before = (Recipe.objects.count(), Mold.objects.count(), Part.objects.count(), User.objects.count())
        text = self.run_it()
        self.assertIn('Nothing was changed', text)
        self.assertEqual(before, (Recipe.objects.count(), Mold.objects.count(), Part.objects.count(), User.objects.count()))

    def test_removes_untouched_demo_data_and_keeps_what_people_changed(self):
        edited = Recipe.objects.first()
        v = edited.versions.order_by('-v').first()
        RecipeVersion.objects.create(recipe=edited, v=v.v + 1, status='draft', rows=v.rows, created_by='someone')
        live = Machine.objects.get(id='J10-30')
        live.telemetry_at, live.cycle, live.tool = timezone.now(), 22.4, 'M1056'
        live.save()
        Machine.objects.filter(id='J10-25').update(progress=93, cycle=31.54)

        self.run_it('--apply')

        self.assertEqual(list(Recipe.objects.values_list('id', flat=True)), [edited.id])
        self.assertTrue(Mold.objects.filter(no=edited.mold).exists())  # still used by the kept recipe
        self.assertTrue(Part.objects.filter(part_no=edited.part_no).exists())
        self.assertLess(Mold.objects.count(), 50)
        quiet = Machine.objects.get(id='J10-25')
        self.assertEqual((quiet.progress, quiet.cycle, quiet.status, quiet.name, quiet.model), (0, None, 'off', 'FANUC J10-25', ''))
        live = Machine.objects.get(id='J10-30')
        self.assertEqual((live.cycle, live.tool), (22.4, 'M1056'))  # real live values stay
        self.assertTrue(AuditEntry.objects.filter(text__startswith='Demo data removed').exists())
        self.assertTrue(User.objects.filter(username='operator').exists())  # logins only with --users

    def test_users_keeps_the_last_admin_and_changed_passwords(self):
        op = User.objects.get(username='operator')
        op.set_password('a-real-password-1')
        op.save()
        self.run_it('--apply', '--users')
        self.assertEqual(sorted(User.objects.values_list('username', flat=True)), ['admin', 'operator'])
