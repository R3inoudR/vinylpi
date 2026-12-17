"""Give Python messages an actual journal severity, not just an INFO string."""
import logging


class JournalFormatter(logging.Formatter):
    def format(self, record):
        priority = 2 if record.levelno >= 50 else 3 if record.levelno >= 40 else 4 if record.levelno >= 30 else 6 if record.levelno >= 20 else 7
        return f'<{priority}>' + super().format(record)


def configure():
    handler = logging.StreamHandler()
    handler.setFormatter(JournalFormatter('%(levelname)s: %(message)s'))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
