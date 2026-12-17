"""Build a verified playback runtime without modifying the installed environment.

Versioned environments stay at their build path: venv scripts contain absolute
paths. Only the stable playback-venv link changes. No service is started here.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from dependency_constraints import constraints_path

MARKER = 'VinylPi verified playback runtime v1\n'


def runtime_store(app):
    app = Path(app)
    if not app.is_absolute() or app.is_symlink() or not app.is_dir():
        raise ValueError('Refusing unmanaged runtime parent.')
    if (app / '.managed').read_text().strip() != 'VinylPi managed installation v1':
        raise ValueError('Refusing unmanaged runtime parent.')
    store = app / '.playback-runtimes'
    if store.is_symlink() or (store.exists() and not store.is_dir()):
        raise ValueError('Refusing unsafe runtime storage.')
    return store


def verified_runtime(path, store):
    path = Path(path)
    if path.parent != store or not path.name.startswith('runtime-') or path.is_symlink():
        raise ValueError('Refusing foreign playback runtime.')
    marker = path / '.managed'
    if marker.is_symlink() or marker.read_text() != MARKER:
        raise ValueError('Playback runtime has not been verified.')
    return path


def current_runtime(app, store):
    live = app / 'playback-venv'
    if live.is_symlink():
        verified_runtime(Path(os.readlink(live)), store)
    elif live.exists() and not live.is_dir():
        raise ValueError('Refusing non-directory playback runtime.')
    return live


def run(args):
    # Keep stdout for CLI output; never print the environment or FFmpeg arguments.
    subprocess.run([str(arg) for arg in args], check=True, stdout=sys.stderr)


def prepare(source, app):
    source, app = Path(source), Path(app)
    pins = constraints_path(source)
    store = runtime_store(app)
    current_runtime(app, store)  # Reject foreign links before doing any work.
    store.mkdir(mode=0o755, exist_ok=True)
    candidate = Path(tempfile.mkdtemp(prefix='runtime-', dir=store))
    candidate.chmod(0o755)
    try:
        run([sys.executable, '-m', 'venv', candidate])
        python = candidate / 'bin/python'
        run([python, '-m', 'pip', 'install', '--only-binary=:all:', '-c', pins,
             '-r', source / 'requirements-playback.txt'])
        run([python, '-m', 'pip', 'check'])
        run([python, source / 'scripts/dependency_constraints.py', '--check-installed'])
        run([python, '-c', 'import pychromecast, sys; from pathlib import Path; '
             f'assert Path(sys.prefix).resolve() == Path({str(candidate)!r}).resolve()'])
        (candidate / '.managed').write_text(MARKER)
        return candidate
    except BaseException:
        # mkdtemp returned this direct child; no installed environment is removed.
        if candidate.parent != store or candidate.is_symlink():
            raise ValueError('Refusing unsafe staging cleanup.') from None
        shutil.rmtree(candidate)
        raise


def activate(app, candidate, backup):
    app, backup = Path(app), Path(backup)
    store = runtime_store(app)
    candidate = verified_runtime(candidate, store)
    live = current_runtime(app, store)
    if backup.is_symlink() or not backup.is_dir():
        raise ValueError('A private updater backup directory is required.')
    record = backup / 'playback-runtime.json'
    if record.exists() or record.is_symlink():
        raise ValueError('Runtime recovery record already exists.')
    previous = store / ('previous-' + uuid.uuid4().hex)
    kind = 'link' if live.is_symlink() else ('directory' if live.exists() else 'absent')
    state = {'kind': kind, 'previous': os.readlink(live) if kind == 'link' else str(previous),
             'candidate': str(candidate)}
    # Write recovery information before touching the live path.
    with record.open('x') as handle:
        json.dump(state, handle)
    temporary = app / ('.playback-link-' + uuid.uuid4().hex)
    try:
        temporary.symlink_to(candidate, target_is_directory=True)
        if kind == 'directory':
            live.rename(previous)  # Same filesystem; preserve every old byte.
        os.replace(temporary, live)
    except BaseException:
        if kind == 'directory' and previous.exists() and not live.exists():
            previous.rename(live)
        raise
    finally:
        temporary.unlink(missing_ok=True)


def rollback(app, backup):
    app, backup = Path(app), Path(backup)
    store = runtime_store(app)
    record = backup / 'playback-runtime.json'
    if not record.exists():
        return  # Preparation failed before activation.
    if backup.is_symlink() or record.is_symlink():
        raise ValueError('Refusing unsafe recovery record.')
    state = json.loads(record.read_text())
    candidate = verified_runtime(state['candidate'], store)
    live = current_runtime(app, store)
    if not live.is_symlink() or Path(os.readlink(live)) != candidate:
        # Never overwrite a newer update or an operator's restored environment.
        raise ValueError('Runtime changed since this update; review recovery manually.')
    if state['kind'] == 'directory':
        previous = Path(state['previous'])
        if previous.parent != store or not previous.name.startswith('previous-') or previous.is_symlink():
            raise ValueError('Refusing unsafe retained environment.')
        if not previous.is_dir():
            raise ValueError('Retained environment is missing.')
        live.unlink()
        try:
            previous.rename(live)
        except BaseException:
            live.symlink_to(candidate, target_is_directory=True)
            raise
    elif state['kind'] == 'link':
        previous = verified_runtime(state['previous'], store)
        temporary = app / ('.playback-link-' + uuid.uuid4().hex)
        try:
            temporary.symlink_to(previous, target_is_directory=True)
            os.replace(temporary, live)
        finally:
            temporary.unlink(missing_ok=True)
    elif state['kind'] == 'absent':
        live.unlink()
    else:
        raise ValueError('Invalid runtime recovery record.')


def main():
    os.umask(0o022)  # Runtime libraries must be readable by vinylpi-web.
    command, *args = sys.argv[1:]
    if command == 'prepare' and len(args) == 2:
        print(prepare(*args))
    elif command == 'activate' and len(args) == 3:
        activate(*args)
    elif command == 'rollback' and len(args) == 2:
        rollback(*args)
    else:
        raise ValueError('Use prepare SOURCE APP, activate APP RUNTIME BACKUP or rollback APP BACKUP.')


if __name__ == '__main__':
    main()
