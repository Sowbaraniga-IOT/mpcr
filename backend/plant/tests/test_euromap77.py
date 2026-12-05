"""EUROMAP 77 (FANUC ROBOSHOT OPC UA) names: the mapping, the telemetry API and the first load."""
from django.test import SimpleTestCase, override_settings

from integrations.fanuc import euromap77
from integrations.fanuc.euromap77 import from_euromap, node_for

from ..models import Machine, slot_key
from ..services import params
from .base import PlantTestCase, plant_time


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class MappingTests(SimpleTestCase):
    def test_durations_arrive_in_milliseconds_and_become_seconds(self):
        out = from_euromap({'CycleTime': 26150, 'InjectionTime': 668, 'DosingTime': 5200})
        self.assertEqual(out, {'cycle': 26.15, 'injection': 0.668, 'recovery': 5.2})

    def test_full_paths_short_paths_and_browse_names_are_all_understood(self):
        root = euromap77.ROOT
        for key in (f'{root}/ROBOSHOTCycleParametersEvent/CycleTime', 'ROBOSHOTCycleParametersEvent/CycleTime', 'CycleTime'):
            self.assertEqual(from_euromap({key: 30000})['cycle'], 30.0, key)

    def test_analog_items_may_carry_their_unit(self):
        self.assertEqual(from_euromap({'SpecificPressureMaximum': {'value': 115, 'unit': 'MPa'}})['peakPressure'], 115)

    def test_machine_mode_becomes_the_dashboard_status(self):
        for mode, status in [('AUTOMATIC', 'run'), (2, 'run'), ('MANUAL', 'idle'), ('SETUP', 'maint'), ('SLEEP', 'idle')]:
            self.assertEqual(from_euromap({'MachineMode': mode})['status'], status, mode)
        self.assertEqual(from_euromap({'MachineMode': 'AUTOMATIC', 'IsPresent': False})['status'], 'off')

    def test_unknown_or_bad_values_are_ignored(self):
        self.assertEqual(from_euromap({'CycleTime': 'fast', 'MachineMode': 'DANCING', 'Nonsense': 1}), {})
        self.assertEqual(from_euromap(None), {})

    def test_every_mapped_code_is_a_real_parameter(self):
        codes = {d['code'] for d in params.PARAM_DEFS} | {make(i)['code'] for _, top, make in params.SERIES for i in range(1, top + 1)}
        for code in euromap77.PARAMS:
            self.assertIn(code, codes)
        self.assertEqual(node_for('TMP_NOZ')['kind'], 'derived')  # by zone name (Nozzle1), not zone 1
        self.assertIn('Barrel3', node_for('TMP_Z3')['path'])  # by zone name, not zone number
        self.assertIsNone(node_for('TMP_Z12'))  # the ROBOSHOT has 11 barrel zones, the nozzle being one
        self.assertEqual(node_for('INJ_HOLDP1')['kind'], 'derived')  # from FANUC's step records
        self.assertEqual(node_for('INJ_BACKP')['kind'], 'derived')  # from the first present recovery step
        self.assertIsNone(node_for('NOT_A_CODE'))


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class EuromapApiTests(PlantTestCase):
    def test_telemetry_accepts_euromap_77_names(self):
        payload = {'MachineMode': 'AUTOMATIC', 'CycleTime': 24800, 'MinimumCushion': 3.9, 'InjectionTime': 702, 'SpecificPressureMaximum': 118.5, 'DosingTime': 5100}
        r = self.client_for('admin').post('/api/machines/J10-25/telemetry/', payload, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        m = Machine.objects.get(id='J10-25')
        self.assertEqual((m.status, m.cycle, m.cushion, m.injection, m.peak_pressure, m.recovery), ('run', 24.8, 3.9, 0.702, 118.5, 5.1))

    def test_mpcr_names_sent_alongside_win(self):
        self.client_for('admin').post('/api/machines/J10-25/telemetry/', {'MachineMode': 'AUTOMATIC', 'status': 'alarm'}, format='json')
        self.assertEqual(Machine.objects.get(id='J10-25').status, 'alarm')

    def test_first_load_carries_the_mapping(self):
        doc = self.client_for('operator').get('/api/bootstrap/').json()['euromap77']
        self.assertEqual(doc['root'], 'IMM_FANUC_ROBOSHOT<MachineID>')
        self.assertEqual(doc['params']['MON_CYCLE']['path'], 'Jobs/ActiveJobValues/LastCycleTime')
        self.assertEqual(doc['params']['INJ_HOLDP1']['path'], 'FANUCMoldingParameters/PackParameters/Step/Step_<n>/Pressure')
        self.assertEqual(doc['params']['INJ_BACKP']['path'], 'FANUCMoldingParameters/ExtruderParameters/Step/Step_<n>/BackPressure')


def collector_message(name='J1030', node='IMM_FANUC_ROBOSHOT0005', **data):
    """A message exactly as the plant's collector publishes it on factory/euromap77/raw."""
    return {'machine_node': node, 'machine': name, 'ts': '2026-11-11T10:00:00+00:00', 'data': data}


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class CollectorTests(SimpleTestCase):
    def test_node_ids_match_the_gateway(self):
        self.assertEqual(euromap77.node_id('IMM_FANUC_ROBOSHOT0005', 'Jobs/ActiveJobValues/LastCycleTime'), 'ns=6;s=IMM_FANUC_ROBOSHOT0005.Jobs.ActiveJobValues.LastCycleTime')

    def test_collector_keys_become_mpcr_fields(self):
        msg = collector_message(operating_status=1, cycletime=24800.0, tool='M1098_COND', jobcyclecounter=512, actualcavity=2, ProductName=['MSI60983822'])
        name, node, fields, extra = euromap77.from_collector(msg)
        self.assertEqual((name, node), ('J1030', 'IMM_FANUC_ROBOSHOT0005'))
        self.assertEqual(fields, {'status': 'run', 'cycle': 24.8})
        self.assertEqual(extra['tool'], 'M1098_COND')

    def test_dotted_node_paths_are_understood(self):
        self.assertEqual(from_euromap({'Jobs.ActiveJobValues.LastCycleTime': 30000, 'MachineStatus.MachineMode': 4}), {'status': 'maint', 'cycle': 30.0})

    def test_not_a_collector_message(self):
        self.assertEqual(euromap77.from_collector({'hello': 1}), (None, None, {}, {}))


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class BridgeTests(PlantTestCase):
    def setUp(self):
        super().setUp()
        from integrations.fanuc.bridge import Bridge

        self.bridge = Bridge()

    def test_machine_names_match_mpcr_ids_without_punctuation(self):
        mid, fields = self.bridge.apply(collector_message('J1030', operating_status=1, cycletime=25500))
        self.assertEqual(mid, 'J10-30')
        m = Machine.objects.get(id='J10-30')
        self.assertEqual((m.status, m.cycle), ('run', 25.5))
        self.assertIsNotNone(m.telemetry_at)

    def test_only_the_values_sent_are_changed(self):
        Machine.objects.filter(id='J10-30').update(cushion=3.3)
        self.bridge.apply(collector_message('J1030', cycletime=26000))
        self.assertEqual(Machine.objects.get(id='J10-30').cushion, 3.3)

    def test_unknown_machines_are_skipped_and_remembered(self):
        self.assertEqual(self.bridge.apply(collector_message('ZZ999', operating_status=1)), (None, {}))
        self.assertIn('ZZ999', self.bridge.unmatched)

    def test_pinned_names_win(self):
        from django.test import override_settings
        from integrations.fanuc.bridge import Bridge

        with override_settings(FANUC_MACHINE_MAP='IMM_FANUC_ROBOSHOT0099=J10-25'):
            mid, _ = Bridge().apply(collector_message('PRESS-7', node='IMM_FANUC_ROBOSHOT0099', operating_status=3))
        self.assertEqual(mid, 'J10-25')
        self.assertEqual(Machine.objects.get(id='J10-25').status, 'idle')


# ---------- Parameter sheet filled from the collector ----------

FULL_SHOT = {
    'operating_status': 1,
    'cycletime': 26150.0,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.MinimumCushion': 3.8,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.InjectionTime': 668,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.DosingTime': 5200,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.SpecificPressureMaximum': 112.0,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.VPChangeOverPosition': 6.0,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.BrlTmpZnCycParams_1.ActualTemperature': 254.6,
    'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.BrlTmpZnCycParams_2.ActualTemperature': 255.2,
    'ROBOSHOTCycleParametersEvent.MldCycParams_1.MldTmpZnCycParams_1.ActualTemperature': 231.0,
    'ROBOSHOTCycleParametersEvent.Peripheral.Dryer.TemperatureTo': 141.0,
    'max_injection_pressure': 150,
    'cooling_time': 18.0,
    'hr_mode': 'STD',
    'injection_steps': ['…'],  # step layout not mapped yet: ignored
}


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class ReadingTests(SimpleTestCase):
    def test_collector_values_become_parameter_readings(self):
        self.assertEqual(
            euromap77.readings(FULL_SHOT),
            {
                'nozzle': 254.6, 'zone1': 255.2, 'hrtc1': 231.0, 'dryer': 141.0,
                'maxInjPress': 150, 'transfer': 6.0, 'hrMode': 'STD', 'cooling': 18.0,
                'cycle': 26.15, 'cushion': 3.8, 'injection': 0.668, 'peakPressure': 112.0, 'recovery': 5.2,
            },
        )

    def test_the_monitor_tolerance_set_values_become_their_own_rows(self):
        pm = 'FANUCMoldingParameters.ProcessMonitor.'
        data = {
            pm + 'CushionStroke.Upper': 4.7, pm + 'CushionStroke.Lower': 2.7,  # browsed under its dotted path
            'injection_upper_tol_set_value': 0.72, 'injection_lower_tol_set_value': 0.62,  # the collector's short keys
            'Monitor_Peak_pressure_Maximum': 140, 'Monitor_Peak_pressure_Minimum': 90,
            'RCV_Time_Maximum': '6.50', 'RCV_Time_Minimumm': '4.00',  # the gateway sends some as text
        }
        self.assertEqual(euromap77.readings(data), {
            'cushionUpper': 4.7, 'cushionLower': 2.7, 'injectionUpper': 0.72, 'injectionLower': 0.62,
            'peakPressureUpper': 140, 'peakPressureLower': 90, 'recoveryUpper': 6.5, 'recoveryLower': 4.0,
        })
        self.assertEqual(euromap77.readings(data, events=False)['cushionUpper'], 4.7)  # settings: logged when idle too
        for code in params.MONITOR_TOLERANCE_CODES:
            self.assertFalse(euromap77.is_event(code), code)
            self.assertEqual(params.def_of(code)['group'], 'MONITOR')
        self.assertEqual(euromap77.machine_limits(data)['recovery'], {'lower': 4.0, 'upper': 6.5})

    def test_a_numeric_mode_and_missing_nodes_are_left_out(self):
        self.assertEqual(euromap77.readings({'hr_mode': 2, 'cycletime': 30000}), {'cycle': 30.0})
        self.assertEqual(euromap77.readings({}), {})


@override_settings(FANUC_DURATION_UNIT='ms')  # sample durations in milliseconds
class AutoLogTests(PlantTestCase):
    def setUp(self):
        super().setUp()
        from integrations.fanuc.bridge import Bridge

        from ..services import logic

        Machine.objects.filter(id='J10-30').update(data_source='auto')
        self.bridge = Bridge()
        self.day = logic.production_date()
        self.slot = next(s for s in logic.plant_slots() if 9 <= s < 22)
        self.at_slot = plant_time(3, int(self.slot), round(self.slot % 1 * 60) + 1)  # one minute after the reading time

    def sheet(self, mid='J10-30'):
        from ..models import ParameterLog

        log = ParameterLog.objects.filter(machine_id=mid, date=self.day).first()
        return log.recorded.get(slot_key(self.slot)) if log else None, log.recorded_by.get(slot_key(self.slot)) if log else None

    def test_an_auto_machine_is_recorded_at_the_reading_time_once(self):
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        done = self.bridge.record_due(self.at_slot)
        self.assertEqual([d[:2] for d in done], [('J10-30', self.slot)])
        values, by = self.sheet()
        self.assertEqual((values['nozzle'], values['cycle'], values['maxInjPress']), (254.6, 26.15, 150))
        self.assertEqual(by['by'], 'opc-ua')
        self.assertIn('cycle', by['auto'])
        self.assertEqual(self.bridge.record_due(self.at_slot), [])  # not twice

    def test_manual_alarm_stale_and_late_machines_are_not_recorded(self):
        from unittest import mock

        self.bridge.apply(collector_message('J1025', **FULL_SHOT))  # J10-25 is a manual machine
        self.assertEqual(self.bridge.record_due(self.at_slot), [])
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        Machine.objects.filter(id='J10-30').update(status='alarm')
        self.assertEqual(self.bridge.record_due(self.at_slot), [])
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        self.assertEqual(self.bridge.record_due(plant_time(3, int(self.slot), round(self.slot % 1 * 60) + 40)), [])  # past the window
        with mock.patch('integrations.fanuc.bridge.time.monotonic', return_value=10**9):  # last message long ago
            self.assertEqual(self.bridge.record_due(self.at_slot), [])

    def tries(self):
        from ..models import ParameterLog

        log = ParameterLog.objects.filter(machine_id='J10-30', date=self.day).first()
        return log.auto_tries.get(slot_key(self.slot)) if log else None

    def test_a_missed_hour_is_retried_for_ten_minutes_and_the_tries_are_noted(self):
        h, m = int(self.slot), round(self.slot % 1 * 60)
        hhmm = lambda extra: f'{h + (m + extra) // 60:02d}:{(m + extra) % 60:02d}'
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        Machine.objects.filter(id='J10-30').update(status='alarm')
        self.assertEqual(self.bridge.record_due(plant_time(3, h, m + 1)), [])
        self.assertEqual(self.bridge.record_due(plant_time(3, h, m + 4)), [])
        self.assertEqual(self.tries(), {'from': hhmm(1), 'until': hhmm(4), 'reason': 'machine in alarm'})
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))  # running again
        done = self.bridge.record_due(plant_time(3, h, m + 6))
        self.assertEqual([d[:2] for d in done], [('J10-30', self.slot)])
        self.assertEqual(self.tries()['gotAt'], hhmm(6))
        self.assertEqual(self.sheet()[1]['by'], 'opc-ua')

    def test_an_idle_machine_logs_its_variables_then_the_events_once_it_runs(self):
        h, m = int(self.slot), round(self.slot % 1 * 60)
        self.bridge.apply(collector_message('J1030', **{**FULL_SHOT, 'operating_status': 3}))  # manual mode = idle
        self.assertEqual([d[:2] for d in self.bridge.record_due(plant_time(3, h, m + 1))], [('J10-30', self.slot)])
        values, by = self.sheet()
        self.assertEqual(values, {'cycle': 26.15, 'maxInjPress': 150, 'cooling': 18.0, 'hrMode': 'STD'})  # variables only
        self.assertTrue(by['idle'])
        self.assertEqual(self.tries()['reason'], 'machine idle: settings (variables) only')
        self.assertEqual(self.bridge.record_due(plant_time(3, h, m + 2)), [])  # still idle: nothing more
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))  # running: events too
        self.assertEqual([d[:2] for d in self.bridge.record_due(plant_time(3, h, m + 5))], [('J10-30', self.slot)])
        values, by = self.sheet()
        self.assertEqual((values['nozzle'], values['cushion'], values['maxInjPress']), (254.6, 3.8, 150))
        self.assertNotIn('idle', by)
        self.assertEqual(self.tries()['gotAt'], f'{h + (m + 5) // 60:02d}:{(m + 5) % 60:02d}')

    def test_a_machine_in_maintenance_logs_its_variables_too(self):
        self.bridge.apply(collector_message('J1030', **{**FULL_SHOT, 'operating_status': 4}))  # setup mode = maint
        self.assertEqual([d[:2] for d in self.bridge.record_due(self.at_slot)], [('J10-30', self.slot)])
        values, by = self.sheet()
        self.assertEqual(values, {'cycle': 26.15, 'maxInjPress': 150, 'cooling': 18.0, 'hrMode': 'STD'})  # variables only
        self.assertEqual((by['idle'], by['status']), (True, 'maint'))
        self.assertEqual(self.tries()['reason'], 'machine in maintenance: settings (variables) only')

    def test_the_event_and_variable_values_are_told_apart(self):
        self.assertTrue(euromap77.is_event('TMP_NOZ'))
        self.assertTrue(euromap77.is_event('TMP_Z3'))
        self.assertTrue(euromap77.is_event('MON_CUSH'))
        self.assertTrue(euromap77.is_event('TMP_DRY'))
        self.assertFalse(euromap77.is_event('INJ_MAXPRS'))
        self.assertFalse(euromap77.is_event('INJ_VEL1'))
        self.assertFalse(euromap77.is_event('MON_CYCLE'))

    def test_an_hour_never_got_shows_until_when_it_was_tried(self):
        h, m = int(self.slot), round(self.slot % 1 * 60)
        self.bridge.record_due(plant_time(3, h, m + 2))  # no message at all
        self.bridge.record_due(plant_time(3, h, m + 9))
        self.assertEqual(self.bridge.record_due(plant_time(3, h, m + 40)), [])  # retry time over: nothing more
        tries = self.tries()
        self.assertEqual((tries['until'], tries['reason']), (f'{h + (m + 9) // 60:02d}:{(m + 9) % 60:02d}', 'no data from the collector'))
        self.assertNotIn('gotAt', tries)
        self.assertIsNone(self.sheet()[0])

    def test_a_slot_a_person_recorded_is_left_alone(self):
        from ..services import logic

        logic.record_hour(Machine.objects.get(id='J10-30'), self.day, self.slot, {'nozzle': 250}, self.operator())
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        self.assertEqual(self.bridge.record_due(self.at_slot), [])
        self.assertEqual(self.sheet()[0], {'nozzle': 250})

    def test_an_operator_completes_the_machine_reading_without_edit_rights(self):
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        self.bridge.record_due(self.at_slot)
        op = self.client_for('operator')
        url = f'/api/logs/J10-30/{self.today}/hours/{slot_key(self.slot)}/'
        r = op.put(url, {'values': {'hold1': 55}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        values, by = self.sheet()
        self.assertEqual((values['hold1'], values['nozzle']), (55, 254.6))  # the machine's values are kept
        self.assertNotEqual(by['by'], 'opc-ua')
        self.assertIn('nozzle', by['auto'])
        self.assertEqual(op.put(url, {'values': {'hold1': 60}}, format='json').status_code, 403)  # now it's a person's reading

    def operator(self):
        from ..models import User

        return User.objects.get(username='operator')


# ---------- FANUC step records, temperature zones and the cushion monitor ----------

FMP = 'FANUCMoldingParameters'
ZN = 'InjectionUnits.InjectionUnit_1.TemperatureZones.TemperatureZone_'
EV = 'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.BrlTmpZnCycParams_'


def steps(group, *records):
    """Browsed step children as the collector publishes them: (present, {field: value}) per step."""
    out = {}
    for n, (present, fields) in enumerate(records, 1):
        out[f'{FMP}.{group}.Step.Step_{n}.IsPresent'] = present
        out.update({f'{FMP}.{group}.Step.Step_{n}.{k}': v for k, v in fields.items()})
    return out


class StepRuleTests(SimpleTestCase):
    def test_injection_velocities_and_switch_positions_follow_the_present_steps(self):
        one = euromap77.readings(steps('InjectionParameters', (True, {'Velocity': 60, 'Position': 20})))
        self.assertEqual((one['injVel1'], 'injSwitch1' in one), (60, False))  # one step: no switch position
        data = steps(
            'InjectionParameters',
            (True, {'Velocity': 60, 'Position': 20}),
            (0, {'Velocity': 99, 'Position': 99}),  # not present: skipped
            (1, {'Velocity': 40, 'Position': 10}),
            (True, {'Velocity': 30, 'Position': 5}),
        )
        out = euromap77.readings(data)
        self.assertEqual([out.get(f'injVel{i}') for i in (1, 2, 3)], [60, 40, 30])
        self.assertEqual([out.get(f'injSwitch{i}') for i in (1, 2, 3)], [10, 5, None])  # switch i = start of present step i+1

    def test_roboshot_profile_as_the_gateway_sends_it(self):
        # D1513: Step_n.Position is where step n starts (Step_1 has none); unused steps are null.
        b = f'{FMP}.InjectionParameters.Step_'
        data = {'injection_velocity_1': 90.0, 'injection_velocity_2': 120.0, 'injection_velocity_3': 65.0,
                f'{b}2.Position': 128.0, f'{b}3.Position': 28.0, f'{b}4.Velocity': None, f'{b}4.Position': None}
        out = euromap77.readings(data)
        self.assertEqual([out.get(f'injVel{i}') for i in (1, 2, 3, 4)], [90.0, 120.0, 65.0, None])
        self.assertEqual([out.get(f'injSwitch{i}') for i in (1, 2, 3)], [128.0, 28.0, None])

    def test_the_step_count_decides_which_steps_are_used(self):
        # Count 2 (FANUCMoldingParameters.InjectionParameters.Step): step 3 is left over from an
        # earlier recipe (injection_velocity_3 is always subscribed) and is not used.
        b = f'{FMP}.InjectionParameters.Step_'
        data = {f'{FMP}.InjectionParameters.Step': 2, 'injection_velocity_1': 90.0, 'injection_velocity_2': 120.0,
                'injection_velocity_3': 65.0, f'{b}2.Position': 128.0, f'{b}3.Position': 28.0}
        out = euromap77.readings(data)
        self.assertEqual([out.get(f'injVel{i}') for i in (1, 2, 3)], [90.0, 120.0, None])
        self.assertEqual([out.get(f'injSwitch{i}') for i in (1, 2)], [128.0, None])

    def test_hold_steps_give_pressure_and_time(self):
        out = euromap77.readings(steps('PackParameters', (True, {'Pressure': 55, 'Time': 3}), (False, {'Pressure': 1, 'Time': 1}), (True, {'Pressure': 50, 'Time': 2})))
        self.assertEqual((out['hold1'], out['holdTime1'], out['hold2'], out['holdTime2']), (55, 3, 50, 2))
        self.assertNotIn('hold3', out)

    def test_an_array_of_step_records_works_too(self):
        out = euromap77.readings({f'{FMP}.InjectionParameters.Step': [{'IsPresent': True, 'Velocity': 70, 'Position': 25}, {'IsPresent': True, 'Velocity': 35, 'Position': 8}]})
        self.assertEqual((out['injVel1'], out['injSwitch1'], out['injVel2']), (70, 8, 35))

    def test_shot_size_and_decompression_are_settings(self):
        data = {**steps('ExtruderParameters', (True, {'Position': 20.0}), (True, {'Position': 39.8})), f'{FMP}.ExtruderParameters.Decompression.Position': 5.0,
                f'{FMP}.ExtruderParameters.Decompression.Velocity': 12.5}
        out = euromap77.readings(data)
        self.assertEqual((out['shotSize'], out['decompDist'], out['decompVel']), (39.8, 5.0, 12.5))
        self.assertEqual(euromap77.node_for('INJ_DECV')['kind'], 'derived')

    def test_back_pressure_and_rotation_from_first_present_recovery_step(self):
        data = steps('ExtruderParameters', (False, {'BackPressure': 99, 'Rotation': 999}),
                     (True, {'BackPressure': 10.0, 'Rotation': 120.0, 'Position': 30.0}),
                     (True, {'BackPressure': 8.0, 'Rotation': 100.0, 'Position': 39.8}))
        out = euromap77.readings(data)
        self.assertEqual((out['back'], out['rotation'], out['shotSize']), (10.0, 120.0, 39.8))

    def test_present_zones_become_zone_1_onwards_and_the_feeding_zone_the_hopper_throat(self):
        zones = {1: (True, False), 2: (True, False), 3: (False, False), 4: (True, False), 5: (True, True)}
        data = {}
        for n, (present, feeding) in zones.items():
            data[f'{ZN}{n}.IsPresent'] = present
            data[f'{ZN}{n}.IsFeedingZone'] = feeding
            data[f'{EV}{n}.ActualTemperature'] = 200.0 + n
        out = euromap77.readings(data)
        self.assertEqual(out['nozzle'], 201.0)
        self.assertEqual((out['zone1'], out['zone2'], out['throat']), (202.0, 204.0, 205.0))
        self.assertNotIn('zone3', out)  # zone 3 isn't fitted, zone 5 is the feed throat

    def test_without_zone_flags_the_fixed_numbering_stays(self):
        self.assertEqual(euromap77.readings({f'{EV}2.ActualTemperature': 255.0})['zone1'], 255.0)

    def test_the_plant_collectors_own_names(self):
        out = euromap77.readings({
            'injection_velocity_1': 60, 'injection_velocity_2': 0, 'injection_velocity_3': 0,
            'injection_hold_on_pressure': 55, 'injection_hold_on_time': 3, 'injection_shot_size': 39.8,
            'injection_decompression_distance': 5, 'injection_decompression_velocity': 6, 'RCV_Standard': 0.88, 'Cycle_Time': 16.6,
            f'{FMP}.ExtruderParameters.Step_1.BackPressure': 10, f'{FMP}.ExtruderParameters.Step_1.ScrewRotation': 120,
        })
        self.assertEqual((out['injVel1'], out['hold1'], out['holdTime1'], out['shotSize']), (60, 55, 3, 39.8))
        self.assertEqual((out['decompDist'], out['decompVel'], out['back'], out['rotation']), (5, 6, 10, 120))
        self.assertNotIn('injVel2', out)  # an unused step
        self.assertEqual(len(out), 10)

    def test_the_machines_cushion_monitor_limits(self):
        data = {f'{FMP}.ProcessMonitor.CushionStroke.Upper': 4.7, f'{FMP}.ProcessMonitor.CushionStroke.Lower': 2.7}
        self.assertEqual(euromap77.machine_limits(data), {'cushion': {'lower': 2.7, 'upper': 4.7}})
        self.assertEqual(euromap77.machine_limits({}), {})

    def test_the_machines_injection_time_monitor_limits(self):
        data = {f'{FMP}.ProcessMonitor.InjectionTime.Upper': 0.72, f'{FMP}.ProcessMonitor.InjectionTime.Lower': 0.62,
                f'{FMP}.ProcessMonitor.CushionStroke.Upper': 4.7}
        self.assertEqual(euromap77.machine_limits(data), {'injection': {'lower': 0.62, 'upper': 0.72}, 'cushion': {'lower': None, 'upper': 4.7}})

class MachineLimitLogTests(AutoLogTests):
    def test_the_machines_cushion_limits_are_kept_with_the_slot(self):
        shot = {**FULL_SHOT, f'{FMP}.ProcessMonitor.CushionStroke.Upper': 4.7, f'{FMP}.ProcessMonitor.CushionStroke.Lower': 2.7}
        self.bridge.apply(collector_message('J1030', **shot))
        self.bridge.record_due(self.at_slot)
        self.assertEqual(self.sheet()[1]['machineLimits'], {'cushion': {'lower': 2.7, 'upper': 4.7}})
        op = self.client_for('operator')
        op.put(f'/api/logs/J10-30/{self.today}/hours/{slot_key(self.slot)}/', {'values': {'hold1': 55}}, format='json')
        self.assertEqual(self.sheet()[1]['machineLimits'], {'cushion': {'lower': 2.7, 'upper': 4.7}})  # kept when completed


TZ = 'InjectionUnits.InjectionUnit_1.TemperatureZones.TemperatureZone_'
# Machine 26 (J1033) as probed: zone names, set values and the shot's actuals.
J1033_ZONES = {
    **{f'{TZ}{n}.Name': name for n, name in [(1, 'Feeding2'), (2, 'Feeding1'), (3, 'Barrel6'), (4, 'Barrel5'), (5, 'Barrel4'), (6, 'Barrel3'),
                                              (7, 'Barrel2'), (8, 'Barrel1'), (9, 'Nozzle Adapter1'), (10, 'Nozzle2'), (11, 'Nozzle1')]},
    **{f'{TZ}{n}.NominalTemperature': t for n, t in [(2, 55.0), (6, 270.0), (7, 280.0), (8, 310.0), (11, 330.0)]},
    **{f'{EV}{n}.ActualTemperature': t for n, t in [(2, 55.0), (6, 269.9), (7, 280.0), (8, 309.9), (11, 330.0)]},
}


class MachineSetTests(SimpleTestCase):
    def test_the_set_values_land_on_the_same_rows_as_the_actuals(self):
        sets = euromap77.machine_sets(J1033_ZONES)
        self.assertEqual(sets, {'nozzle': 330.0, 'zone1': 310.0, 'zone2': 280.0, 'zone3': 270.0, 'throat': 55.0})
        actual = euromap77.readings(J1033_ZONES)
        self.assertEqual((actual['nozzle'], actual['zone1'], actual['zone3'], actual['throat']), (330.0, 309.9, 269.9, 55.0))

    def test_nothing_without_set_values(self):
        self.assertEqual(euromap77.machine_sets({}), {})
        self.assertEqual(euromap77.machine_sets({k: v for k, v in J1033_ZONES.items() if 'Nominal' not in k}), {})


class MachineSetLogTests(AutoLogTests):
    def test_the_set_values_are_kept_with_the_slot(self):
        self.bridge.apply(collector_message('J1030', **{**FULL_SHOT, f'{TZ}1.Name': 'Nozzle1', f'{TZ}1.NominalTemperature': 255.0}))
        self.bridge.record_due(self.at_slot)
        self.assertEqual(self.sheet()[1]['machineSets'], {'nozzle': 255.0})
        op = self.client_for('operator')
        op.put(f'/api/logs/J10-30/{self.today}/hours/{slot_key(self.slot)}/', {'values': {'hold1': 55}}, format='json')
        self.assertEqual(self.sheet()[1]['machineSets'], {'nozzle': 255.0})  # kept when completed


class SecondsGatewayTests(SimpleTestCase):
    """The plant's FANUC gateway sends durations in seconds (the default FANUC_DURATION_UNIT=s).
    Values from a real probe of J1032, keys as MPCR's collector publishes them."""

    def test_durations_in_seconds_and_current_collector_keys(self):
        from integrations.fanuc.euromap77 import from_collector

        E = 'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.'
        data = {'machinename': 'J1032', 'cycle_time': 17.99, E + 'InjectionTime': 0.891, E + 'DosingTime': 3.31, E + 'MinimumCushion': 3.58}
        name, _, fields, _ = from_collector({'machine_node': 'IMM_FANUC_ROBOSHOT0025', 'data': data})
        self.assertEqual(name, 'J1032')
        self.assertEqual({k: fields[k] for k in ('cycle', 'injection', 'recovery', 'cushion')}, {'cycle': 17.99, 'injection': 0.891, 'recovery': 3.31, 'cushion': 3.58})


# ---------- Case 1: tool change and continuous monitoring ----------


@override_settings(FANUC_DURATION_UNIT='ms', FANUC_LIVE_CHECK_SECONDS=0, FANUC_LIVE_CONFIRM_SECONDS=0)
class ToolChangeTests(PlantTestCase):
    def setUp(self):
        super().setUp()
        from integrations.fanuc.bridge import Bridge

        self.bridge = Bridge()

    def notes(self, kind):
        from ..models import Notification

        return list(Notification.objects.filter(type=kind, machine_id='J10-30').order_by('id'))

    def test_the_first_tool_is_remembered_without_a_notification(self):
        self.bridge.apply(collector_message('J1030', tool='M1098'))
        self.assertEqual(Machine.objects.get(id='J10-30').tool, 'M1098')
        self.assertEqual(self.notes('tool'), [])
        self.bridge.apply(collector_message('J1030', tool='M1098'))  # same tool again: nothing
        self.assertEqual(self.notes('tool'), [])

    def test_the_live_tool_and_part_number_are_kept(self):
        self.bridge.apply(collector_message('J1030', tool='ML996', Part_Number=['MSI61854650         ']))
        m = Machine.objects.get(id='J10-30')
        self.assertEqual((m.tool, m.live_part), ('ML996', 'MSI61854650'))
        self.assertEqual(m.to_dict()['livePart'], 'MSI61854650')
        self.bridge.apply(collector_message('J1030', ProductName='P-2'))
        self.assertEqual(Machine.objects.get(id='J10-30').live_part, 'P-2')

    def test_the_machine_master_follows_the_reported_mold_and_part(self):
        from ..models import AuditEntry, Mold, Part

        # A mold that makes several parts: the part the machine reports wins over the mold's own.
        Part.objects.create(part_no='MSI-OTHER', part_name='Other part')
        Mold.objects.filter(no='M1056').update(part_no='MSI60983822')
        Machine.objects.filter(id='J10-30').update(mold='', part_no='')
        self.bridge.apply(collector_message('J1030', tool='M1056', Part_Number=['MSI-OTHER   ']))  # the first tool heard of
        m = Machine.objects.get(id='J10-30')
        self.assertEqual((m.mold, m.part_no, m.part_name), ('M1056', 'MSI-OTHER', 'Other part'))
        self.assertEqual(self.notes('tool'), [])  # the first tool: no notification
        self.assertTrue(AuditEntry.objects.filter(area='Mold changed', text__contains='mold — → M1056').exists())
        # A part not in the parts master is added to it and taken
        self.bridge.apply(collector_message('J1030', tool='M1056', Part_Number='NOT-IN-MASTER'))
        self.assertEqual(Machine.objects.get(id='J10-30').part_no, 'NOT-IN-MASTER')
        self.assertTrue(Part.objects.filter(part_no='NOT-IN-MASTER').exists())

    def test_a_tool_change_notifies_and_takes_the_tools_standards(self):
        from ..models import AuditEntry

        self.bridge.apply(collector_message('J1030', tool='M1098'))
        self.bridge.apply(collector_message('J1030', tool='m-1056'))  # mold number apart from punctuation / case
        m = Machine.objects.get(id='J10-30')
        self.assertEqual((m.tool, m.mold, m.part_no), ('m-1056', 'M1056', 'MSI60983822'))
        self.assertEqual(self.notes('tool'), [])  # no recipe for J10-30 · MSI60983822 · M1056: no notification
        entry = AuditEntry.objects.get(text__contains='tool changed M1098 → m-1056')  # but always audited
        self.assertEqual((entry.area, entry.by), ('Mold changed', 'OPC-UA'))
        self.assertIn('default limits apply', entry.text)
        # back to the original tool: its approved recipe applies again, so it notifies
        self.bridge.apply(collector_message('J1030', tool='M1098'))
        [n] = self.notes('tool')
        self.assertEqual((n.param, n.detail, n.actor_role), ('Tool change', 'm-1056 → M1098', 'Auto'))
        self.assertIn('Standards R-009', n.note)

    def test_a_recipe_is_made_for_what_the_machine_runs(self):
        from ..models import AuditEntry, Recipe
        from ..services import logic

        self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_8', Part_Number=['MSI-NEW-2  ']))
        [r] = Recipe.objects.filter(machine_id='J10-30', part_no='MSI-NEW-2', mold='NEW_TOOL_8')
        [v] = r.versions.all()
        self.assertEqual((v.v, v.status, v.created_by, v.approved_by), (1, 'active', 'OPC-UA', 'OPC-UA'))  # approved automatically
        self.assertTrue(v.rows and all(row['std'] is None for row in v.rows))  # nothing made up
        self.assertTrue(AuditEntry.objects.filter(area='Parameter master', text__startswith=f'{r.id} created').exists())
        self.assertTrue(AuditEntry.objects.filter(area='Parameter master', text__startswith=f'{r.id} v1 approved automatically').exists())
        # the same again, or back and forth: never a second recipe
        before = Recipe.objects.count()
        self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_8', Part_Number='MSI-NEW-2'))
        self.bridge.apply(collector_message('J1030', tool='M1098'))
        self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_8', Part_Number='MSI-NEW-2'))
        self.assertEqual(Recipe.objects.filter(machine_id='J10-30', mold='NEW_TOOL_8').count(), 1)
        self.assertLessEqual(Recipe.objects.count() - before, 1)  # at most the one for M1098's part

    def test_without_auto_approval_the_recipe_waits_as_a_draft_then_is_approved_once_switched_on(self):
        from django.test import override_settings

        from ..models import Recipe
        from ..services import logic

        with override_settings(AUTO_APPROVE_RECIPES=False):
            self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_9', Part_Number='MSI-NEW-3'))
            [v] = Recipe.objects.get(machine_id='J10-30', mold='NEW_TOOL_9').versions.all()
            self.assertEqual(v.status, 'draft')
            self.assertFalse(logic.has_standards(Machine.objects.get(id='J10-30')))  # a draft checks nothing
        logic.ensure_recipe(Machine.objects.get(id='J10-30'))  # the machine still runs it
        v.refresh_from_db()
        self.assertEqual((v.status, v.approved_by), ('active', 'OPC-UA'))

    def test_a_draft_a_person_filled_in_is_not_approved_automatically(self):
        from ..models import Recipe
        from ..services import logic

        with self.settings(AUTO_APPROVE_RECIPES=False):
            self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_10', Part_Number='MSI-NEW-4'))
        [v] = Recipe.objects.get(machine_id='J10-30', mold='NEW_TOOL_10').versions.all()
        v.rows[0]['std'] = 250
        v.save()
        logic.ensure_recipe(Machine.objects.get(id='J10-30'))
        v.refresh_from_db()
        self.assertEqual(v.status, 'draft')  # waits for an admin

    def test_every_draft_without_standards_is_approved_without_an_admin(self):
        from ..models import Recipe, RecipeVersion
        from ..services import logic

        with self.settings(AUTO_APPROVE_RECIPES=False):
            self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_11', Part_Number='MSI-NEW-5'))
        recipe = Recipe.objects.get(machine_id='J10-30', mold='NEW_TOOL_11')
        [v] = recipe.versions.all()
        v.rows = v.rows[:3]  # made earlier with other parameters, or by a person: still no standards
        v.created_by = 'someone'
        v.save()
        self.assertEqual(logic.auto_approve_all(), [recipe.id])
        v.refresh_from_db()
        self.assertEqual((v.status, v.approved_by), ('active', 'OPC-UA'))
        # a blank draft never replaces an approved version
        RecipeVersion.objects.create(recipe=recipe, v=2, status='draft', rows=v.rows, created_by='someone')
        self.assertEqual(logic.auto_approve_all(), [])
        self.assertEqual(recipe.versions.get(v=2).status, 'draft')

    def test_a_tool_and_part_not_in_the_masters_are_added(self):
        from ..models import AuditEntry, Mold, Part
        from ..services import logic

        self.bridge.apply(collector_message('J1030', tool='M1098'))
        self.bridge.apply(collector_message('J1030', tool='NEW_TOOL_7', Part_Number=['MSI-NEW-1   ']))
        m = Machine.objects.get(id='J10-30')
        self.assertEqual((m.tool, m.mold, m.part_no), ('NEW_TOOL_7', 'NEW_TOOL_7', 'MSI-NEW-1'))
        mold = Mold.objects.get(no='NEW_TOOL_7')
        self.assertEqual((mold.part_no, mold.machines), ('MSI-NEW-1', ['J10-30']))
        self.assertTrue(Part.objects.filter(part_no='MSI-NEW-1').exists())
        self.assertTrue(AuditEntry.objects.filter(text__contains='added part MSI-NEW-1 to the part master, mold NEW_TOOL_7').exists())
        rows = logic.rows_for(m)
        self.assertTrue(rows and all(r.get('lower') is None and r.get('upper') is None for r in rows))  # blank standards: nothing is checked
        self.assertEqual(self.notes('tool'), [])
        # another machine running the same tool is added to the mold's machines
        self.bridge.apply(collector_message('J1031', tool='new-tool-7'))
        self.assertEqual(Mold.objects.get(no='NEW_TOOL_7').machines, ['J10-30', 'J10-31'])
        self.assertEqual(Mold.objects.filter(no__icontains='tool').count(), 1)  # no second mold for it

    def test_supervisors_see_the_tool_change_and_nobody_must_act(self):
        self.bridge.apply(collector_message('J1030', tool='M1056'))
        self.bridge.apply(collector_message('J1030', tool='M1098'))  # M1098 has an approved recipe
        items = [x for x in self.client_for('supervisor').get('/api/notifications/').json() if x['type'] == 'tool']
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0]['action'])
        self.assertTrue(items[0]['unread'])

    def cushion_row(self):
        from ..services import logic

        return next(r for r in logic.rows_for(Machine.objects.get(id='J10-30')) if r['key'] == 'cushion')

    def shot(self, cushion):
        return collector_message('J1030', tool='M1098', **{'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.MinimumCushion': cushion})

    def test_a_parameter_out_of_limits_becomes_a_live_alert_and_clears_again(self):
        row = self.cushion_row()
        self.bridge.apply(self.shot(row['upper'] + 1))
        m = Machine.objects.get(id='J10-30')
        self.assertEqual(list(m.live_alerts), ['cushion'])
        self.assertEqual(m.live_alerts['cushion']['direction'], 'high')
        self.assertEqual(m.to_dict()['liveAlerts'][0]['key'], 'cushion')
        [n] = self.notes('live')
        self.assertEqual((n.param, n.dev_id), (row['label'], 'live-cushion'))
        self.bridge.apply(self.shot(row['upper'] + 2))  # still out: no second notification
        self.assertEqual(len(self.notes('live')), 1)
        self.bridge.apply(self.shot(row['std']))  # back in limits
        self.assertEqual(Machine.objects.get(id='J10-30').live_alerts, {})

    @override_settings(FANUC_LIVE_CONFIRM_SECONDS=30)
    def test_one_odd_shot_is_not_an_alert(self):
        from unittest import mock

        row = self.cushion_row()
        with mock.patch('integrations.fanuc.bridge.time.monotonic', return_value=1000.0):
            self.bridge.apply(self.shot(row['upper'] + 1))
        self.assertEqual(Machine.objects.get(id='J10-30').live_alerts, {})
        with mock.patch('integrations.fanuc.bridge.time.monotonic', return_value=1040.0):
            self.bridge.apply(self.shot(row['upper'] + 1))  # still out 40 s later: now it is
        self.assertEqual(list(Machine.objects.get(id='J10-30').live_alerts), ['cushion'])

    def test_without_an_approved_recipe_there_is_no_alert_or_deviation(self):
        from ..models import Deviation, Recipe, User
        from ..services import logic

        row = self.cushion_row()
        Recipe.objects.filter(machine_id='J10-30').delete()  # J10-30 now runs on the default standards
        m = Machine.objects.get(id='J10-30')
        self.assertFalse(logic.has_standards(m))
        self.bridge.apply(self.shot(row['upper'] + 5))
        self.assertEqual(Machine.objects.get(id='J10-30').live_alerts, {})
        self.assertEqual(self.notes('live'), [])
        logic.record_hour(m, logic.production_date(), 7, {'cushion': row['upper'] + 5}, User.objects.get(username='operator'))
        self.assertFalse(Deviation.objects.filter(log__machine_id='J10-30').exists())

    def test_a_tool_change_clears_the_old_tools_alerts(self):
        self.bridge.apply(self.shot(self.cushion_row()['upper'] + 1))
        self.bridge.apply(collector_message('J1030', tool='M1056'))
        self.assertEqual(Machine.objects.get(id='J10-30').live_alerts, {})


# ---------- Case 2: hourly snapshot at minute 55 ----------


def snapshot(at, name='J1030', **data):
    return {**collector_message(name, **data), 'snapshot': at.isoformat()}


@override_settings(FANUC_DURATION_UNIT='ms')
class SnapshotTests(PlantTestCase):
    def setUp(self):
        super().setUp()
        from integrations.fanuc.bridge import Bridge

        from ..services import logic

        Machine.objects.filter(id='J10-30').update(data_source='auto')
        self.bridge = Bridge()
        self.day = logic.production_date()

    def sheet(self, slot):
        from ..models import ParameterLog

        log = ParameterLog.objects.filter(machine_id='J10-30', date=self.day).first()
        return (log.recorded.get(slot_key(slot)), log.recorded_by.get(slot_key(slot))) if log else (None, None)

    def test_minute_55_belongs_to_the_coming_hours_slot(self):
        from datetime import timedelta

        self.assertEqual(self.bridge.snapshot_slot(plant_time(3, 6, 55)), (self.day, 7))
        self.assertEqual(self.bridge.snapshot_slot(plant_time(3, 13, 55)), (self.day, 14))  # shift A → shift B's first reading
        self.assertEqual(self.bridge.snapshot_slot(plant_time(4, 2, 55)), (self.day, 27))  # night shift, same production day
        self.assertEqual(self.bridge.snapshot_slot(plant_time(4, 5, 55)), (self.day + timedelta(days=1), 6))  # 4 Nov 05:55 → 4 Nov 06:00, the shift-start reading
        self.assertEqual(self.bridge.snapshot_slot(plant_time(3, 6, 10)), (self.day, 7))  # still due within the hour

    def test_with_readings_every_two_hours_only_the_last_snapshot_counts(self):
        from ..models import Shift

        Shift.objects.update(interval=120)
        self.assertEqual(self.bridge.snapshot_slot(plant_time(3, 6, 55)), (self.day, None))
        self.assertEqual(self.bridge.snapshot_slot(plant_time(3, 7, 55)), (self.day, 8))

    def test_a_snapshot_fills_its_slot_once(self):
        at = plant_time(3, 10, 55)
        hit = self.bridge.record_snapshot(snapshot(at, **FULL_SHOT))
        self.assertEqual(hit[:2], ('J10-30', 11))
        values, by = self.sheet(11)
        self.assertEqual((values['nozzle'], values['cycle'], by['by']), (254.6, 26.15, 'opc-ua'))
        self.assertIsNone(self.bridge.record_snapshot(snapshot(at, **FULL_SHOT)))  # not twice

    def test_a_slot_a_person_recorded_is_left_alone(self):
        from ..models import User
        from ..services import logic

        logic.record_hour(Machine.objects.get(id='J10-30'), self.day, 12, {'nozzle': 250}, User.objects.get(username='operator'))
        self.assertIsNone(self.bridge.record_snapshot(snapshot(plant_time(3, 11, 55), **FULL_SHOT)))
        self.assertEqual(self.sheet(12)[0], {'nozzle': 250})

    def test_alarm_and_manual_machines_are_not_recorded(self):
        Machine.objects.filter(id='J10-30').update(status='alarm')
        shot = {k: v for k, v in FULL_SHOT.items() if k != 'operating_status'}
        self.assertIsNone(self.bridge.record_snapshot(snapshot(plant_time(3, 12, 55), **shot)))
        self.assertIsNone(self.bridge.record_snapshot(snapshot(plant_time(3, 12, 55), name='J1025', **FULL_SHOT)))

    def test_a_failed_snapshot_is_noted_and_the_retry_fills_the_hour(self):
        from ..models import ParameterLog

        Machine.objects.filter(id='J10-30').update(status='alarm')
        shot = {k: v for k, v in FULL_SHOT.items() if k != 'operating_status'}
        self.bridge.record_snapshot(snapshot(plant_time(3, 12, 55), **shot))  # alarm at 12:55
        log = ParameterLog.objects.get(machine_id='J10-30', date=self.day)
        self.assertEqual(log.auto_tries['13'], {'from': '12:55', 'until': '12:55', 'reason': 'machine in alarm'})
        self.bridge.apply(collector_message('J1030', **FULL_SHOT))
        self.assertEqual([d[:2] for d in self.bridge.record_due(plant_time(3, 13, 3))], [('J10-30', 13)])
        log.refresh_from_db()
        self.assertEqual(log.auto_tries['13']['gotAt'], '13:03')
        self.assertIn('autoTries', log.to_dict())

    def test_the_snapshot_time_counts_not_the_arrival(self):
        from datetime import timezone as tz

        hit = self.bridge.record_snapshot(snapshot(plant_time(3, 8, 55).astimezone(tz.utc), **FULL_SHOT))  # sent in UTC
        self.assertEqual(hit[1], 9)



def zones(*named):
    """Collector data for barrel zones given as (name, temperature); name None = not sent."""
    ev = 'ROBOSHOTCycleParametersEvent.InjUnitCycParams_1.BrlTmpZnCycParams_'
    data = {}
    for n, (name, t) in enumerate(named, 1):
        if t is not None:
            data[f'{ev}{n}.ActualTemperature'] = t
        if name is not None:
            data[f'{ev}{n}.Name'] = name
    return data


class BarrelZoneTests(SimpleTestCase):
    def test_zones_are_placed_by_their_names(self):
        # As the plant gateway sends them (zone 1 at the hopper … zone 11 at the nozzle).
        data = zones(
            ('Feeding2', None), ('Feeding1', 55), ('Barrel6', None), ('Barrel5', None), ('Barrel4', None),
            ('Barrel3', 270), ('Barrel2', 290), ('Barrel1', 315), ('Nozzle Adapter1', None), ('Nozzle2', None), ('Nozzle1', 330.2),
        )
        r = euromap77.readings(data)
        self.assertEqual((r['nozzle'], r['throat']), (330.2, 55))
        self.assertEqual([r['zone1'], r['zone2'], r['zone3']], [315, 290, 270])
        self.assertNotIn('zone4', r)

    def test_names_from_the_temperature_zones_folder(self):
        # D5-15: the event carries only the temperatures; the names (and IsPresent) come from
        # InjectionUnits…TemperatureZones. The present flags must not override the names.
        names = ['Feeding2', 'Feeding1', 'Barrel6', 'Barrel5', 'Barrel4', 'Barrel3', 'Barrel2', 'Barrel1',
                 'Nozzle Adapter1', 'Nozzle2', 'Nozzle1']
        data = zones(*[(None, t) for t in (None, 55.0, None, None, None, 240.0, 250.0, 250.0, None, None, 255.0)])
        tz = 'InjectionUnits.InjectionUnit_1.TemperatureZones.TemperatureZone_'
        for n, name in enumerate(names, 1):
            data[f'{tz}{n}.Name'] = name
            data[f'{tz}{n}.IsPresent'] = n in (2, 6, 7, 8, 11)
            data[f'{tz}{n}.ActualTemperature'] = None
        r = euromap77.readings(data)
        self.assertEqual((r['nozzle'], r['throat']), (255.0, 55.0))
        self.assertEqual([r['zone1'], r['zone2'], r['zone3']], [250.0, 250.0, 240.0])
        self.assertNotIn('zone4', r)

    def test_adapter_and_second_nozzle_are_not_the_nozzle(self):
        data = zones(('Feeding2', 40), ('Feeding1', 55), ('Barrel1', 300), ('Nozzle Adapter1', 310), ('Nozzle2', 320), ('Nozzle1', 330))
        r = euromap77.readings(data)
        self.assertEqual((r['nozzle'], r['throat'], r['zone1']), (330, 55, 300))

    def test_without_names_a_cool_zone_among_hot_bands_is_the_throat(self):
        r = euromap77.readings(zones((None, 255.0), (None, 55.0), (None, 250.0), (None, 245.0)))
        self.assertEqual((r['nozzle'], r['throat'], r['zone1'], r['zone2']), (255.0, 55.0, 250.0, 245.0))

    def test_a_cold_machine_has_no_throat_guess(self):
        r = euromap77.readings(zones((None, 30.0), (None, 31.0), (None, 30.0)))
        self.assertNotIn('throat', r)
        self.assertEqual((r['zone1'], r['zone2']), (31.0, 30.0))

    def test_mtc_and_dryer_come_from_the_peripherals_and_mold_from_nothing_yet(self):
        p = 'ROBOSHOTCycleParametersEvent.Peripheral.'
        r = euromap77.readings({p + 'Dryer.TemperatureTo': 100.0, p + 'Mold_1.TemperatureFrom': 55.0, p + 'Mold_1.TemperatureTo': 40.6})
        self.assertEqual((r['mtc'], r['dryer']), (40.6, 100.0))
        self.assertNotIn('mold', r)  # TemperatureFrom is not the mould temperature

    def test_a_peripheral_reading_zero_is_not_connected(self):
        r = euromap77.readings({'ROBOSHOTCycleParametersEvent.Peripheral.Dryer.TemperatureTo': 0.0})
        self.assertNotIn('dryer', r)

