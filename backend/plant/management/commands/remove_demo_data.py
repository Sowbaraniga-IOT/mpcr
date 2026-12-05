"""Removes the demo data that `manage.py seed` put in (plant/fixtures/seed.json).

    python manage.py remove_demo_data                  # only shows what would happen
    python manage.py remove_demo_data --apply          # does it
    python manage.py remove_demo_data --apply --users  # also deletes the demo logins (see below)

Only what is still exactly as the demo file left it is touched. Anything people have changed since
is kept and listed, so it can be checked by hand:
  * Demo recipes whose versions are untouched are deleted. A recipe someone edited, or added a
    version to, is kept.
  * Demo molds and parts with their demo description / name are deleted, unless a kept recipe or
    a kept mold still uses them.
  * Machines are kept (the machine list is set by `set_machines`). Their demo values are cleared:
    the made-up last-shot values of a machine that never sent live data, the progress bar, and the
    demo name, model, line, mold and part where those were never changed.
  * --users: the demo logins (viewer, operator, supervisor, manager, admin) that still have their
    demo password <username>@2026 are deleted. The last active Admin is never deleted.
Readings, deviations, the shift master and the audit trail are not touched.
Restart euromap_bridge afterwards.
"""
import json

from django.core.management.base import BaseCommand
from django.db import transaction

from plant.models import AuditEntry, Machine, Mold, Part, Recipe, User

from .seed import FIXTURE

# Machine fields the demo file sets, with what they go back to.
# Demo machine text fields cleared while unchanged: field → its key in seed.json.
MASTER_RESET = {'model': 'model', 'line': 'line', 'mold': 'mold', 'part_no': 'partNo', 'part_name': 'partName'}
LIVE = ['cycle', 'cushion', 'injection', 'peak_pressure', 'recovery']


def untouched(recipe, seeded):
    have = sorted(((v.v, v.rows, v.created_by, v.created_at and v.created_at.isoformat()) for v in recipe.versions.all()), key=lambda x: x[0])
    want = sorted(((v['v'], v['rows'], v['createdBy'], v['createdAt']) for v in seeded['versions']), key=lambda x: x[0])
    return have == want


class Command(BaseCommand):
    help = 'Remove the demo data loaded by `seed` (only what is still unchanged)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Do it (default: only show)')
        parser.add_argument('--users', action='store_true', help='Also delete the demo logins that still have their demo password')

    @transaction.atomic
    def handle(self, *args, **o):
        seed = json.loads(FIXTURE.read_text(encoding='utf-8'))

        # Recipes
        seeded = {r['id']: r for r in seed['recipes']}
        recipes = list(Recipe.objects.filter(id__in=seeded).prefetch_related('versions'))
        drop_recipes = [r for r in recipes if untouched(r, seeded[r.id])]
        kept_recipes = [r for r in recipes if r not in drop_recipes]
        remaining = Recipe.objects.exclude(id__in=[r.id for r in drop_recipes])
        used_molds = set(remaining.values_list('mold', flat=True))
        used_parts = set(remaining.values_list('part_no', flat=True))

        # Molds, then parts (a kept mold keeps its part)
        seeded_molds = {m['no']: m for m in seed['molds']}
        molds = list(Mold.objects.filter(no__in=seeded_molds))
        drop_molds = [m for m in molds if m.description == seeded_molds[m.no].get('description', '') and m.no not in used_molds]
        kept_molds = [m for m in molds if m not in drop_molds]
        used_parts |= set(Mold.objects.exclude(no__in=[m.no for m in drop_molds]).values_list('part_no', flat=True))
        seeded_parts = {p['partNo']: p for p in seed['parts']}
        parts = list(Part.objects.filter(part_no__in=seeded_parts))
        drop_parts = [p for p in parts if p.part_name == seeded_parts[p.part_no].get('partName', '') and p.part_no not in used_parts]
        kept_parts = [p for p in parts if p not in drop_parts]

        # Machines: clear the demo values still in place
        seeded_machines = {m['id']: m for m in seed['machines']}
        machine_changes = {}
        for m in Machine.objects.all():
            fields = {}
            if m.progress:
                fields['progress'] = 0  # only the demo data and the simulator set it
            demo = seeded_machines.get(m.id)
            if demo:
                if m.telemetry_at is None and any(getattr(m, f) is not None for f in LIVE):
                    fields.update({f: None for f in LIVE}, status='off')  # never had live data: the values are made up
                if m.name == demo.get('name'):
                    fields['name'] = f'FANUC {m.id}'
                for f, key in MASTER_RESET.items():
                    if f in ('mold', 'part_no', 'part_name') and m.tool:
                        continue  # the machine reports its tool: the bridge keeps these right
                    if getattr(m, f) and getattr(m, f) == demo.get(key):
                        fields[f] = ''
            if fields:
                machine_changes[m.id] = fields

        # Users
        demo_names = [u['username'] for u in seed['users']]
        demo_users = [u for u in User.objects.filter(username__in=demo_names) if u.check_password(f'{u.username}@2026')]
        drop_users = []
        if o['users']:
            admins = set(User.objects.filter(role='Admin', status='active', can_login=True).values_list('username', flat=True))
            for u in demo_users:
                if u.role == 'Admin' and not (admins - {u.username}):
                    continue  # the last admin who can sign in
                drop_users.append(u)
                admins.discard(u.username)

        self.show('Demo recipes deleted', [r.id for r in drop_recipes])
        self.show('Demo recipes KEPT (changed since, check them by hand)', [r.id for r in kept_recipes])
        self.show('Demo molds deleted', [m.no for m in drop_molds])
        self.show('Demo molds KEPT (changed, or used by a kept recipe)', [m.no for m in kept_molds])
        self.show('Demo parts deleted', [p.part_no for p in drop_parts])
        self.show('Demo parts KEPT (changed, or used by a kept recipe / mold)', [p.part_no for p in kept_parts])
        self.show('Machines with demo values cleared', [f'{k} ({", ".join(v)})' for k, v in machine_changes.items()])
        self.show('Demo logins still on their demo password <username>@2026', [u.username for u in demo_users])
        if o['users']:
            self.show('Demo logins deleted', [u.username for u in drop_users])
        elif demo_users:
            self.stdout.write('  Change their passwords, or run with --users to delete them.')

        if not o['apply']:
            self.stdout.write(self.style.WARNING('\nNothing was changed. Run again with --apply to do it.'))
            return

        Recipe.objects.filter(id__in=[r.id for r in drop_recipes]).delete()  # their versions go with them
        Mold.objects.filter(no__in=[m.no for m in drop_molds]).delete()
        Part.objects.filter(part_no__in=[p.part_no for p in drop_parts]).delete()
        for mid, fields in machine_changes.items():
            Machine.objects.filter(id=mid).update(**fields)
        User.objects.filter(pk__in=[u.pk for u in drop_users]).delete()
        AuditEntry.objects.create(
            by='System', role='Auto', area='Machine master',
            text=f'Demo data removed: {len(drop_recipes)} recipes, {len(drop_molds)} molds, {len(drop_parts)} parts, '
                 f'{len(machine_changes)} machines cleared, {len(drop_users)} logins',
        )
        self.stdout.write(self.style.SUCCESS('\nDone. Restart euromap_bridge.'))

    def show(self, title, items):
        self.stdout.write(f'\n{title}: {len(items)}')
        if items:
            self.stdout.write('  ' + ', '.join(sorted(items)))
