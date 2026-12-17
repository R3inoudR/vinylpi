"""Native session membership, endpoint migration and ownership without LAN I/O."""
from dataclasses import dataclass
import importlib.util
from types import SimpleNamespace
import unittest
from uuid import UUID

from vinylpi.cast_native import NativeCastSession
from vinylpi.casting import CastMembershipError, CastSession, Device, PlaybackManager

URL = 'http://192.168.1.10:8001/vinyl.mp3'


def uid(number):
    return UUID(int=number)


@dataclass(frozen=True)
class Info:
    uuid: UUID
    host: str
    port: int = 8009
    cast_type: str = 'audio'
    friendly_name: str = 'Speaker'
    services: frozenset = frozenset()


class Network:
    def __init__(self):
        self.infos = {'cast:'+str(uid(i)): Info(uid(i), '192.168.1.'+str(20+i), friendly_name='Speaker '+str(i)) for i in range(1, 10)}
        self.members, self.owner, self.url = set(), None, ''
        self.session_id, self.loads, self.changes = 'session-one', [], []
        self.volumes = {ident: dict(volume=.2, muted=False) for ident in self.infos}
        self.static_groups = {}
        self.capable, self.video, self.respond, self.migrate = True, False, True, True
        self.failed, self.redirect_host, self.foreign, self.stops = set(), None, False, []
        self.connections = []

    def controller(self, info):
        result = CastSession(FakeCast(self, info))
        self.connections.append(result)
        return result

    def mz(self, ident):
        return FakeMultizone(self, ident)


class FakeCast:
    def __init__(self, network, info):
        self.network, self.cast_info = network, info
        self.socket_client = SimpleNamespace(is_connected=True)
        self.media_controller = self
        self.handlers, self.commands = [], []

    @property
    def status(self):
        n, info = self.network, self.cast_info
        values = n.volumes.get('cast:'+str(info.uuid), dict(volume=.2, muted=False))
        if self.network.owner == info.uuid:
            return SimpleNamespace(app_id='OTHER' if n.foreign else 'APP', session_id=n.session_id,
                                   content_id=n.url, player_state='PLAYING', volume_level=values['volume'], volume_muted=values['muted'])
        return SimpleNamespace(app_id=None, session_id=None, content_id='', player_state='IDLE',
                               volume_level=values['volume'], volume_muted=values['muted'])

    def play_media(self, url, content_type, **kwargs):
        n = self.network
        n.loads.append((self.cast_info.uuid, url))
        n.url, n.owner, n.foreign = url, self.cast_info.uuid, False
        n.members = set(n.static_groups.get(self.cast_info.uuid, {self.cast_info.uuid}))

    def register_handler(self, handler):
        self.handlers.append(handler)

    def unregister_handler(self, handler):
        self.handlers.remove(handler)

    def update_status(self):
        pass

    def stop(self):
        self.network.stops.append(self.cast_info.uuid)

    def set_volume(self, value):
        self.network.volumes['cast:'+str(self.cast_info.uuid)]['volume'] = value
        self.commands.append(('volume', value))

    def set_volume_muted(self, value):
        self.network.volumes['cast:'+str(self.cast_info.uuid)]['muted'] = value
        self.commands.append(('mute', value))

    def disconnect(self, timeout=None):
        self.socket_client.is_connected = False


class FakeMultizone:
    def __init__(self, network, ident):
        self.network, self.ident, self.listeners = network, ident, []

    def register_listener(self, listener):
        self.listeners.append(listener)

    @property
    def members(self):
        if self.network.owner == self.ident:
            return [str(member) for member in self.network.members]
        return [str(member) for member in self.network.static_groups.get(self.ident, {self.ident})]

    @property
    def playback_session(self):
        return SimpleNamespace(app_allows_grouping=self.network.capable, is_video_content=self.network.video)

    def update_members(self):
        for listener in self.listeners:
            listener.multizone_status_received()

    def set_playback_devices(self, session_id, infos, callback_function):
        n = self.network
        n.changes.append((session_id, {info.uuid for info in infos}))
        if not n.respond:
            callback_function(False, {'type':'INVALID_REQUEST'})
            return
        n.members = {info.uuid for info in infos} - n.failed
        endpoint = None
        if n.migrate:
            n.owner, n.session_id = uid(100+len(n.changes)), 'session-'+str(len(n.changes))
            host = n.redirect_host or next(info.host for info in infos if info.uuid in n.members)
            endpoint = dict(deviceId=str(n.owner), ipAddress=host, port=32000+len(n.changes), sessionId=n.session_id)
            update = SimpleNamespace(session_endpoint=SimpleNamespace(device_id=endpoint['deviceId'],host=host,port=endpoint['port'],session_id=n.session_id))
            for listener in self.listeners:
                listener.multizone_playback_session_updated(update)
        callback_function(not n.failed, dict(type='PLAYBACK_SESSION_UPDATED', failedDevices=[str(i) for i in n.failed], **({'sessionEndpoint':endpoint} if endpoint else {})))


class Provider:
    native_cast = True
    label = 'Google Cast'

    def __init__(self, network):
        self.network, self.infos = network, network.infos

    def available(self):
        return True

    def connect(self, device):
        return self.connect_info(self.infos[device.id])

    def connect_info(self, info):
        return self.network.controller(info)

    def connect_native(self, device):
        return NativeCastSession(self, device, controller_factory=self.network.mz, wait_timeout=.01)

    def discover(self, hosts):
        return [Device(ident,'cast',info.friendly_name,info.host,info.cast_type=='group') for ident, info in self.infos.items()]

    def close(self):
        pass


class NativeCastTests(unittest.TestCase):
    def setUp(self):
        self.network = Network()
        self.provider = Provider(self.network)
        self.manager = PlaybackManager(lambda: dict(port=8001,mount='vinyl.mp3',base=''), lambda: {},
                                       providers={'cast':self.provider},route=lambda _: '192.168.1.10')
        self.addCleanup(self.manager.close)
        self.command('discover')

    def command(self, action, number=None, **values):
        ident = 'cast:'+str(uid(number)) if number is not None else None
        self.manager.command(dict(action=action, **({'device':ident} if ident else {}), **values))
        self.manager.worker.join(2)
        self.assertFalse(self.manager.worker.is_alive())
        return self.manager.view()

    def start_two(self):
        self.command('play',1)
        return self.command('play',2)

    def test_second_play_joins_native_session_and_follows_new_endpoint_without_load(self):
        state = self.start_two()
        self.assertEqual(state['error'],'')
        self.assertEqual(len(state['sessions']),2)
        self.assertEqual(len(self.network.loads),1)
        self.assertEqual(self.network.changes[0][1],{uid(1),uid(2)})
        self.assertEqual(self.manager.connection.primary.cast.cast_info.uuid,uid(101))
        self.assertTrue(all(row['owned'] for row in state['sessions']))
        self.command('play',2)
        self.assertEqual(len(self.network.changes),1)

    def test_remove_one_member_follows_endpoint_and_last_stop_stops_only_owned_session(self):
        self.start_two()
        state = self.command('stop',1)
        self.assertEqual(state['error'],'')
        self.assertEqual([row['device']['id'] for row in state['sessions']],['cast:'+str(uid(2))])
        self.assertEqual(len(self.network.loads),1)
        self.assertEqual(self.network.stops,[])
        self.assertEqual(self.manager.connection.primary.cast.cast_info.uuid,uid(102))
        self.command('stop',2)
        self.assertEqual(self.network.stops,[uid(102)])
        self.assertEqual(self.manager.view()['sessions'],[])

    def test_member_volume_and_mute_use_physical_receiver_without_group_volume(self):
        self.start_two()
        self.command('volume',2,value=38)
        self.command('mute',2,value=True)
        self.assertEqual(self.network.volumes['cast:'+str(uid(1))],dict(volume=.2,muted=False))
        self.assertEqual(self.network.volumes['cast:'+str(uid(2))],dict(volume=.38,muted=True))
        self.assertEqual(len(self.network.loads),1)
        self.assertEqual(len(self.network.changes),1)

    def test_unsupported_audio_or_video_session_keeps_first_player_and_never_loads_second(self):
        for capable,video in ((False,False),(True,True)):
            with self.subTest(capable=capable,video=video):
                self.command('play',1)
                self.network.capable,self.network.video=capable,video
                state=self.command('play',2)
                self.assertIn('cannot add',state['error'])
                self.assertEqual(len(state['sessions']),1)
                self.assertTrue(state['sessions'][0]['owned'])
                self.assertEqual(self.network.changes,[])
        self.assertEqual(len(self.network.loads),1)

    def test_rejected_change_keeps_playback_and_does_not_fall_back_to_independent_load(self):
        self.command('play',1)
        self.network.respond=False
        state=self.command('play',2)
        self.assertTrue(state['error'])
        self.assertEqual(len(state['sessions']),1)
        self.assertTrue(state['sessions'][0]['owned'])
        self.assertEqual(len(self.network.loads),1)
        self.assertEqual(self.network.stops,[])

    def test_partial_failure_reports_actual_confirmed_members(self):
        self.command('play',1)
        self.network.failed={uid(2)}
        state=self.command('play',2)
        self.assertTrue(state['error'])
        self.assertEqual([row['device']['id'] for row in state['sessions']],['cast:'+str(uid(1))])
        self.assertTrue(state['sessions'][0]['owned'])
        self.assertEqual(len(self.network.loads),1)

    def test_session_takeover_never_sends_stop_or_membership_to_foreign_source(self):
        self.start_two()
        self.network.foreign=True
        self.command('stop',1)
        self.assertEqual(self.network.stops,[])
        self.assertEqual(len(self.network.changes),1)
        self.assertEqual(self.manager.view()['sessions'],[])

    def test_callback_cannot_redirect_controller_to_unknown_or_public_host(self):
        self.command('play',1)
        self.network.redirect_host='8.8.8.8'
        state=self.command('play',2)
        self.assertTrue(state['error'])
        self.assertTrue(all(connection.cast.cast_info.host.startswith('192.168.1.') for connection in self.network.connections))
        self.assertEqual(len(self.network.loads),1)

    def test_existing_google_home_group_expands_into_individual_controls_without_loading_members(self):
        group_id='cast:'+str(uid(90))
        self.network.infos[group_id]=Info(uid(90),'192.168.1.21',cast_type='group',friendly_name='Existing home group')
        self.network.static_groups[uid(90)]={uid(1),uid(2)}
        self.command('discover')
        state=self.command('play',90)
        self.assertEqual(len(state['sessions']),2)
        self.assertEqual(len(self.network.loads),1)
        self.assertEqual(self.network.loads[0][0],uid(90))
        state=self.command('stop',1)
        self.assertEqual(len(state['sessions']),1)
        self.assertEqual(len(self.network.loads),1)

    def test_single_player_volume_remains_physical_after_returning_from_dynamic_session(self):
        self.start_two()
        self.command('stop',2)
        self.command('volume',1,value=47)
        self.manager._refresh()
        state=self.manager.view()
        self.assertEqual(state['sessions'][0]['volume'],47)
        self.assertEqual(self.network.volumes['cast:'+str(uid(1))]['volume'],.47)
        self.assertEqual(len(self.network.loads),1)

    def test_google_home_group_is_marked_as_source_without_duplicate_player_controls(self):
        group_id='cast:'+str(uid(90))
        self.network.infos[group_id]=Info(uid(90),'192.168.1.21',cast_type='group',friendly_name='Existing home group')
        self.network.static_groups[uid(90)]={uid(1),uid(2)}
        self.command('discover')
        state=self.command('play',90)
        self.assertEqual(state['cast_group_source'],group_id)
        self.assertEqual(len(state['sessions']),2)
        self.assertNotIn(group_id,{row['device']['id'] for row in state['sessions']})

    def test_existing_group_can_be_stopped_as_a_whole_even_when_dynamic_changes_are_unsupported(self):
        group_id='cast:'+str(uid(90))
        self.network.infos[group_id]=Info(uid(90),'192.168.1.21',cast_type='group',friendly_name='Existing home group')
        self.network.static_groups[uid(90)]={uid(1),uid(2)}
        self.command('discover')
        self.command('play',90)
        self.network.capable=False
        state=self.command('stop',90)
        self.assertEqual(state['sessions'],[])
        self.assertEqual(self.network.changes,[])
        self.assertEqual(self.network.stops,[uid(90)])

    def test_external_endpoint_notification_is_followed_without_reloading_media(self):
        self.start_two()
        native=self.manager.connection
        self.network.owner,self.network.session_id=uid(3),'external-session'
        native.listener.multizone_playback_session_updated(SimpleNamespace(session_endpoint=SimpleNamespace(
            device_id=str(uid(3)),host=self.network.infos['cast:'+str(uid(3))].host,port=8009,session_id='external-session')))
        self.manager._refresh()
        self.assertEqual(native.primary.cast.cast_info.uuid,uid(3))
        self.assertEqual(len(self.network.loads),1)
        self.assertTrue(all(row['owned'] for row in self.manager.view()['sessions']))

    def test_unknown_member_or_private_redirect_does_not_drop_current_players_or_connect_arbitrary_hosts(self):
        self.command('play',1)
        self.network.members={uid(1),uid(77)}
        state=self.command('play',2)
        self.assertTrue(state['error'])
        self.assertEqual(self.network.changes,[])
        self.assertEqual(len(self.network.loads),1)
        self.network.members={uid(1)}
        self.network.redirect_host='192.168.1.250'
        state=self.command('play',2)
        self.assertTrue(state['error'])
        self.assertTrue(all(connection.cast.cast_info.host!='192.168.1.250' for connection in self.network.connections))

    def test_unreachable_session_can_be_disconnected_without_claiming_remote_stop(self):
        self.start_two()
        self.manager.connection.primary.cast.socket_client.is_connected=False
        state=self.command('stop',1)
        self.assertEqual(state['sessions'],[])
        self.assertIn('audio may still be playing',state['error'])
        self.assertEqual(self.network.stops,[])

    @unittest.skipUnless(importlib.util.find_spec('pychromecast'), 'Optional Cast dependency')
    def test_real_pinned_controller_serialization_and_session_update_callbacks(self):
        from pychromecast.controllers.multizone import MultizoneController
        network=Network()
        wire_messages=[]
        class ProtocolCast(FakeCast):
            def register_handler(self, handler):
                super().register_handler(handler)
                def send(message, callback_function=None):
                    wire_messages.append(message)
                    if message['type']=='GET_STATUS':
                        members=network.members if network.owner==handler._uuid else network.static_groups.get(UUID(handler._uuid),{UUID(handler._uuid)})
                        # The real controller stores its endpoint UUID as text.
                        if network.owner is not None and str(network.owner)==handler._uuid:
                            members=network.members
                        handler.receive_message(None,dict(type='MULTIZONE_STATUS',status=dict(
                            devices=[dict(deviceId=str(member),name='Speaker') for member in members],
                            playbackSession=dict(appAllowsGrouping=True,isVideoContent=False,streamTransferSupported=True))))
                    elif message['type']=='SET_PLAYBACK_DEVICES':
                        infos=[SimpleNamespace(uuid=UUID(item['deviceId']),host=item['ipAddress'],port=item['port']) for item in message['deviceList']]
                        def reply(ok,data):
                            handler.receive_message(None,data)
                            callback_function(True,data)
                        FakeMultizone(network,UUID(handler._uuid)).set_playback_devices(message['sessionId'],infos,reply)
                    else:
                        raise AssertionError('Unexpected wire message')
                handler.send_message=send
        provider=Provider(network)
        provider.connect_info=lambda info: CastSession(ProtocolCast(network,info))
        provider.connect_native=lambda device: NativeCastSession(provider,device,controller_factory=MultizoneController,wait_timeout=.01)
        manager=PlaybackManager(lambda: dict(port=8001,mount='vinyl.mp3',base=''),lambda: {},providers={'cast':provider},route=lambda _: '192.168.1.10')
        self.addCleanup(manager.close)
        manager.devices={device.id:device for device in provider.discover([])}
        for number in (1,2):
            manager.command(dict(action='play',device='cast:'+str(uid(number))))
            manager.worker.join(2)
        self.assertEqual(manager.view()['error'],'')
        self.assertEqual(len(manager.view()['sessions']),2)
        self.assertEqual(len(network.loads),1)
        mutation=next(message for message in wire_messages if message['type']=='SET_PLAYBACK_DEVICES')
        self.assertEqual(mutation['sessionId'],'session-one')
        self.assertEqual({item['deviceId'] for item in mutation['deviceList']},{str(uid(1)),str(uid(2))})

    def test_empty_selection_and_unknown_member_do_not_send_native_request(self):
        self.command('play',1)
        with self.assertRaises(CastMembershipError):
            self.manager.connection.remove_player('cast:'+str(uid(80)))
        with self.assertRaises(CastMembershipError):
            self.manager.connection._set_devices([])
        self.assertEqual(self.network.changes,[])


if __name__=='__main__':
    unittest.main()
