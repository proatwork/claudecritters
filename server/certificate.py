"""The Mac's own certificate. The phone learns it while pairing and accepts no other, so nobody has to vouch for it."""

import hashlib
import ssl
import subprocess

OPENSSL = "/usr/bin/openssl"
# A new certificate means pairing again, so it does not expire while anybody still uses it.
VALID_DAYS = 36500
CERTIFICATE_START = "-----BEGIN CERTIFICATE-----"


def new_certificate():
    """Returns a new private key and its certificate, as PEM text."""
    return subprocess.run(
        [OPENSSL, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
         # Without this, LibreSSL describes the curve in a way that Android does not accept.
         "-pkeyopt", "ec_param_enc:named_curve",
         "-nodes", "-sha256", "-days", str(VALID_DAYS), "-subj", "/CN=Claudeboard", "-keyout", "/dev/stdout"],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout.strip()


def tls_context(path):
    """Raises OSError when the file does not hold a certificate with its private key."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(path)
    return context


def can_serve(path):
    try:
        tls_context(path)
    except OSError:
        return False
    return True


def fingerprint(pem):
    certificate = pem[pem.index(CERTIFICATE_START):]
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(certificate)).digest()
