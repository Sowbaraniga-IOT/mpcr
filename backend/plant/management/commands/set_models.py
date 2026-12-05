"""Sets every machine's ROBOSHOT model from the plant's series list, and its clamp tonnage with it.

    python manage.py set_models                          # only shows what would happen
    python manage.py set_models --apply                  # does it
    python manage.py set_models --apply --keep-tonnage   # models only

The tonnage is the number in the model name (α-S100iB and S-2000i100B are 100 t machines).
"""
import re

from django.core.management.base import BaseCommand
from django.db import transaction

from integrations.fanuc.bridge import _norm
from plant.models import AuditEntry, Machine

SERIES = {
    'α-S50iA': 'D5-05 D5-06 D5-07 D5-08 D5-09 D5-10 D5-11 D5-12 D5-13 D5-14',
    'α-S50iB': 'D5-15 D5-16 D5-17 D5-18 D5-19 D5-20 D5-21 D5-22 D5-23 D5-24 D5-25 D5-26 D5-27 D5-28 D5-29 D5-30 '
               'D5-31 D5-32 D5-33 D5-34 D5-35 D5-36 D5-37 D5-38 D5-39 D5-40 D5-41 D5-42 D5-43 D5-44 D5-45 D5-46 '
               'D5-47 D5-48',
    'α-S100iA': 'J1018 J1019 J1020 J1021 J1022 J1023',
    'α-S100iB': 'J1024 J1025 J1026 J1027 J1028 J1029 J1030 J1031 J1032 J1033 J1034 J1035 J1036 J1037 J1038 J1039 '
                'J1040 J1041 J1042 J1043 J1044 J1045 J1046',
    'α-S130iA': 'D13-2',
    'α-S150iA': 'D15-5 D15-6',
    'α-S150iB': 'D15-7 D15-8 D15-9 D1510 D1511 D1512 D1513',
    'α-S220iA': 'D22-4 D22-5 D22-6',
    'α-S250iA': 'D25-4 D25-5',
    'α-S250iB': 'D25-6 D25-7',
    'α-S300iA': 'D35-3',
    'α-S300iB': 'D30-1 D30-2 D30-3 D30-4 D35-4',
    'S-2000i50A': 'J6-23 J6-24 J6-25',
    'S-2000i50B': 'J6-26 J6-27 J6-28 J6-29 J6-30 J6-31 J6-32 J6-33 J6-34 J6-35 J6-36 J6-37 J6-38 J6-39',
    'S-2000i100': 'J1013 J1015 J1016',
    'S-2000i100A': 'J10-1 J10-2 J10-3',
    'S-2000i100B': 'J10-4 J10-5 J10-6 J10-7 J10-8 J10-9 J1010 J1011 J1012 J1014 J1017',
    'S-2000i150B': 'D15-4',
}


def tonnage(series):
    return int(re.search(r'(?:2000i|α-S)(\d+)', series)[1])


class Command(BaseCommand):
    help = 'Set ROBOSHOT models (and tonnage) from the plant series list'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Do it (default: only show)')
        parser.add_argument('--keep-tonnage', action='store_true', help='Leave the clamp tonnage as it is')

    @transaction.atomic
    def handle(self, *args, **o):
        by_name = {_norm(m.id): m for m in Machine.objects.select_for_update()}
        done, missing = [], []
        for series, names in SERIES.items():
            here = []
            for name in names.split():
                m = by_name.get(_norm(name))
                if not m:
                    missing.append(name)
                    continue
                m.make, m.model = 'FANUC', f'ROBOSHOT {series}'
                if not o['keep_tonnage']:
                    m.clamp = tonnage(series)
                here.append(m)
            done += here
            # plain "a": a Windows console may not be able to print α
            self.stdout.write(f'ROBOSHOT {series.replace("α", "a"):<12} {tonnage(series):>3} t  {len(here):>3} machines')
        rest = sorted(m.id for m in by_name.values() if m not in done and m.active)
        self.stdout.write(f'\nMapped {len(done)}')
        if missing:
            self.stdout.write(self.style.WARNING(f'In the series list but not in Machine Master, skipped ({len(missing)}): {", ".join(missing)}'))
        if rest:
            self.stdout.write(self.style.WARNING(f'Active, but not in the series list, left as they are ({len(rest)}): {", ".join(rest)}'))
        if not o['apply']:
            self.stdout.write(self.style.WARNING('Nothing was changed. Run again with --apply to do it.'))
            return
        Machine.objects.bulk_update(done, ['make', 'model', 'clamp'])
        AuditEntry.objects.create(by='System', role='Auto', area='Machine master', text=f'Models set for {len(done)} machines from the ROBOSHOT series list')
        self.stdout.write(self.style.SUCCESS('Done.'))
