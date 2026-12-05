"""Pooled SSH-соединение: идемпотентность и восстановление после отказа канала."""
import unittest
from unittest.mock import Mock

import paramiko

from managers.ssh_manager import SSHManager


class PooledConnectTests(unittest.TestCase):
    def test_connect_reuses_live_pooled_transport(self):
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.pooled = True
        transport = Mock()
        transport.is_active.return_value = True
        manager.client = Mock()
        manager.client.get_transport.return_value = transport
        manager._disconnect_locked = Mock()
        manager._connect_once = Mock()

        self.assertTrue(manager.connect())

        manager._disconnect_locked.assert_not_called()
        manager._connect_once.assert_not_called()

    def test_connect_replaces_dead_pooled_transport(self):
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.pooled = True
        transport = Mock()
        transport.is_active.return_value = False
        manager.client = Mock()
        manager.client.get_transport.return_value = transport
        manager._disconnect_locked = Mock()
        manager._connect_once = Mock()

        self.assertTrue(manager.connect())

        manager._disconnect_locked.assert_called_once_with()
        manager._connect_once.assert_called_once_with()

    def test_connect_force_replaces_live_pooled_transport(self):
        """force=True обязателен, когда is_active() врёт о пригодности сессии."""
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.pooled = True
        transport = Mock()
        transport.is_active.return_value = True
        stale = Mock()
        stale.get_transport.return_value = transport
        manager.client = stale
        manager._connect_once = Mock()

        self.assertTrue(manager.connect(force=True))

        stale.close.assert_called_once_with()
        self.assertIsNone(manager.client)
        manager._connect_once.assert_called_once_with()

    @staticmethod
    def _live_client():
        client = Mock()
        transport = client.get_transport.return_value
        transport.is_active.return_value = True
        channel = transport.open_session.return_value
        channel.recv_ready.side_effect = [True, False]
        channel.recv.return_value = b'ok'
        channel.recv_stderr_ready.return_value = False
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0
        channel.closed = False
        return client, transport, channel

    def test_channel_open_failure_reconnects_before_dispatch(self):
        for error in (paramiko.ChannelException(2, 'Connect failed'),
                      OSError('error: no more sessions')):
            with self.subTest(error=error):
                manager = SSHManager('example.test', 22, 'root', password='secret')
                manager.pooled = True
                stale, stale_transport, stale_channel = self._live_client()
                fresh, _, fresh_channel = self._live_client()
                stale_transport.open_session.side_effect = error
                manager.client = stale
                manager._connect_once = Mock(
                    side_effect=lambda **_: setattr(manager, 'client', fresh))

                self.assertEqual(manager._run_command_locked('whoami', 10, False), ('ok', '', 0))

                stale.close.assert_called_once_with()
                stale_channel.exec_command.assert_not_called()
                fresh_channel.exec_command.assert_called_once_with('whoami')
                manager._connect_once.assert_called_once()
                self.assertGreater(manager._connect_once.call_args.kwargs['timeout'], 0)
                self.assertIs(manager.client, fresh)

    def test_exec_failure_on_live_transport_does_not_replay_command(self):
        for error in (TimeoutError('exec timeout'), paramiko.SSHException('bad auth type'),
                      paramiko.SSHException('Error reading SSH protocol banner'), EOFError()):
            with self.subTest(error=error):
                manager = SSHManager('example.test', 22, 'root', password='secret')
                manager.pooled = True
                client, _, channel = self._live_client()
                channel.exec_command.side_effect = error
                manager.client = client
                manager._connect_once = Mock()

                _, message, code = manager._run_command_locked('whoami', 10, False)

                self.assertEqual(code, -1)
                self.assertIn(str(error) or type(error).__name__, message)
                channel.exec_command.assert_called_once_with('whoami')
                channel.close.assert_called_once_with()
                client.close.assert_not_called()
                manager._connect_once.assert_not_called()
                self.assertIs(manager.client, client)

    def test_disconnect_clears_transport_bound_caches(self):
        """После смены transports старые docker/AWG-снапшоты недействительны."""
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.client = Mock()
        manager._docker_ps_cache = (1.0, {'amnezia-awg3': 'running'})
        manager._awg_batch = {'_ts': 1.0, 'containers': {}}

        manager._disconnect_locked()

        self.assertIsNone(manager._docker_ps_cache)
        self.assertIsNone(manager._awg_batch)

    def test_channel_is_closed_after_successful_command(self):
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.client, _, channel = self._live_client()

        self.assertEqual(manager._run_command_locked('echo ok', 10, False), ('ok', '', 0))
        channel.close.assert_called_once_with()

    def test_channel_is_closed_on_read_failure(self):
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.client, _, channel = self._live_client()
        channel.recv.side_effect = OSError('broken pipe')

        out, err, code = manager._run_command_locked('echo ok', 10, False)

        self.assertEqual((out, code), ('', -1))
        self.assertIn('broken pipe', err)
        channel.close.assert_called_once_with()

    def test_second_failed_channel_open_does_not_reconnect_again(self):
        manager = SSHManager('example.test', 22, 'root', password='secret')
        manager.pooled = True
        stale, stale_transport, _ = self._live_client()
        fresh, fresh_transport, _ = self._live_client()
        for transport in (stale_transport, fresh_transport):
            transport.open_session.side_effect = paramiko.ChannelException(2, 'Connect failed')
        manager.client = stale
        manager._connect_once = Mock(side_effect=lambda **_: setattr(manager, 'client', fresh))

        out, err, code = manager._run_command_locked('whoami', 10, False)

        self.assertEqual((out, code), ('', -1))
        self.assertIn('Connect failed', err)
        manager._connect_once.assert_called_once()
        stale_transport.open_session.assert_called_once()
        fresh_transport.open_session.assert_called_once()


if __name__ == '__main__':
    unittest.main()
