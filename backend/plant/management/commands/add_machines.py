"""Adds machines the collector reports that are not in the machine master yet.

    python manage.py add_machines --dry-run          # show what would be added
    python manage.py add_machines                    # add the plant's list below
    python manage.py add_machines D5-49 J1040        # add these instead
    python manage.py add_machines --auto             # hourly sheet filled from OPC UA

Names are the collector's (as in "Not in the MPCR machine master: …"). A machine that is already there,
punctuation aside, is left as it is, so the command can be run again. No mold or part is set: the
machine takes them from its tool's mold when the tool changes, or they are picked in Machine Master.
Restart euromap_bridge afterwards: it remembers the names it could not match.
"""
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max

from integrations.fanuc.bridge import _norm
from plant.api.views.masters import MACHINE_ID
from plant.models import AuditEntry, Machine

NAMES = """
D15-4 D15-6 D15-7 D15-9 D1511 D1512 D1513 D22-4 D22-6 D25-6 D25-7 D30-1 D30-2 D30-3 D30-4 D35-3 D35-4
D5-05 D5-06 D5-07 D5-08 D5-09 D5-10 D5-11 D5-12 D5-13 D5-14 D5-15 D5-16 D5-17 D5-18 D5-19 D5-20 D5-21
D5-23 D5-24 D5-25 D5-26 D5-27 D5-28 D5-29 D5-30 D5-31 D5-32 D5-33 D5-34 D5-35 D5-36 D5-37 D5-38 D5-39
D5-40 D5-41 D5-42 D5-43 D5-44 D5-45 D5-46 D5-47 D5-48
J10-4 J10-5 J10-6 J10-7 J10-8 J10-9 J1010 J1011 J1012 J1013 J1014 J1015 J1016 J1017 J1018 J1019 J1020
J1022 J1023 J1024
J6-26 J6-27 J6-28 J6-29 J6-30 J6-31 J6-32 J6-33 J6-34 J6-35 J6-36 J6-37 J6-38 J6-39
"""


def machine_code(name):
    """J1010 → J10-10, D1511 → D15-11 (the collector leaves the dash out of 5-character names)."""
    hit = re.fullmatch(r'([A-Z]\d\d)(\d\d)', name)
    return f'{hit[1]}-{hit[2]}' if hit else name


class Command(BaseCommand):
    help = 'Add machines the collector reports that are not in the machine master'

    def add_arguments(self, parser):
        parser.add_argument('names', nargs='*', help="Collector names (default: the plant's list)")
        parser.add_argument('--auto', action='store_true', help='Data source Auto (OPC UA); default Manual')
        parser.add_argument('--dry-run', action='store_true', help='Only show what would be added')

    @transaction.atomic
    def handle(self, *args, **o):
        have = {_norm(i): i for i in Machine.objects.values_list('id', flat=True)}
        position = Machine.objects.aggregate(p=Max('position'))['p'] or 0
        added, skipped = [], []
        for name in o['names'] or NAMES.split():
            code = machine_code(name.strip(' ,').upper())
            if not MACHINE_ID.match(code):
                raise CommandError(f'{name} is not a valid machine code; nothing was added.')
            if _norm(code) in have:
                skipped.append(have[_norm(code)])
                continue
            have[_norm(code)] = code
            position += 1
            added.append(Machine(
                id=code, position=position, name=f'FANUC {code}', make='FANUC', status='off',
                data_source='auto' if o['auto'] else 'manual',
            ))
        if not o['dry_run'] and added:
            Machine.objects.bulk_create(added)
            AuditEntry.objects.create(
                by='System', role='Auto', area='Machine master',
                text=f'Added {len(added)} machines from the collector ({added[0].id} … {added[-1].id})',
            )
        self.stdout.write(', '.join(m.id for m in added) or 'Nothing to add.')
        self.stdout.write(f'{"Would add" if o["dry_run"] else "Added"} {len(added)}; already there {len(skipped)}'
                          + (f': {", ".join(skipped)}' if skipped else ''))
