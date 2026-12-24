@file:SuppressLint("CustomX509TrustManager") // The usual one refuses a certificate that the Mac made itself.

package dev.claudeboard

import android.annotation.SuppressLint
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.X509TrustManager

fun fingerprint(certificate: X509Certificate) = sha256(certificate.encoded).joinToString("") { "%02x".format(it) }

private class OtherCertificateException : CertificateException("Not the certificate of the paired Mac")

/** Whether a connection failed because another certificate turned up than the one from the pairing. */
fun isOtherCertificate(error: Throwable) = generateSequence(error) { it.cause }.any { it is OtherCertificateException }

/** The Mac makes its own certificate, so no authority can vouch for it. The pairing does, see server/pairing.py. */
abstract class MacTrust : X509TrustManager {
    override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
        throw CertificateException("Only for connections to the Mac")

    override fun getAcceptedIssuers() = emptyArray<X509Certificate>()
}

class PairedMac(private val fingerprint: String) : MacTrust() {
    override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
        if (fingerprint(chain.first()) != fingerprint) throw OtherCertificateException()
    }
}

/** For pairing only. It accepts any certificate, and [PairingAttempt.open] then finds out whether it is the Mac's. */
class UnknownMac : MacTrust() {
    @Volatile
    var certificate: X509Certificate? = null
        private set

    override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
        certificate = chain.first()
    }
}

fun HttpsURLConnection.trustOnly(mac: MacTrust) {
    sslSocketFactory = SSLContext.getInstance("TLS").apply { init(null, arrayOf(mac), null) }.socketFactory
    // The certificate itself is checked, so the Mac may have any address.
    setHostnameVerifier { _, _ -> true }
}
