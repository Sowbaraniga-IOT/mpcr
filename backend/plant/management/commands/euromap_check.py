"""Shows what MPCR reads from one machine's collector message, without writing anything.

    python manage.py euromap_check D5-05              # waits for the next message for D5-05
    python manage.py euromap_check D5-05 --wait 120

For checking a mapping on the server: the temperature zones the message carries (name, set value,
actual), the set values MPCR logs with the hour (machineSets) and the actuals it logs (readings).
It only listens on the collector's MQTT topic, like euromap_bridge; the bridge can keep running.
"""
import json
import queue
import time

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from integrations.fanuc import euromap77 as e
from integrations.fanuc.bridge import Bridge


class Command(BaseCommand):
    help = "Print what MPCR reads from one machine's next collector message (read-only)"

    def add_arguments(self, parser):
        parser.add_argument('machine', help='MPCR machine id, e.g. D5-05')
        parser.add_argument('--wait', type=int, default=90, help='Seconds to wait for a message (default 90)')
        parser.add_argument('--host', default=settings.FANUC_MQTT_HOST)
        parser.add_argument('--port', type=int, default=settings.FANUC_MQTT_PORT)
        parser.add_argument('--topic', default=settings.FANUC_MQTT_TOPIC)
        parser.add_argument('-u', '--user', default=settings.FANUC_MQTT_USER or None)
        parser.add_argument('-p', '--password', default=settings.FANUC_MQTT_PASSWORD or None)

    def handle(self, *args, machine, wait, host, port, topic, user, password, **kw):
        bridge = Bridge()  # only for matching collector names to MPCR ids; nothing is written
        got = queue.Queue()

        def on_connect(client, userdata, flags, reason_code, properties=None):
            client.subscribe([(topic, 0), (f'{topic}/hourly', 1)])

        def on_message(client, userdata, msg):
            try:
                m = json.loads(msg.payload)
            except ValueError:
                return
            if isinstance(m, dict) and isinstance(m.get('data'), dict):
                name = m.get('machine') or m['data'].get('machinename')
                if bridge.machine_for(name, m.get('machine_node')) == machine:
                    got.put(m)

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'mpcr-euromap-check-{int(time.time()) % 100000}')
        if user:
            client.username_pw_set(user, password)
        client.on_connect = on_connect
        client.on_message = on_message
        client.connect_async(host, port, keepalive=60)
        client.loop_start()
        self.stdout.write(f'Waiting up to {wait} s for a message for {machine} on {host}:{port} "{topic}" …')
        try:
            message = got.get(timeout=wait)
        except queue.Empty:
            raise CommandError(f'No message for {machine} within {wait} s (is it running, and is it named in the machine master?)')
        finally:
            client.loop_stop()
            client.disconnect()

        data = message['data']
        p = e._payload(data)
        self.stdout.write(f'\nMessage from {message.get("machine")} / {message.get("machine_node")} at {message.get("ts")}, {len(data)} keys')
        self.stdout.write(f'Zones named: {e.zones_named(p)}\n')
        self.stdout.write(f'  {"zone":<5} {"name":<17} {"set (Nominal)":<15} actual')
        for n in range(1, e.BARREL_ZONES + 1):
            name = e._zone_label(p, n)
            nominal = e._lookup(p, e.ZONE_SET.format(n=n))
            actual = e._lookup(p, e.ZONE_ACTUAL.format(n=n))
            if name is not None or nominal is not None or actual is not None:
                self.stdout.write(f'  {n:<5} {str(name):<17} {repr(nominal):<15} {actual!r}')
        nominal_keys = [k for k in data if 'NominalTemperature' in str(k)]
        self.stdout.write(f'\nNominalTemperature keys in the message: {len(nominal_keys)}')
        for k in nominal_keys[:3]:
            self.stdout.write(f'  {k} = {data[k]!r}')
        values = e.readings(data)
        temps = {k: v for k, v in values.items() if k in ('nozzle', 'throat', 'mtc', 'dryer') or k.startswith('zone')}
        self.stdout.write(f'\nActuals logged (readings):     {temps}')
        self.stdout.write(f'Set values logged (machineSets): {e.machine_sets(data)}')
        self.stdout.write('\nCushion keys in the message: ' + (', '.join(f'{k} = {data[k]!r}' for k in data if 'cushion' in str(k).lower()) or 'none'))
        self.stdout.write(f'Cushion (actual) logged: {values.get("cushion")!r}   (read from {e.LIVE["cushion"]["path"]})')
