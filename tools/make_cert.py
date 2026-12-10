"""Сертификат для HTTPS внутри сети клиента.

    python -m tools.make_cert ИМЯ_СЕРВЕРА [IP ...] [--out каталог]

Создаёт server.key (закрытый ключ, права только у владельца файла) и server.crt
(самоподписанный сертификат на 825 дней). Браузеры предупредят о самоподписанном
сертификате, пока его не добавят в доверенные на компьютерах сотрудников (или пока
администратор не заменит его сертификатом от центра сертификации домена клиента).
Ключ никуда не отправляется и в программе не хранится.
"""
import argparse
import ipaddress
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def make(host: str, ips: list[str], out: Path) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    alt = [x509.DNSName(host), x509.DNSName("localhost")] + \
          [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ["127.0.0.1", *ips]]
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    out.mkdir(parents=True, exist_ok=True)
    key_path, crt_path = out / "server.key", out / "server.crt"
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    crt_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return crt_path, key_path


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Сертификат HTTPS для сервера системы учёта")
    p.add_argument("host", help="имя сервера в сети, по которому его открывают сотрудники")
    p.add_argument("ips", nargs="*", help="IP-адреса сервера в сети")
    p.add_argument("--out", default=".", help="куда положить server.crt и server.key")
    a = p.parse_args()
    crt, key = make(a.host, a.ips, Path(a.out))
    print(f"Сертификат: {crt}\nКлюч: {key}\n"
          f"Запуск: python -m api --host 0.0.0.0 --cert {crt} --key {key}")
