"""Feeds MPCR from the plant's existing EUROMAP 77 collector (OPC UA → MQTT).

The collector already holds the OPC UA sessions to the FANUC gateway; MPCR only listens to
what it publishes, so the gateway never sees a second client. Each message names the machine
by its UserMachineName (e.g. "J1030"); that is matched to the MPCR machine whose id is the same
apart from punctuation and case ("J10-30"). FANUC_MACHINE_MAP in the settings can pin names
that don't match that way: "J1030=J10-30,IMM_FANUC_ROBOSHOT0005=J10-31".

On every message (continuous):

* Tool change – when the machine reports another tool (Jobs.ActiveJob.ProductionDatasetName),
  MPCR notifies, logs it in the audit trail, and switches the machine to that tool's standards:
  the mold whose number is the tool name (and its part), so the matching parameter master applies.
* Live monitoring – every FANUC_LIVE_CHECK_SECONDS the machine's current values are checked
  against those standards. A parameter outside its limits for FANUC_LIVE_CONFIRM_SECONDS becomes
  a live alert on the dashboard and a notification (again at most every FANUC_LIVE_REPEAT_MINUTES).

Machines whose data source is "Auto (OPC UA)" also get their parameter sheet filled (recorded by
"opc-ua"); the recipe checks then open deviations as usual. When:

* FANUC_AUTO_LOG_AT=snapshot (default) – from the collector's hourly snapshot (<topic>/hourly,
  minute 55): record_snapshot() writes it into the coming reading slot, e.g. 06:55 → 07:00.
* FANUC_AUTO_LOG_AT=slot – at each reading time, record_due() writes the slot from the latest values
  (for a collector without snapshots, such as the plant's own).

A running machine (automatic / semi-automatic) gets both kinds of values logged: the cycle *event*
values (each shot's actuals) and the *variables* (settings, last cycle time). An idle machine or one
in maintenance (setup) shoots no cycles, so only its variables are logged (marked idle / maint); if
it starts running within the retry time, the hour is completed with the event values too. Alarm and
off are not logged.

Retry: if an hour could not be filled (no snapshot, no fresh data, machine not running), record_due()
keeps trying from the latest values for FANUC_RETRY_MINUTES (10) after the reading time, in both
modes. Each try is kept on the sheet (ParameterLog.auto_tries): from when and until when it was
tried, why it failed, and when the values were got, if they were.
"""
import re
import threading
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from .euromap77 import from_collector, machine_limits, machine_sets, readings

STALE_SECONDS = 300  # collector data older than this is not written to the sheet (the collector resends every minute)
MIN_WINDOW_MINUTES = 5  # how long after a reading time it may still be filled, at least
RETRY_MINUTES = 10  # how long after a reading time a missing hour is retried (FANUC_RETRY_MINUTES)
LOGGED_STATUSES = ('run', 'idle', 'maint')  # run: event + variable values; idle / maint: variables only
STATUS_TEXT = {'idle': 'machine idle', 'maint': 'machine in maintenance', 'alarm': 'machine in alarm', 'off': 'machine off'}
ROWS_SECONDS = 60  # how long a machine's standards are cached for live monitoring (a tool change clears it)


def setting(name, default):
    return getattr(settings, name, default)


def _text(v):
    return v.strip() if isinstance(v, str) and v.strip() else None


def _part(data):
    """The part number the machine reports: Part_Number or ProductName, a text or a list of texts
    (e.g. ['MSI61854650         '] → 'MSI61854650')."""
    for v in (data.get('Part_Number'), data.get('ProductName')):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            if _text(x):
                return _text(x)
    return None


def _norm(name):
    return re.sub(r'[^0-9A-Z]', '', str(name).upper())


def explicit_map():
    """FANUC_MACHINE_MAP as {normalised collector name or machine node: MPCR id}."""
    raw = getattr(settings, 'FANUC_MACHINE_MAP', '') or ''
    pairs = (p.split('=', 1) for p in raw.split(',') if '=' in p)
    return {_norm(k): v.strip() for k, v in pairs if k.strip() and v.strip()}


class Bridge:
    def __init__(self):
        from plant.models import Machine

        self.Machine = Machine
        self.pinned = explicit_map()
        self.by_name = {}
        self.unmatched = set()
        self.latest = {}  # MPCR id → (time.monotonic(), collector data) of the last message
        self.lock = threading.Lock()  # MQTT messages arrive on paho's thread, record_due() runs on another
        self.tools = {}  # MPCR id → tool last seen (saves a query per message)
        self.parts = {}  # MPCR id → part number last seen
        self.synced = {}  # MPCR id → (tool, part) the machine master was last matched to
        self.checked = {}  # MPCR id → time.monotonic() of the last live check
        self.rows = {}  # MPCR id → (time.monotonic(), standards) for live monitoring
        self.out_since = {}  # (MPCR id, key) → time.monotonic() since when it is outside its limits
        self.notified = {}  # (MPCR id, key) → time.monotonic() of its last live notification
        self.refresh()

    def refresh(self):
        """Re-read the machine master (a machine added in MPCR is picked up)."""
        self.by_name = {_norm(mid): mid for mid in self.Machine.objects.values_list('id', flat=True)}

    def machine_for(self, name, node):
        for key in (name, node):
            if key and _norm(key) in self.pinned:
                return self.pinned[_norm(key)]
        return self.by_name.get(_norm(name)) if name else None

    def apply(self, message):
        """Updates the machine a collector message is about. Returns (MPCR id or None, fields)."""
        name, node, fields, _extra = from_collector(message)
        if not name and not node:
            return None, {}
        mid = self.machine_for(name, node)
        if not mid:
            label = name or node
            if label not in self.unmatched:
                self.refresh()
                mid = self.machine_for(name, node)
                if not mid:
                    self.unmatched.add(label)
            if not mid:
                return None, {}
        data = message['data']
        now = time.monotonic()
        with self.lock:
            self.latest[mid] = (now, dict(data))
        tool = _text(data.get('tool'))
        tool_news = bool(tool) and tool != self.tools.get(mid)
        part = _part(data)
        part_news = bool(part) and part != self.parts.get(mid)
        live_due = now - self.checked.get(mid, -1e9) >= setting('FANUC_LIVE_CHECK_SECONDS', 5)
        if not (fields or tool_news or part_news or live_due):
            return mid, {}
        m = self.Machine.objects.filter(id=mid).first()
        if not m:
            return None, {}
        changed = []
        if fields:
            m.set_fields(fields, self.Machine.TELEMETRY_FIELDS)
            m.telemetry_at = timezone.now()
            changed += [self.Machine.FIELD_OF.get(k, k) for k in fields] + ['telemetry_at']
        if tool and tool != m.tool:
            changed += self.tool_changed(m, tool, data)
        self.tools[mid] = m.tool
        if part and part != m.live_part:
            m.live_part = part
            changed.append('live_part')
        self.parts[mid] = m.live_part
        changed += self.sync_master(m)
        if live_due and m.active:
            self.checked[mid] = now
            if self.check_live(m, data):
                changed.append('live_alerts')
        if changed:
            m.save(update_fields=list(dict.fromkeys(changed)))
        return mid, fields

    # ---------- Tool change ----------

    def tool_changed(self, m, tool, data):
        """The machine reports another tool: take its standards, notify, audit. The first tool MPCR
        hears of for a machine is only remembered. Only a machine with an approved recipe for its new
        Machine + Part + Mold notifies; the audit trail ("Mold changed") records every change.
        Returns the changed field names."""
        from plant.models import AuditEntry
        from plant.services import logic

        old = m.tool
        m.tool, m.tool_changed_at = tool, timezone.now()
        changed = ['tool', 'tool_changed_at']
        if not old:
            return changed
        changed += self.take_standards(m, tool, _part(data))
        # New standards: forget the old tool's alerts and start monitoring afresh.
        self.rows.pop(m.id, None)
        for k in [k for k in self.out_since if k[0] == m.id]:
            self.out_since.pop(k)
        m.live_alerts = {}
        changed.append('live_alerts')
        note = self.standards_note(m, tool)
        if logic.has_standards(m):
            logic.notify_event('tool', m.id, 'Tool change', f'{old} → {tool}', note=note, dev_id=f'tool-{m.tool_changed_at:%H%M%S}')
        AuditEntry.objects.create(by='OPC-UA', role='Auto', area='Mold changed', text=f'{m.id}: tool changed {old} → {tool}. {note}')
        return changed

    def take_standards(self, m, tool, part):
        """Point the machine at the tool's mold (mold number = tool name, punctuation and case aside)
        and the part the machine reports, or else the mold's part (a mold may make several parts, so
        the reported one wins when it is in the parts master). A tool or part the masters don't have
        yet is added to them (audited), so a recipe can be made for it. Returns the changed field names."""
        from plant.models import AuditEntry, Mold, Part

        changed = []
        added = []
        if part and not Part.objects.filter(part_no=part).exists():
            Part.objects.create(part_no=part)
            added.append(f'part {part} to the part master')
        mold = next((x for x in Mold.objects.all() if _norm(x.no) == _norm(tool)), None) if tool else None
        if tool and not mold:
            mold = Mold.objects.create(no=tool, part_no=part or '', description='Reported by the machine', machines=[m.id])
            added.append(f'mold {tool} to the mold master')
        elif mold and mold.machines and m.id not in mold.machines:
            mold.machines = [*mold.machines, m.id]  # the mold runs on this machine too
            mold.save(update_fields=['machines'])
        if added:
            AuditEntry.objects.create(by='OPC-UA', role='Auto', area='Mold changed', text=f'{m.id} reports them: added ' + ', '.join(added))
        if mold and m.mold != mold.no:
            m.mold = mold.no
            changed.append('mold')
        found = (part and Part.objects.filter(part_no=part).first()) or (mold and mold.part_no and Part.objects.filter(part_no=mold.part_no).first())
        if found and m.part_no != found.part_no:
            m.part_no, m.part_name = found.part_no, found.part_name or m.part_name
            changed += ['part_no', 'part_name']
        return changed

    def sync_master(self, m):
        """Keep the machine master's mold and part (which pick the recipe) on what the machine
        reports, also for the first tool MPCR hears of. Tried once per (tool, part) the machine
        reports; a change is audited under "Mold changed". A combination with no recipe gets one,
        as a draft without standards (logic.ensure_recipe). Returns the changed field names."""
        from plant.models import AuditEntry
        from plant.services import logic

        key = (m.tool, m.live_part)
        if not any(key) or self.synced.get(m.id) == key:
            return []
        self.synced[m.id] = key
        before = (m.mold, m.part_no)
        changed = self.take_standards(m, m.tool, m.live_part)
        if changed:
            self.rows.pop(m.id, None)  # the standards may have changed with the mold / part
            AuditEntry.objects.create(by='OPC-UA', role='Auto', area='Mold changed',
                                      text=f'{m.id}: machine master set to what the machine reports: mold {before[0] or "—"} → {m.mold or "—"}, part {before[1] or "—"} → {m.part_no or "—"}')
        if m.tool and _norm(m.mold) == _norm(m.tool):  # only for what the machine really reports
            logic.ensure_recipe(m)
        return changed

    def standards_note(self, m, tool):
        from plant.services import logic

        if _norm(m.mold) != _norm(tool):
            return f'{tool} is not in the mold master: the standards of {m.mold or "the old mold"} still apply.'
        recipe = logic.recipe_for(m)
        active = recipe and recipe.versions.filter(status='active').first()
        if active:
            return f'Standards {recipe.id} v{active.v} ({m.part_no} · {m.mold}) now apply.'
        return f'No approved standards for {m.id} · {m.part_no or "—"} · {m.mold}: default limits apply.'

    # ---------- Continuous monitoring ----------

    def standards(self, m):
        hit = self.rows.get(m.id)
        if hit and time.monotonic() - hit[0] < ROWS_SECONDS:
            return hit[1]
        from plant.services import logic

        # No approved recipe: no standards to check against, so no live alerts.
        rows = [r for r in logic.rows_for(m) if not r.get('na') and 'text' not in r] if logic.has_standards(m) else []
        self.rows[m.id] = (time.monotonic(), rows)
        return rows

    def check_live(self, m, data):
        """Checks the machine's current values against its standards and updates m.live_alerts.
        Returns True if they changed. A value must stay outside FANUC_LIVE_CONFIRM_SECONDS before it
        is an alert (one odd shot is not); a parameter the machine doesn't report keeps its state."""
        from plant.services import logic, params

        values = readings(data)
        if not values:
            return False
        rows = self.standards(m)
        if not rows:  # no approved recipe: clear any alert left from before
            for k in [k for k in self.out_since if k[0] == m.id]:
                self.out_since.pop(k)
            if not m.live_alerts:
                return False
            m.live_alerts = {}
            return True
        now = time.monotonic()
        confirm = setting('FANUC_LIVE_CONFIRM_SECONDS', 30)
        repeat = setting('FANUC_LIVE_REPEAT_MINUTES', 15) * 60
        alerts = dict(m.live_alerts or {})
        for row in rows:
            k, v = row['key'], values.get(row['key'])
            if v is None:
                continue
            direction = params.check(row, v)
            pk = (m.id, k)
            if not direction:
                self.out_since.pop(pk, None)
                alerts.pop(k, None)
                continue
            since = self.out_since.setdefault(pk, now)
            detail = f"{params.format_reading(row, v)} {row['unit']} · {params.describe(row, v)}"
            if k in alerts:
                alerts[k] = {**alerts[k], 'value': v, 'detail': detail, 'direction': direction}
                continue
            if now - since < confirm:
                continue
            started = timezone.now() - timedelta(seconds=now - since)
            alerts[k] = {'label': row['label'], 'unit': row['unit'], 'value': v, 'detail': detail, 'direction': direction, 'since': started.isoformat()}
            if now - self.notified.get(pk, -1e9) >= repeat:
                self.notified[pk] = now
                logic.notify_event('live', m.id, row['label'], detail, note=f'Live · tool {m.tool or "—"}', dev_id=f'live-{k}')
        if alerts == (m.live_alerts or {}):
            return False
        m.live_alerts = alerts
        return True

    def due_slot(self, now=None):
        """(production date, slot) of the reading time just reached, or (date, None) if none is
        open: a slot counts from its time until the retry time (FANUC_RETRY_MINUTES) or its shift's
        grace period is over, whichever is longer."""
        from plant.services import logic

        now = now or logic.local_now()
        day, at = logic.production_date(now), logic.shift_hour(now)
        shifts, rules = logic.active_shifts(), logic.shift_rules()
        passed = [s for s in logic.plant_slots(shifts, rules) if s <= at]
        if not passed:
            return day, None
        slot = passed[-1]
        shift = logic.shift_of(slot, shifts)
        window = max(MIN_WINDOW_MINUTES, setting('FANUC_RETRY_MINUTES', RETRY_MINUTES), shift.grace if shift and rules.get('grace', True) else 0)
        return day, (slot if (at - slot) * 60 <= window else None)

    def record_due(self, now=None):
        """Fills the open reading slot of every running "Auto (OPC UA)" machine from its latest
        collector values, once. Runs every 20 s, so an hour the snapshot missed is retried until the
        window is over; each failed try is noted. Returns [(MPCR id, slot, number of values)]."""
        day, slot = self.due_slot(now)
        if slot is None:
            return []
        with self.lock:
            latest = dict(self.latest)
        hits = []
        for mid in self.Machine.objects.filter(data_source='auto', active=True).values_list('id', flat=True):
            at, data = latest.get(mid, (None, None))
            stale = at is not None and time.monotonic() - at > STALE_SECONDS
            if hit := self.record(mid, data, day, slot, now=now, stale=stale):
                hits.append(hit)
        return hits

    def snapshot_slot(self, at):
        """(production date, slot) an hourly snapshot taken at `at` (plant time) is recorded in: the
        coming reading time, if it is less than an hour away. 06:55 → 07:00, 13:55 → 14:00; 05:55 →
        06:00 of the same date (the first reading of the shift starting at 06:00, whose sheet starts then). With readings every two hours only 07:55
        counts (for 08:00). (date, None) if no reading time is due within the hour."""
        from datetime import timedelta

        from plant.services import logic

        day, h = logic.production_date(at), logic.shift_hour(at)
        slots = logic.plant_slots(logic.active_shifts(), logic.shift_rules())
        if not slots:
            return day, None
        later = [s for s in slots if s > h]
        # after 05:00: the 06:00 shift-start reading, on the sheet of the date that starts at 06:00
        slot, slot_day, ahead = (later[0], day, later[0] - h) if later else (slots[0], day + timedelta(days=1), slots[0] + 24 - h)
        return (slot_day, slot) if ahead <= 1 else (day, None)

    def record_snapshot(self, message):
        """FANUC_AUTO_LOG_AT=snapshot: one machine's hourly snapshot from <topic>/hourly. Updates its
        live values, then records the slot. Returns (MPCR id, slot, number of values) or None."""
        from plant.services import logic

        mid, _ = self.apply(message)
        if not mid:
            return None
        try:
            at = timezone.localtime(datetime.fromisoformat(message.get('snapshot') or message.get('ts')))
        except (TypeError, ValueError):
            at = logic.local_now()
        day, slot = self.snapshot_slot(at)
        return self.record(mid, message['data'], day, slot, now=at) if slot is not None else None

    @staticmethod
    def why_not(m, data, values, stale):
        """Why a machine's hour can't be filled from `data`, or None if it can."""
        if data is None:
            return 'no data from the collector'
        if stale:
            return 'no fresh data from the collector'
        if m.status not in LOGGED_STATUSES:
            return STATUS_TEXT.get(m.status, f'machine {m.status}')
        if not values:
            return 'no parameter values in the data' if m.status == 'run' else f'{STATUS_TEXT[m.status]}, no settings (variables) in the data'
        return None

    def record(self, mid, data, day, slot, now=None, stale=False):
        """Writes one running "Auto (OPC UA)" machine's collector values into a slot, unless the slot
        is already recorded (by a person, or before). A try that fails is noted with its reason; a
        later success notes when the values were got. Returns (MPCR id, slot, number of values) or None."""
        from django.db import transaction

        from plant.models import ParameterLog, slot_key
        from plant.services import logic

        m = self.Machine.objects.filter(id=mid, data_source='auto', active=True).first()
        if not m:
            return None
        key = slot_key(slot)
        log = ParameterLog.objects.filter(machine=m, date=day).first()
        idle_only = log and log.recorded_by.get(key, {}).get('idle') and log.recorded_by[key].get('by') == logic.AUTO_RECORDER
        if log and key in log.recorded and not (idle_only and m.status == 'run'):
            return None  # recorded (by a person, or before); an idle / maint-only hour is completed once it runs
        values = readings(data, events=m.status == 'run') if data and not stale else {}
        when = logic.clock(timezone.localtime(now) if now and timezone.is_aware(now) else now)
        reason = self.why_not(m, data, values, stale)
        if reason:
            with transaction.atomic():
                log = ParameterLog.objects.select_for_update().get(pk=logic.log_for(m, day).pk)
                tried = log.auto_tries.get(key) or {'from': when}
                if key in log.recorded or (tried.get('until'), tried.get('reason')) == (when, reason):
                    return None  # recorded meanwhile, or nothing new to note
                log.auto_tries[key] = {**tried, 'until': when, 'reason': reason}
                log.save(update_fields=['auto_tries'])
            return None
        log, _, _ = logic.record_hour(m, day, slot, values)
        limits = machine_limits(data)
        if limits:  # the machine's own monitor limits, shown next to the reading
            log.recorded_by[key]['machineLimits'] = limits
        sets = machine_sets(data)
        if sets:  # the temperature zones' set values, shown as "set / actual"
            log.recorded_by[key]['machineSets'] = sets
        if m.status != 'run':  # idle / maint: variables only; the cycle event values follow if it runs in time
            log.recorded_by[key].update(idle=True, status=m.status)
            log.auto_tries[key] = {**log.auto_tries.get(key, {'from': when}), 'until': when, 'reason': f'{STATUS_TEXT[m.status]}: settings (variables) only'}
        elif key in log.auto_tries:  # got after failed tries, or completed after an idle-only log
            log.auto_tries[key]['gotAt'] = when
        log.save(update_fields=['recorded_by', 'auto_tries'])
        return m.id, slot, len(log.recorded.get(key, {}))
