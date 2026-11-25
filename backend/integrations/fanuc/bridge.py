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
"""
import re
import threading
import time
from datetime import datetime, timedelta

from django.conf import settings
from django.utils import timezone

from .euromap77 import from_collector, machine_limits, readings

STALE_SECONDS = 300  # collector data older than this is not written to the sheet (the collector resends every minute)
MIN_WINDOW_MINUTES = 5  # how long after a reading time it may still be filled, at least
ROWS_SECONDS = 60  # how long a machine's standards are cached for live monitoring (a tool change clears it)


def setting(name, default):
    return getattr(settings, name, default)


def _text(v):
    return v.strip() if isinstance(v, str) and v.strip() else None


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
        live_due = now - self.checked.get(mid, -1e9) >= setting('FANUC_LIVE_CHECK_SECONDS', 5)
        if not (fields or tool_news or live_due):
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
        hears of for a machine is only remembered. Returns the changed field names."""
        from plant.models import AuditEntry
        from plant.services import logic

        old = m.tool
        m.tool, m.tool_changed_at = tool, timezone.now()
        changed = ['tool', 'tool_changed_at']
        if not old:
            return changed
        changed += self.take_standards(m, tool, _text(data.get('Part_Number')) or _text(data.get('ProductName')))
        # New standards: forget the old tool's alerts and start monitoring afresh.
        self.rows.pop(m.id, None)
        for k in [k for k in self.out_since if k[0] == m.id]:
            self.out_since.pop(k)
        m.live_alerts = {}
        changed.append('live_alerts')
        note = self.standards_note(m, tool)
        logic.notify_event('tool', m.id, 'Tool change', f'{old} → {tool}', note=note, dev_id=f'tool-{m.tool_changed_at:%H%M%S}')
        AuditEntry.objects.create(by='OPC-UA', role='Auto', area='Machine', text=f'{m.id}: tool changed {old} → {tool}. {note}')
        return changed

    def take_standards(self, m, tool, part):
        """Point the machine at the tool's mold (mold number = tool name, punctuation and case aside)
        and that mold's part, or the part the machine reports. Returns the changed field names."""
        from plant.models import Mold, Part

        changed = []
        mold = next((x for x in Mold.objects.all() if _norm(x.no) == _norm(tool)), None)
        if not mold:
            return changed
        if m.mold != mold.no:
            m.mold = mold.no
            changed.append('mold')
        part = Part.objects.filter(part_no=mold.part_no or part or '').first()
        if part and m.part_no != part.part_no:
            m.part_no, m.part_name = part.part_no, part.part_name or m.part_name
            changed += ['part_no', 'part_name']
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

        rows = [r for r in logic.rows_for(m) if not r.get('na') and 'text' not in r]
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
        now = time.monotonic()
        confirm = setting('FANUC_LIVE_CONFIRM_SECONDS', 30)
        repeat = setting('FANUC_LIVE_REPEAT_MINUTES', 15) * 60
        alerts = dict(m.live_alerts or {})
        for row in self.standards(m):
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
        open: a slot counts from its time until its shift's grace period (at least 5 min) is over."""
        from plant.services import logic

        now = now or logic.local_now()
        day, at = logic.production_date(now), logic.shift_hour(now)
        shifts, rules = logic.active_shifts(), logic.shift_rules()
        passed = [s for s in logic.plant_slots(shifts, rules) if s <= at]
        if not passed:
            return day, None
        slot = passed[-1]
        shift = logic.shift_of(slot, shifts)
        window = max(MIN_WINDOW_MINUTES, shift.grace if shift and rules.get('grace', True) else 0)
        return day, (slot if (at - slot) * 60 <= window else None)

    def record_due(self, now=None):
        """FANUC_AUTO_LOG_AT=slot: fills the open reading slot of every running "Auto (OPC UA)"
        machine from its latest collector values, once. Returns [(MPCR id, slot, number of values)]."""
        day, slot = self.due_slot(now)
        if slot is None:
            return []
        with self.lock:
            latest = {mid: data for mid, (at, data) in self.latest.items() if time.monotonic() - at <= STALE_SECONDS}
        return [hit for mid, data in latest.items() if (hit := self.record(mid, data, day, slot))]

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
        return self.record(mid, message['data'], day, slot) if slot is not None else None

    def record(self, mid, data, day, slot):
        """Writes one running "Auto (OPC UA)" machine's collector values into a slot, unless the slot
        is already recorded (by a person, or before). Returns (MPCR id, slot, number of values) or None."""
        from plant.models import ParameterLog, slot_key
        from plant.services import logic

        m = self.Machine.objects.filter(id=mid, data_source='auto', active=True, status='run').first()
        if not m:
            return None
        key = slot_key(slot)
        log = ParameterLog.objects.filter(machine=m, date=day).first()
        if log and key in log.recorded:
            return None
        values = readings(data)
        if not values:
            return None
        log, _, _ = logic.record_hour(m, day, slot, values)
        limits = machine_limits(data)
        if limits:  # the machine's own monitor limits, shown next to the reading
            log.recorded_by[key]['machineLimits'] = limits
            log.save(update_fields=['recorded_by'])
        return m.id, slot, len(log.recorded.get(key, {}))
