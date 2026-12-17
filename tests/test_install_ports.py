import os
import socket
import unittest
from unittest.mock import patch

from scripts.configure import prompt_port


@unittest.skipUnless(os.name == 'posix', 'Linux installer socket semantics')
class InstallerPortTests(unittest.TestCase):
    def listener(self):
        server = socket.socket()
        self.addCleanup(server.close)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('127.0.0.1', 0))
        server.listen()
        return server, server.getsockname()[1]

    def test_running_listener_is_still_rejected(self):
        _, port = self.listener()
        with patch('builtins.input', return_value=str(port)), self.assertRaises(OSError):
            prompt_port('Test port', port)

    def test_closed_listener_with_time_wait_can_be_reinstalled_immediately(self):
        server, port = self.listener()
        client = socket.create_connection(('127.0.0.1', port), timeout=2)
        self.addCleanup(client.close)
        connection, _ = server.accept()
        self.addCleanup(connection.close)
        connection.shutdown(socket.SHUT_WR)
        self.assertEqual(client.recv(1), b'')
        client.close()
        connection.close()
        server.close()
        # Reproduce the former false conflict using the old, non-reusable probe.
        with socket.socket() as old_probe, self.assertRaises(OSError):
            old_probe.bind(('0.0.0.0', port))
        with patch('builtins.input', return_value=str(port)):
            self.assertEqual(prompt_port('Test port', port), port)
