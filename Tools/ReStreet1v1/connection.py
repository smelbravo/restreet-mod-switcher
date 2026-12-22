"""Connection addresses and TLS identities for private two-player sessions."""
from base64 import urlsafe_b64encode, b64decode
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
import re
import socket
import ssl
import tempfile
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
import psutil


QUICK_HOST = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com")


def quick_hostname(name):
    return bool(name and len(name.split(".")[0]) <= 63 and QUICK_HOST.fullmatch(name))


@dataclass(frozen=True)
class Invitation:
    endpoint: str
    secret: str
    tls: ssl.SSLContext | None = None

    @property
    def direct(self):
        return self.tls is not None


def numeric_address(text):
    try:
        address = ip_address(text.strip())
    except ValueError:
        raise ValueError("Indica um endereço IPv4 ou IPv6 válido.") from None
    if address.is_unspecified or address.is_multicast or address.is_link_local or (address.is_reserved and not address.is_loopback):
        raise ValueError("Seleciona um IP unicast acessível pelo outro jogador.")
    if address.version == 6 and address.scope_id is not None:
        raise ValueError("Usa um IPv6 global ou privado (ULA).")
    return address


def authority(address, port):
    return f"[{address}]:{port}" if address.version == 6 else f"{address}:{port}"


def available_interfaces():
    result = []
    stats = psutil.net_if_stats()
    for name, addresses in psutil.net_if_addrs().items():
        if name in stats and not stats[name].isup:
            continue
        for item in addresses:
            if item.family not in (socket.AF_INET, socket.AF_INET6):
                continue
            try:
                address = numeric_address(item.address)
            except ValueError:
                continue
            if not address.is_loopback:
                result.append((name, str(address)))
    return sorted(set(result))


def direct_parameters(bind_ip, advertised_ip, port):
    bind = numeric_address(bind_ip)
    advertised = numeric_address(advertised_ip or bind_ip)
    if bind.version != advertised.version:
        raise ValueError("Os endereços local e anunciado precisam da mesma família IP.")
    if not bind.is_loopback and str(bind) not in {ip for _, ip in available_interfaces()}:
        raise ValueError("O endereço local não pertence a uma interface ativa deste PC.")
    if not 1 <= port <= 65535:
        raise ValueError("Indica uma porta TCP entre 1 e 65535.")
    return bind, advertised


def new_tls_identity(bind, advertised, scratch: Path):
    # The invitation carries the exact certificate. No system trust changes.
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ReStreet private session")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(
            [x509.IPAddress(ip) for ip in sorted({bind, advertised})]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    client_certificate = urlsafe_b64encode(
        certificate.public_bytes(serialization.Encoding.DER)).decode("ascii").rstrip("=")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_2
    with tempfile.TemporaryDirectory(prefix="tls-", dir=scratch) as directory:
        cert_path = Path(directory) / "cert.pem"
        key_path = Path(directory) / "key.pem"
        cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                              serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        server.load_cert_chain(cert_path, key_path)
    return server, client_certificate


def trusted_certificate(encoded):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", encoded):
        raise ValueError("O certificado do convite é inválido.")
    try:
        der = b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        certificate = x509.load_der_x509_certificate(der)
        if certificate.issuer != certificate.subject or certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            raise ValueError("Certificado de sessão inválido.")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_verify_locations(cadata=certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"))
        return context
    except (ValueError, ssl.SSLError, x509.ExtensionNotFound):
        raise ValueError("O certificado do convite é inválido.") from None


def parse_invite(raw, allow_local=False):
    error = "O convite está incompleto ou é inválido. Pede um convite novo ao anfitrião."
    try:
        if len(raw) > 4096:
            raise ValueError(error)
        address = urlsplit(raw.strip())
        if address.username is not None or address.password is not None or address.query or address.path not in ("", "/"):
            raise ValueError(error)
        if address.scheme == "restreet":
            host = numeric_address(address.hostname or "")
            port = address.port
            secret, separator, certificate = address.fragment.partition(".")
            if not (port and separator and re.fullmatch(r"[0-9a-f]{32}", secret)):
                raise ValueError(error)
            return Invitation(f"wss://{authority(host, port)}", secret, trusted_certificate(certificate))
        if not re.fullmatch(r"[0-9a-f]{32}", address.fragment):
            raise ValueError(error)
        if address.scheme == "https" and quick_hostname(address.hostname) and address.port in (None, 443):
            return Invitation(f"wss://{address.netloc}", address.fragment)
        if allow_local and address.scheme == "http" and address.hostname == "127.0.0.1" and address.port:
            return Invitation(f"ws://{address.netloc}", address.fragment)
    except (ValueError, TypeError):
        raise ValueError(error) from None
    raise ValueError(error)
