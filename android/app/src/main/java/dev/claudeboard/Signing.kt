package dev.claudeboard

import java.math.BigInteger
import java.security.SecureRandom
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import org.json.JSONObject

// These must match server/permissions.py.
private const val VIEW_KEY = "claudeboard view"
private const val DECIDE_KEY = "claudeboard decide"
private const val RECEIPT = "taken"
private const val OPEN = "open"
private const val NONCE_BITS = 128
private const val ALGORITHM = "HmacSHA256"

fun hmacSha256(key: ByteArray, message: ByteArray): ByteArray {
    // Java refuses an empty key. A zero byte gives the same result, because HMAC pads keys with zeros.
    val usableKey = if (key.isEmpty()) ByteArray(1) else key
    return Mac.getInstance(ALGORITHM).apply { init(SecretKeySpec(usableKey, ALGORITHM)) }.doFinal(message)
}

private fun hmac(key: String, message: String) =
    hmacSha256(key.toByteArray(), message.toByteArray()).joinToString("") { "%02x".format(it) }

/** Sent with every request, so it only gives access to what the dashboard shows. The access code is never sent. */
fun viewKey(accessCode: String) = hmac(accessCode, VIEW_KEY)

private fun decision(allow: Boolean) = if (allow) "allow" else "deny"

/** Checks that the Mac itself took this answer, and not somebody else on the network. */
fun isReceipt(receipt: String, accessCode: String, request: PermissionRequest, allow: Boolean): Boolean {
    val message = listOf(RECEIPT, request.id, decision(allow)).joinToString("\u0000")
    return receipt == hmac(hmac(accessCode, DECIDE_KEY), message)
}

/** A new nonce for each tap keeps a recorded one from being used again. */
fun signedOpen(accessCode: String, conversationId: String): JSONObject {
    val nonce = BigInteger(NONCE_BITS, SecureRandom()).toString(16)
    val message = listOf(OPEN, conversationId, nonce).joinToString("\u0000")
    return JSONObject()
        .put("id", conversationId)
        .put("nonce", nonce)
        .put("signature", hmac(hmac(accessCode, DECIDE_KEY), message))
}

/** Broken text is encoded as "?", so its signature would also fit another text. */
fun canBeSigned(text: String) = String(text.toByteArray()) == text

/** Signs the answer together with the exact text on screen, so it counts for nothing else. */
fun signedAnswer(accessCode: String, request: PermissionRequest, allow: Boolean): JSONObject {
    val decision = decision(allow)
    val message = listOf(request.id, decision, request.folder, request.text).joinToString("\u0000")
    return JSONObject()
        .put("id", request.id)
        .put("decision", decision)
        .put("signature", hmac(hmac(accessCode, DECIDE_KEY), message))
}
