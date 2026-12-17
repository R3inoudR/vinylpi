import logging
import unittest

from vinylpi.journal_logging import JournalFormatter


class JournalLevelTests(unittest.TestCase):
    def test_real_journal_priorities(self):
        for level, priority in ((logging.DEBUG, 7), (logging.INFO, 6),
                                (logging.WARNING, 4), (logging.ERROR, 3),
                                (logging.CRITICAL, 2)):
            record = logging.LogRecord('test', level, '', 0, 'message', (), None)
            self.assertEqual(JournalFormatter('%(message)s').format(record), f'<{priority}>message')
