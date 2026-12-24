"""Gives the phone the access code in exchange for a 4-digit PIN.

This is the SPEKE key exchange. Listening in on it does not help with guessing the PIN, unlike with a hash
of the PIN, and somebody who takes part in it can try one PIN each time. So a few tries are all there are.

The phone does not know the Mac's certificate yet, so the check covers it too. Somebody in between, who has to use
another certificate, cannot make the check that goes with that one.
"""

import hashlib
import hmac
import secrets
import threading

PIN_LENGTH = 4
MAX_TRIES = 5
EXPONENT_BITS = 256
NUMBER_BYTES = 256
HASH_BYTES = 32
# The access code is encrypted with a single hash.
MAX_CODE_BYTES = HASH_BYTES
# The 2048-bit prime of RFC 3526, group 14. (PRIME - 1) / 2 is prime too.
PRIME = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74"
    "020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F1437"
    "4FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF05"
    "98DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB"
    "9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF695581718"
    "3995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)

BASE_LABEL = "claudeboard pin"
KEY_LABEL = "claudeboard pairing"
SEAL_LABEL = "seal"
CHECK_LABEL = "check"


def is_pin(text):
    return len(text) == PIN_LENGTH and text.isascii() and text.isdigit()


def new_pin():
    return f"{secrets.randbelow(10 ** PIN_LENGTH):0{PIN_LENGTH}}"


def number_bytes(number):
    return number.to_bytes(NUMBER_BYTES, "big")


def base_for(pin):
    """Squaring keeps the base in the large group of prime order."""
    blocks = (hashlib.sha256(f"{BASE_LABEL} {i} {pin}".encode()).digest() for i in range(NUMBER_BYTES // HASH_BYTES))
    return pow(int.from_bytes(b"".join(blocks), "big"), 2, PRIME)


def shared_key(phone_public, mac_public, shared):
    return hashlib.sha256(KEY_LABEL.encode() + b"".join(map(number_bytes, (phone_public, mac_public, shared)))).digest()


def xor_with_pad(key, data):
    """The key is new for each pairing and the access code is shorter than one hash, so the pad is used once."""
    pad = hmac.new(key, SEAL_LABEL.encode(), hashlib.sha256).digest()
    return bytes(a ^ b for a, b in zip(data, pad))


def seal(key, access_code, fingerprint):
    """Returns the encrypted access code, and the check that tells the phone whether PIN and certificate are right."""
    sealed = xor_with_pad(key, access_code.encode())
    return sealed.hex(), hmac.new(key, CHECK_LABEL.encode() + sealed + fingerprint, hashlib.sha256).hexdigest()


class Pairing:
    def __init__(self, pin, access_code, fingerprint):
        if len(access_code.encode()) > MAX_CODE_BYTES:
            raise ValueError("access code is too long to send to the phone")
        self._base = base_for(pin)
        self._access_code = access_code
        self._fingerprint = fingerprint
        self._lock = threading.Lock()
        self._tries_left = MAX_TRIES

    def take_try(self):
        """Every pairing counts, because only the phone can tell whether the PIN was right."""
        with self._lock:
            if self._tries_left == 0:
                return False
            self._tries_left -= 1
            return True

    def answer(self, phone_public):
        """Returns the reply for the phone. Raises ValueError for a number that would give the key away."""
        if not 1 < phone_public < PRIME - 1:
            raise ValueError("unsafe public number")
        secret = secrets.randbits(EXPONENT_BITS)
        mac_public = pow(self._base, secret, PRIME)
        key = shared_key(phone_public, mac_public, pow(phone_public, secret, PRIME))
        sealed, check = seal(key, self._access_code, self._fingerprint)
        return {"public": f"{mac_public:x}", "sealed": sealed, "check": check}
