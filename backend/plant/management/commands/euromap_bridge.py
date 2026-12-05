"""Listens to the plant's EUROMAP 77 collector on MQTT and keeps MPCR's live machine values current.

    python manage.py euromap_bridge                       # broker and topic from settings / .env
    python manage.py euromap_bridge --host 10.245.x.x --topic factory/euromap77/raw
    python manage.py euromap_bridge --verbose              # print every update
    python manage.py euromap_bridge --no-auto-log          # live values only, don't fill the parameter sheet

The collector (OPC UA → MQTT) owns the connection to the FANUC gateway; this only subscribes.
Every message is checked continuously: a tool change is notified (and the tool's standards
applied), and parameters outside their limits become live alerts on the dashboard.

For machines whose data source is "Auto (OPC UA)" it also records the parameter sheet from the
collector's values (FANUC_AUTO_LOG=0 in .env switches that off): by default from the collector's
hourly snapshot on <topic>/hourly (minute 55, into the coming reading slot: 06:55 → 07:00); FANUC_AUTO_LOG_AT=slot records
at each reading time instead. Either way an hour that could not be filled is retried from the live
values for FANUC_RETRY_MINUTES (10) after its reading time; the sheet shows until when it was tried
and why it failed, or when it was got.
"""
import json
import time

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from integrations.fanuc.bridge import Bridge
from plant.models import slot_label
from plant.services import logic


class Command(BaseCommand):
    help = "Feed MPCR's live machine values from the EUROMAP 77 collector's MQTT topic"

    def add_arguments(self, parser):
        parser.add_argument('--host', default=settings.FANUC_MQTT_HOST)
        parser.add_argument('--port', type=int, default=settings.FANUC_MQTT_PORT)
        parser.add_argument('--topic', default=settings.FANUC_MQTT_TOPIC)
        parser.add_argument('-u', '--user', default=settings.FANUC_MQTT_USER or None)
        parser.add_argument('-p', '--password', default=settings.FANUC_MQTT_PASSWORD or None)
        parser.add_argument('--verbose', action='store_true', help='Print every machine update')
        parser.add_argument('--no-auto-log', action='store_true', help="Don't fill the parameter sheet of Auto (OPC UA) machines")

    def handle(self, *args, host, port, topic, user, password, verbose, no_auto_log, **kw):
        bridge = Bridge()
        seen = set()
        auto_log = settings.FANUC_AUTO_LOG and not no_auto_log
        at_snapshot = getattr(settings, 'FANUC_AUTO_LOG_AT', 'snapshot') != 'slot'
        hourly = f'{topic}/hourly'
        when = f'from the hourly snapshot on "{hourly}"' if at_snapshot else 'at each reading time'
        self.stdout.write(f'{len(bridge.by_name)} MPCR machines; pinned names: {len(bridge.pinned)}; parameter sheet auto-fill: {when if auto_log else "off"}')

        def on_connect(client, userdata, flags, reason_code, properties=None):
            if getattr(reason_code, 'is_failure', False):
                self.stderr.write(f'Broker refused the connection: {reason_code}')
                return
            client.subscribe([(topic, 0), (hourly, 1)])
            self.stdout.write(self.style.SUCCESS(f'Connected to {host}:{port}, listening on "{topic}" and "{hourly}"'))

        def on_message(client, userdata, msg):
            try:
                message = json.loads(msg.payload)
            except ValueError:
                return
            close_old_connections()
            if msg.topic == hourly:
                if not (auto_log and at_snapshot):
                    return
                try:
                    hit = bridge.record_snapshot(message)
                except Exception as e:  # one bad snapshot must not stop the feed
                    self.stderr.write(f'Could not record a snapshot: {e}')
                    return
                if hit:
                    self.stdout.write(f'{hit[0]} {slot_label(hit[1])} recorded from the hourly snapshot ({hit[2]} values)')
                return
            try:
                mid, fields = bridge.apply(message)
            except Exception as e:  # one bad message must not stop the feed
                self.stderr.write(f'Could not apply a message: {e}')
                return
            if mid and mid not in seen:
                seen.add(mid)
                self.stdout.write(f'{mid} ← {message.get("machine") or message.get("machine_node")} ({len(seen)} machines live)')
            elif mid and verbose:
                self.stdout.write(f'{mid} {fields}')
            elif not mid and (message.get('machine') or message.get('machine_node')) in bridge.unmatched and verbose:
                self.stdout.write(f'No MPCR machine for {message.get("machine")} / {message.get("machine_node")}')

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'mpcr-euromap-bridge-{int(time.time()) % 100000}')
        if user:
            client.username_pw_set(user, password)
        client.on_connect = on_connect
        client.on_message = on_message
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.connect_async(host, port, keepalive=60)
        client.loop_start()
        try:
            warned = time.monotonic()
            while True:
                time.sleep(20)
                if auto_log:  # at the reading time (slot mode), or a retry of what the snapshot missed
                    close_old_connections()
                    try:
                        for mid, slot, n in bridge.record_due():
                            how = 'from OPC UA' if not at_snapshot else 'from the live values (retry; the snapshot did not fill it)'
                            self.stdout.write(f'{mid} {slot_label(slot)} recorded {how} ({n} values)')
                    except Exception as e:  # a database hiccup must not stop the live feed
                        self.stderr.write(f'Could not fill the parameter sheet: {e}')
                close_old_connections()
                try:  # recipe drafts without standards need no admin
                    for rid in logic.auto_approve_all():
                        self.stdout.write(f'{rid} approved automatically (no standards)')
                except Exception as e:
                    self.stderr.write(f'Could not approve recipe drafts: {e}')
                if bridge.unmatched and time.monotonic() - warned >= 60:
                    warned = time.monotonic()
                    self.stdout.write(self.style.WARNING(f'Not in the MPCR machine master: {", ".join(sorted(bridge.unmatched))}'))
        except KeyboardInterrupt:
            self.stdout.write('Stopped.')
        finally:
            client.loop_stop()
            client.disconnect()
