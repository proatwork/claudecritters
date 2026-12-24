package dev.claudeboard

import java.math.BigInteger
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.X509Certificate
import org.json.JSONObject

// Everything here must match server/pairing.py, which explains it.
const val PIN_LENGTH = 4
private const val EXPONENT_BITS = 256
private const val NUMBER_BYTES = 256
private const val HASH_BYTES = 32
private const val HEX = 16
private val PRIME = BigInteger(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74" +
    "020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F1437" +
    "4FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED" +
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF05" +
    "98DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB" +
    "9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B" +
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF695581718" +
    "3995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF",
    HEX,
)

private const val BASE_LABEL = "claudeboard pin"
private const val KEY_LABEL = "claudeboard pairing"
private const val SEAL_LABEL = "seal"
private const val CHECK_LABEL = "check"

fun sha256(data: ByteArray) = MessageDigest.getInstance("SHA-256").digest(data)

private fun BigInteger.toFixedBytes(): ByteArray {
    val bytes = toByteArray().takeLast(NUMBER_BYTES).toByteArray()
    return ByteArray(NUMBER_BYTES - bytes.size) + bytes
}

private fun hexToBytes(hex: String) = hex.chunked(2).map { it.toInt(HEX).toByte() }.toByteArray()

/** The phone's side of one pairing. */
class PairingAttempt(pin: String) {
    private val secret = BigInteger(EXPONENT_BITS, SecureRandom())
    private val public = baseFor(pin).modPow(secret, PRIME)

    fun request(): JSONObject = JSONObject().put("public", public.toString(HEX))

    /**
     * Returns the access code, or null when the PIN was wrong.
     * Also null when [certificate], which the connection used, is not the Mac's own.
     */
    fun open(reply: JSONObject, certificate: X509Certificate): String? {
        val macPublic = BigInteger(reply.getString("public"), HEX)
        if (macPublic <= BigInteger.ONE || macPublic >= PRIME - BigInteger.ONE) return null
        val numbers = listOf(public, macPublic, macPublic.modPow(secret, PRIME))
        val key = sha256(numbers.fold(KEY_LABEL.toByteArray()) { bytes, number -> bytes + number.toFixedBytes() })
        val sealed = hexToBytes(reply.getString("sealed"))
        val check = hmacSha256(key, CHECK_LABEL.toByteArray() + sealed + sha256(certificate.encoded))
        if (!MessageDigest.isEqual(check, hexToBytes(reply.getString("check")))) return null
        val pad = hmacSha256(key, SEAL_LABEL.toByteArray())
        return String(ByteArray(minOf(sealed.size, HASH_BYTES)) { (sealed[it].toInt() xor pad[it].toInt()).toByte() })
    }

    private fun baseFor(pin: String): BigInteger {
        val blocks = (0 until NUMBER_BYTES / HASH_BYTES).map { sha256("$BASE_LABEL $it $pin".toByteArray()) }
        return BigInteger(1, blocks.reduce(ByteArray::plus)).modPow(BigInteger.valueOf(2), PRIME)
    }
}
