"""TLS material validation and installation; keys never enter public settings."""
import datetime
import hashlib
import ipaddress
import re
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path

from .web_config import atomic_write


def validate_pair(certificate, key, hostname=""):
    if not all(isinstance(value, str) and 0 < len(value.encode()) <= 65536 for value in (certificate, key)):
        raise ValueError('Provide a PEM certificate chain and private key, each at most 64 KiB')
    if 'ENCRYPTED' in key:
        raise ValueError('Use an unencrypted PEM private key; it is stored privately on this device')
    with tempfile.TemporaryDirectory(prefix='vinylpi-tls-') as folder:
        certpath, keypath = Path(folder)/'cert.pem', Path(folder)/'key.pem'
        atomic_write(certpath, certificate.encode())
        atomic_write(keypath, key.encode())
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(certpath, keypath, password=lambda: '')
            dates = subprocess.run(['openssl', 'x509', '-in', str(certpath), '-noout', '-dates'],
                                   capture_output=True, check=True, timeout=5).stdout.decode()
            bounds = dict(line.split('=', 1) for line in dates.splitlines())
            now = datetime.datetime.now(datetime.timezone.utc)
            def parse(value):
                return datetime.datetime.strptime(value, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=datetime.timezone.utc)
            if not parse(bounds['notBefore']) <= now < parse(bounds['notAfter']):
                raise ValueError('The certificate is expired or not yet valid')
            if hostname:
                names = subprocess.run(['openssl', 'x509', '-in', str(certpath), '-noout', '-ext', 'subjectAltName'], capture_output=True, check=True, timeout=5).stdout.decode()
                if not matches_hostname(names, hostname):
                    raise ValueError('Certificate SAN does not match the HTTPS hostname; set the matching DNS name or upload another certificate')
            return dict(fingerprint=hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate.split('-----END CERTIFICATE-----')[0]+'-----END CERTIFICATE-----')).hexdigest(),
                        expires=bounds['notAfter'])
        except (ssl.SSLError, OSError, subprocess.SubprocessError, KeyError) as error:
            raise ValueError('Invalid certificate or private key; check PEM format, matching key and validity') from error


def ensure_certificate(root):
    root = Path(root)
    cert, key = root/'tls-cert.pem', root/'tls-key.pem'
    if cert.exists() and key.exists():
        validate_pair(cert.read_text(), key.read_text())
        return
    if cert.exists() or key.exists():
        raise ValueError('Incomplete TLS material; provide both certificate and key')
    names = {'DNS:localhost', 'IP:127.0.0.1'}
    host = socket.gethostname()
    if host and all(c.isalnum() or c in '.-' for c in host):
        names.update(('DNS:'+host, 'DNS:'+host+'.local'))
    try:
        addresses = subprocess.run(['hostname', '-I'], capture_output=True, check=True, timeout=5).stdout.decode().split()
        for value in addresses:
            names.add('IP:'+str(ipaddress.ip_address(value)))
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    with tempfile.TemporaryDirectory(prefix='vinylpi-tls-') as folder:
        certpath, keypath = Path(folder)/'cert.pem', Path(folder)/'key.pem'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '365',
                        '-subj', '/CN=VinylPi', '-addext', 'subjectAltName='+','.join(sorted(names)),
                        '-keyout', str(keypath), '-out', str(certpath)], capture_output=True, check=True, timeout=30)
        validate_pair(certpath.read_text(), keypath.read_text())
        atomic_write(cert, certpath.read_bytes())
        atomic_write(key, keypath.read_bytes())


def public_certificate(root):
    path = Path(root)/'tls-cert.pem'
    if not path.exists():
        return dict(available=False)
    certificate = path.read_text()
    try:
        der = ssl.PEM_cert_to_DER_cert(certificate.split('-----END CERTIFICATE-----')[0]+'-----END CERTIFICATE-----')
    except ValueError:
        return dict(available=False)
    return dict(available=True, fingerprint=hashlib.sha256(der).hexdigest())


def matches_hostname(names, hostname):
    try:
        target = ipaddress.ip_address(hostname)
    except ValueError:
        target = hostname.encode('idna').decode('ascii').lower().rstrip('.')
        for value in re.findall(r'DNS:([^,\s]+)', names):
            value = value.lower().rstrip('.')
            if value == target or (value.startswith('*.') and target.count('.') == value.count('.') and target.endswith(value[1:])):
                return True
        return False
    return any(target == ipaddress.ip_address(value) for value in re.findall(r'IP Address:([^,\s]+)', names))
