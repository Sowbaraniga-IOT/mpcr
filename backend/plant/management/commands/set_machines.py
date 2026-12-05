"""Makes the machine master hold exactly the plant's machines listed below.

    python manage.py set_machines                        # only shows what would happen
    python manage.py set_machines --apply                # does it
    python manage.py set_machines --apply --delete-logs  # also deletes removed machines that have logs

A listed machine that exists (punctuation aside: J1025 is J10-25) keeps its settings, standards and logs
and is switched Active. A missing one is added. Any other machine is deleted; if it has parameter logs
it is only switched off (hidden from the dashboard), unless --delete-logs is given, which deletes its
readings and deviations for good. Recipes and users' machine-access lists are never touched.
Restart euromap_bridge afterwards. Don't run `seed` again: it may bring its sample machines back.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Max

from integrations.fanuc.bridge import _norm
from plant.models import AuditEntry, Machine, MachineImage

from .add_machines import machine_code

NAMES = """
D5-23 D30-4 D5-32 D1511 D1512 D1513 D15-6 D15-7 D15-9 D22-4 D22-6 D25-6 D25-7 D30-1 D30-2 D30-3 D35-3 D35-4
D5-05 D5-06 D5-07 D5-08 D5-09 D5-10 D5-11 D5-12 D5-13 D5-14 D5-15 D5-16 D5-17 D5-18 D5-19 D5-20 D5-21 D5-22
J1010 J1011 J1012 J1013 J1014 J1015 J1016 J1018 J1019 J1020 J1022 J1023 J1024 J1025 J1026 J1027 J1028 J1029
J1030 J1031 J1032 J1033 J1034 J1035 J1036 J1037 J1038 J1039 J10-4 J1040 J1041 J1042 D5-24 D5-25 D5-26 D5-27
D5-28 J1043 J1044 J1045 J1046 J10-5 J10-6 J10-7 J10-8 J10-9 J6-26 J6-27 J6-28 J6-29 J6-30 J6-31 J6-32 J6-33
J6-34 J6-35 J6-36 J6-37 J6-38 J6-39 D5-29 D5-30 D5-31 D5-33 D5-34 D5-35 D5-36 D5-37 D5-38 D5-39 D5-40 D5-41
D15-4 D5-46 D5-45 D5-44 D5-43 D5-42 D5-47 D5-48 J1017
"""


class Command(BaseCommand):
    help = "Make the machine master hold exactly the plant's machine list"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Do it (default: only show)')
        parser.add_argument('--delete-logs', action='store_true', help='Also delete removed machines that have parameter logs, with those logs')

    @transaction.atomic
    def handle(self, *args, **o):
        wanted = {_norm(n): machine_code(n) for n in NAMES.split()}
        have = list(Machine.objects.select_for_update())
        found = {_norm(m.id) for m in have}
        keep = [m for m in have if _norm(m.id) in wanted]
        new = [code for key, code in wanted.items() if key not in found]
        extra = [m for m in have if _norm(m.id) not in wanted]
        logged = [m for m in extra if m.logs.exists()]
        delete = extra if o['delete_logs'] else [m for m in extra if m not in logged]
        off = [] if o['delete_logs'] else logged

        self.show('Kept', [m.id for m in keep])
        self.show('Added', new)
        self.show('Deleted', [m.id for m in delete if m not in logged])
        if o['delete_logs']:
            self.show('Deleted WITH their parameter logs', [m.id for m in logged])
        else:
            self.show('Switched off (they have parameter logs)', [m.id for m in off])
        self.stdout.write(f'\nActive machines afterwards: {len(keep) + len(new)} (in the list: {len(wanted)})')
        if not o['apply']:
            self.stdout.write(self.style.WARNING('Nothing was changed. Run again with --apply to do it.'))
            return

        position = Machine.objects.aggregate(p=Max('position'))['p'] or 0
        MachineImage.objects.filter(scope='machine', key__in=[m.id for m in delete]).delete()
        Machine.objects.filter(id__in=[m.id for m in delete]).delete()
        Machine.objects.filter(id__in=[m.id for m in off]).update(active=False, live_alerts={})
        Machine.objects.filter(id__in=[m.id for m in keep]).update(active=True)
        Machine.objects.bulk_create([
            Machine(id=code, position=position + i, name=f'FANUC {code}', make='FANUC', status='off', data_source='manual')
            for i, code in enumerate(new, 1)
        ])
        AuditEntry.objects.create(
            by='System', role='Auto', area='Machine master',
            text=f'Machine list set: {len(keep)} kept, {len(new)} added, {len(delete)} deleted, {len(off)} switched off',
        )
        self.stdout.write(self.style.SUCCESS('Done. Restart euromap_bridge.'))

    def show(self, title, ids):
        self.stdout.write(f'\n{title}: {len(ids)}')
        if ids:
            self.stdout.write('  ' + ', '.join(sorted(ids)))
