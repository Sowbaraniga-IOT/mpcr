"""Prints what the collector sends for one machine, and what MPCR makes of it. Read-only.

    python manage.py show_raw D5-35
    python manage.py show_raw D5-35 --all          # every key, not only temperatures and modes
    python manage.py show_raw D5-35 --wait 120

Run it next to euromap_bridge (both may listen at once). Send the output when a parameter stays
blank or looks wrong: it shows each barrel zone's number, name and temperature.
"""
import json
import threading
import time

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from integrations.fanuc.bridge import _norm
from integrations.fanuc.euromap77 import _payload, readings, step_readings

SHOW = ('temp', 'zone', 'peripheral', 'hrmode', 'hr_mode', 'heat', 'feed')


class Command(BaseCommand):
    help = "Print one machine's raw collector data and the parameter values read from it"

    def add_arguments(self, parser):
        parser.add_argument('machine', help='Machine name as the collector sends it, e.g. D5-35 or J1030')
        parser.add_argument('--all', action='store_true', help='Print every key')
        parser.add_argument('--wait', type=int, default=90, help='Seconds to wait for a message (default 90)')
        parser.add_argument('--host', default=settings.FANUC_MQTT_HOST)
        parser.add_argument('--port', type=int, default=settings.FANUC_MQTT_PORT)
        parser.add_argument('--topic', default=settings.FANUC_MQTT_TOPIC)

    def handle(self, *args, machine, wait, host, port, topic, **o):
        want, got, done = _norm(machine), {}, threading.Event()

        def on_connect(client, userdata, flags, reason_code, properties=None):
            client.subscribe(topic, 0)

        def on_message(client, userdata, msg):
            try:
                m = json.loads(msg.payload)
            except ValueError:
                return
            if isinstance(m, dict) and isinstance(m.get('data'), dict) and _norm(str(m.get('machine') or '')) == want:
                got.update(m['data'])
                if any('BrlTmpZnCycParams' in k for k in got):  # a cycle event has arrived too
                    done.set()

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'mpcr-show-raw-{int(time.time()) % 100000}')
        user = settings.FANUC_MQTT_USER or None
        if user:
            client.username_pw_set(user, getattr(settings, 'FANUC_MQTT_PASSWORD', '') or None)
        client.on_connect, client.on_message = on_connect, on_message
        client.connect(host, port, keepalive=60)
        client.loop_start()
        self.stdout.write(f'Listening on {host}:{port} "{topic}" for {machine} (up to {wait} s; a shot must finish) …')
        done.wait(wait)
        client.loop_stop()
        if not got:
            raise CommandError(f'Nothing from {machine} in {wait} s. Is the collector running and the name right?')
        if not done.is_set():
            self.stdout.write(self.style.WARNING('No cycle event yet (machine not cycling?): no barrel temperatures below.'))

        self.stdout.write('\n1. Raw keys from the collector')
        for k in sorted(got):
            if o['all'] or any(s in k.lower() for s in SHOW):
                self.stdout.write(f'   {k} = {got[k]!r}')
        self.stdout.write('\n2. Read by MPCR')
        values = readings(got)
        derived = step_readings(_payload(got))
        for k, v in sorted(values.items()):
            self.stdout.write(f'   {k:<14} {v}')
        self.stdout.write(f'\n   from zones / steps: {derived}')
