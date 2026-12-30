"""Per-user TLS identities for the explicitly started phone receiver."""

import ctypes
import ipaddress
import os
import secrets
import ssl
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _windows_secret(data, protect):
    """Bind the TLS key password to this Windows account using DPAPI."""
    class Blob(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buf))
    target = Blob()
    api = ctypes.windll.crypt32
    action = api.CryptProtectData if protect else api.CryptUnprotectData
    if not action(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise OSError("Windows 无法访问当前用户的相机证书")
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


def _generate(host, folder, now):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    # Issue one IP-only server certificate. Never store the CA signing key.
    ca_key = ec.generate_private_key(ec.SECP256R1())
    key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,
        f"BenchView Camera {host} {secrets.token_hex(3).upper()}")])
    server_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    base = (x509.CertificateBuilder().issuer_name(ca_name)
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=360)))
    ca = (base.subject_name(ca_name).public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
          .sign(ca_key, hashes.SHA256()))
    server = (base.subject_name(server_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
              .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
              .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), True)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
              .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(host))]), False)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
              .sign(ca_key, hashes.SHA256()))
    password = secrets.token_hex(32).encode("ascii")
    protected = _windows_secret(password, True) if os.name == "nt" else password
    files = {
        "key.bin": protected,
        "server.pem": server.public_bytes(ser.Encoding.PEM) + key.private_bytes(
            ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.BestAvailableEncryption(password)),
        "BenchView.cer": ca.public_bytes(ser.Encoding.DER),
    }
    for name, data in files.items():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, folder / name)


def receiver_tls(host, root=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    if root is None:
        root = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "BenchView" / "Camera"
    folder = root / host
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    public = folder / "BenchView.cer"
    if not public.exists() or x509.load_der_x509_certificate(public.read_bytes()).not_valid_after_utc <= now:
        _generate(host, folder, now)
    encoded = public.read_bytes()
    ca = x509.load_der_x509_certificate(encoded)
    secret = (folder / "key.bin").read_bytes()
    if os.name == "nt":
        secret = _windows_secret(secret, False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(folder / "server.pem", password=secret)
    return (context, encoded, ca.fingerprint(hashes.SHA256()).hex(":").upper(),
            ca.not_valid_after_utc.date().isoformat())
