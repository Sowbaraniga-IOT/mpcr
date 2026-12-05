"""Sets every machine's bay from the plant's machine groups, and its data source to Auto (OPC UA).

    python manage.py set_bays              # only shows what would happen
    python manage.py set_bays --apply      # does it
    python manage.py set_bays --apply --keep-source   # bays only

Bay is a number, so an extension has its bay's number; the group's full name goes in Line, where the
dashboard can filter on it ("Bay 1" and "Bay 1 Extension" are both bay 1).
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from integrations.fanuc.bridge import _norm
from plant.models import AuditEntry, Machine

GROUPS = [  # (line, bay, machines)
    ('Bay 1', 1, 'J1024 J1025 J1026 J1027 J1028 J1029 J1030 J1018 J1019 J1013 J1015 J1016 J1020 J1022 J1023 '
                 'J1011 J1012 J1039 J10-4 J10-5 J10-6 J10-7 J10-8 J1017'),
    ('Bay 1 Extension', 1, 'J1040 J1041 J1042 J1043 J1044 J1045 J1046 D5-15 D5-16 D5-17 D5-18 D5-19 D5-20 D5-21 D5-22'),
    ('Bay 2', 2, 'J1031 J1032 J1033 J1034 J1035 J1036 J1037 J1038 J6-26 J6-27 J6-28 J6-29 J6-30 J6-31 J6-32 J6-33 '
                 'J6-34 J6-35 J6-36 J6-37 J6-38 J6-39'),
    ('Bay 4', 4, 'D5-05 D5-06 D5-07 D5-08 D5-09 D5-10 D5-11 D5-12 D5-13 D5-14 D5-47 D5-48'),
    ('Bay 4 Extension', 4, 'D5-23 D5-24 D5-25 D5-26 D5-27 D5-28 D5-29 D5-30 D5-31 D5-32'),
    ('Bay 5', 5, 'J10-9 J1014 J1010 D5-33 D5-35 D5-37 D5-36 D5-39 D5-38 D5-41 D5-40 D5-34 D5-45 D5-42 D5-44 D5-43 D5-46'),
    ('Bay 6', 6, 'D30-1 D30-2 D30-3 D22-6 D22-4 D35-3 D30-4 D15-6 D15-9 D15-7 D15-4 D1511 D1512 D1513'),
    ('Bay 7', 7, 'D25-7 D35-4 D25-6'),
]


class Command(BaseCommand):
    help = 'Set bays from the plant machine groups and the data source to Auto (OPC UA)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Do it (default: only show)')
        parser.add_argument('--keep-source', action='store_true', help='Leave the data source as it is')

    @transaction.atomic
    def handle(self, *args, **o):
        by_name = {_norm(m.id): m for m in Machine.objects.select_for_update()}
        done, missing, switched = [], [], 0
        for line, bay, names in GROUPS:
            here = []
            for name in names.split():
                m = by_name.get(_norm(name))
                if not m:
                    missing.append(name)
                    continue
                m.line, m.bay = line, bay
                if not o['keep_source'] and m.data_source != 'auto':
                    m.data_source = 'auto'
                    switched += 1
                here.append(m)
            done += here
            self.stdout.write(f'{line:<16} bay {bay}  {len(here):>3} machines')
        rest = sorted(m.id for m in by_name.values() if m not in done and m.active)
        self.stdout.write(f'\nMapped {len(done)}; Manual -> Auto: {switched}')
        if missing:
            self.stdout.write(self.style.WARNING(f'Not in Machine Master ({len(missing)}): {", ".join(missing)}'))
        if rest:
            self.stdout.write(self.style.WARNING(f'Active, but in no group, left as they are ({len(rest)}): {", ".join(rest)}'))
        if not o['apply']:
            self.stdout.write(self.style.WARNING('Nothing was changed. Run again with --apply to do it.'))
            return
        Machine.objects.bulk_update(done, ['line', 'bay', 'data_source'])
        AuditEntry.objects.create(
            by='System', role='Auto', area='Machine master',
            text=f'Bays set for {len(done)} machines; {switched} switched from Manual to Auto (OPC UA)',
        )
        self.stdout.write(self.style.SUCCESS('Done.'))
