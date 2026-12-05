"""Why was an hour not recorded automatically? Read-only: nothing is changed.

    python manage.py check_hourly                    # today's production date
    python manage.py check_hourly --date 2026-11-25
    python manage.py check_hourly --machine J10-30   # one machine only

An hour is filled from the collector's hourly snapshot only if, at that moment (minute 55), the bridge
received it and the machine was Active, Data source = Auto (OPC UA) and running. The status of past
hours is not kept, so the status shown is the present one.
"""
from datetime import date as Date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from plant.models import Machine, ParameterLog, slot_key, slot_label
from plant.services import logic

LIVE_MINUTES = 5


class Command(BaseCommand):
    help = 'Show which hours were recorded automatically, and why a machine is skipped'

    def add_arguments(self, parser):
        parser.add_argument('--date', help='Production date, YYYY-MM-DD (default: today)')
        parser.add_argument('--machine', help='Only this machine')

    def handle(self, *args, **o):
        now = logic.local_now()
        today = logic.production_date(now)
        try:
            day = Date.fromisoformat(o['date']) if o['date'] else today
        except ValueError:
            raise CommandError('--date must be YYYY-MM-DD')
        slots = logic.plant_slots(logic.active_shifts(), logic.shift_rules())
        if day == today:
            slots = [s for s in slots if s <= logic.shift_hour(now)]
        elif day > today:
            slots = []
        logs = {x.machine_id: x for x in ParameterLog.objects.filter(date=day)}
        machines = Machine.objects.all()
        if o['machine']:
            machines = machines.filter(id=o['machine'])
            if not machines:
                raise CommandError(f'{o["machine"]} is not in the machine master')

        self.stdout.write(f'Production date {day}. Reading times so far: {len(slots)}\n')
        reasons, per_slot = {}, {s: 0 for s in slots}
        for m in machines:
            log = logs.get(m.id)
            got = [s for s in slots if log and slot_key(s) in log.recorded]
            for s in got:
                per_slot[s] += 1
            live = m.telemetry_at and (timezone.now() - m.telemetry_at).total_seconds() < LIVE_MINUTES * 60
            why = (
                'Inactive in Machine Master' if not m.active
                else 'Data source is MANUAL (switch to Auto in Machine Master)' if m.data_source != 'auto'
                else 'Auto, but no live data from the collector now' if not live
                else f'Auto, live, but not running now (status {m.status})' if m.status != 'run'
                else 'Auto, live and running (will be recorded at minute 55)'
            )
            reasons.setdefault(why, []).append(m.id)
            if o['machine']:
                self.stdout.write(f'{m.id}: recorded {", ".join(slot_label(s) for s in got) or "nothing"}')

        self.stdout.write('1. Machines by present state')
        for why, ids in sorted(reasons.items(), key=lambda x: -len(x[1])):
            self.stdout.write(f'   {len(ids):>4}  {why}')
            self.stdout.write(f'         {", ".join(ids)}')
        self.stdout.write('\n2. Machines recorded in each hour')
        for s in slots:
            note = '' if per_slot[s] else '   <- none: bridge, collector or broker was not working at that snapshot, or nothing was running'
            self.stdout.write(f'   {slot_label(s)}  {per_slot[s]:>4}{note}')
