"""Запуск gateway: HTTP (для шлема и ПК) и HTTPS (резервный вход) в одном процессе — общая шина событий."""
import asyncio

import uvicorn

from shared.config import CERTS, HTTP_PORT, HTTPS_PORT


def ensure_cert() -> bool:
    key, cert = CERTS / "key.pem", CERTS / "cert.pem"
    if key.exists() and cert.exists():
        return True
    try:  # самоподписанный сертификат (нужен пакет cryptography; без него просто нет HTTPS)
        import datetime
        import ipaddress

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        from shared.util import lan_ips
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "vr-stack-builder")])
        san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))] + \
              [x509.IPAddress(ipaddress.ip_address(ip)) for ip in lan_ips()]
        now = datetime.datetime.now(datetime.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=3650))
             .add_extension(x509.SubjectAlternativeName(san), critical=False).sign(k, hashes.SHA256()))
        key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
        cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
        return True
    except Exception as e:  # noqa: BLE001
        print("  HTTPS выключен:", e, flush=True)
        return False


def quiet_disconnects() -> None:
    """На Windows обрыв соединения клиентом (закрыл вкладку/шлем уснул) печатает длинный traceback — это не ошибка."""
    import logging
    logging.getLogger("asyncio").setLevel(logging.CRITICAL)


async def main() -> None:
    quiet_disconnects()
    servers = [uvicorn.Server(uvicorn.Config("services.gateway.app:app", host="0.0.0.0", port=HTTP_PORT,
                                             log_level="warning", access_log=False, timeout_keep_alive=65))]
    if ensure_cert():
        servers.append(uvicorn.Server(uvicorn.Config("services.gateway.app:app", host="0.0.0.0", port=HTTPS_PORT,
                                                     ssl_keyfile=str(CERTS / "key.pem"), ssl_certfile=str(CERTS / "cert.pem"),
                                                     log_level="warning", access_log=False)))
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main())
