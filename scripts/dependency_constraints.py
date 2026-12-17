"""Select the reviewed runtime constraint set, without resolving new versions."""
from pathlib import Path
from importlib import metadata
import re
import sys


def constraints_path(root=None, version=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    version = tuple(version or sys.version_info[:2])
    if version not in ((3, 11), (3, 12), (3, 13)):
        raise ValueError('Use Python 3.11, 3.12 or 3.13 with reviewed dependency constraints.')
    path = root / 'constraints' / f'py{version[0]}{version[1]}.txt'
    if not path.is_file():
        raise ValueError('The reviewed dependency constraints are missing; use a complete source archive.')
    return path.resolve()


def check_installed(root=None, version=None, installed=None):
    pins = {}
    for line in constraints_path(root, version).read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        name, value = line.split('==', 1)
        pins[re.sub(r'[-_.]+', '-', name.lower())] = value
    if installed is None:
        installed = ((item.metadata['Name'], item.version) for item in metadata.distributions())
    for name, value in installed:
        key = re.sub(r'[-_.]+', '-', name.lower())
        if key in ('pip', 'setuptools', 'wheel'):
            continue  # Interpreter bootstrap tools, not application dependencies.
        if pins.get(key) != value:
            raise ValueError(f'Unreviewed dependency {name}=={value}; check the release constraints.')


if __name__ == '__main__':
    try:
        if sys.argv[1:] == ['--check-installed']:
            check_installed()
            print('Installed runtime dependencies match reviewed constraints.')
        elif not sys.argv[1:]:
            print(constraints_path())
        else:
            raise ValueError('Use no arguments or --check-installed.')
    except ValueError as error:
        raise SystemExit(str(error)) from None
