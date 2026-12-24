package dev.claudeboard

import android.content.Context
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URISyntaxException
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONException
import org.json.JSONObject

private const val PREFS_NAME = "claudeboard"
private const val KEY_SERVER = "server"
private const val KEY_ACCESS_CODE = "access_code"
private const val KEY_FINGERPRINT = "fingerprint"
private const val KEY_LAST_WINDOWS = "last_windows"
private const val KEY_BRIGHTNESS = "brightness"
private const val VIEW_KEY_HEADER = "X-View-Key"
private const val TIMEOUT_MS = 5_000
private const val HTTP_TOO_MANY_REQUESTS = 429

/** [fingerprint] is that of the Mac's certificate. */
data class ServerSettings(val address: String, val accessCode: String, val fingerprint: String) {
    /** Phones from before the certificate have only the access code. */
    val isPaired get() = accessCode.isNotEmpty() && fingerprint.isNotEmpty()
}

sealed interface FetchResult {
    /** [conversations] is null when the Mac could not list them. */
    data class Success(val limits: Limits, val conversations: List<Conversation>?) : FetchResult
    data object WrongAccessCode : FetchResult
    data object Unreachable : FetchResult
}

sealed interface PairResult {
    data class Paired(val accessCode: String, val fingerprint: String) : PairResult
    data object WrongPin : PairResult
    data object NoTriesLeft : PairResult
    data object Unreachable : PairResult
}

/** Fetches the dashboard from the Mac and remembers the last limits for offline use. */
class DashboardRepository(context: Context) {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    var settings: ServerSettings
        get() = ServerSettings(
            prefs.getString(KEY_SERVER, null).orEmpty(),
            prefs.getString(KEY_ACCESS_CODE, null).orEmpty(),
            prefs.getString(KEY_FINGERPRINT, null).orEmpty(),
        )
        set(value) = prefs.edit()
            .putString(KEY_SERVER, value.address)
            .putString(KEY_ACCESS_CODE, value.accessCode)
            .putString(KEY_FINGERPRINT, value.fingerprint)
            .apply()

    /** The slider on the Mac, as last fetched: from -1 (dimmer than the room asks for) through 0 to 1 (brighter). */
    val brightness: Float
        get() = prefs.getFloat(KEY_BRIGHTNESS, 0f)

    fun lastLimits(): Limits? = prefs.getString(KEY_LAST_WINDOWS, null)?.let {
        try {
            parseLimits(JSONObject(it))
        } catch (_: JSONException) {
            null
        }
    }

    suspend fun fetch(settings: ServerSettings): FetchResult = withContext(Dispatchers.IO) {
        // Without pairing there is no address to ask yet, or no way to trust what answers there.
        if (!settings.isPaired) return@withContext FetchResult.WrongAccessCode
        orNullWhenUnreachable { requestFromPairedMac(settings) } ?: FetchResult.Unreachable
    }

    /** Returns whether the Mac confirmed the answer. If not, it may still have taken it. */
    suspend fun answer(settings: ServerSettings, request: PermissionRequest, allow: Boolean): Boolean =
        withContext(Dispatchers.IO) { orNullWhenUnreachable { sendAnswer(settings, request, allow) } ?: false }

    /** Brings the conversation to the front on the Mac. Returns whether that worked. */
    suspend fun openOnMac(settings: ServerSettings, conversationId: String): Boolean = withContext(Dispatchers.IO) {
        orNullWhenUnreachable { sendOpen(settings, conversationId) } ?: false
    }

    private fun sendOpen(settings: ServerSettings, conversationId: String): Boolean {
        val connection = connect(settings.address, "/open", PairedMac(settings.fingerprint))
        try {
            connection.sendJson(signedOpen(settings.accessCode, conversationId))
            return connection.responseCode == HttpURLConnection.HTTP_OK
        } finally {
            connection.disconnect()
        }
    }

    /** Exchanges the PIN for the access code, so the code never has to be typed. */
    suspend fun pair(address: String, pin: String): PairResult = withContext(Dispatchers.IO) {
        orNullWhenUnreachable { requestPairing(address, pin) } ?: PairResult.Unreachable
    }

    private fun requestPairing(address: String, pin: String): PairResult {
        val attempt = PairingAttempt(pin)
        val mac = UnknownMac()
        val connection = connect(address, "/pair", mac)
        try {
            connection.sendJson(attempt.request())
            if (connection.responseCode == HTTP_TOO_MANY_REQUESTS) return PairResult.NoTriesLeft
            val reply = connection.readJson()
            val certificate = mac.certificate ?: return PairResult.Unreachable
            val accessCode = attempt.open(reply, certificate) ?: return PairResult.WrongPin
            return PairResult.Paired(accessCode, fingerprint(certificate))
        } finally {
            connection.disconnect()
        }
    }

    private fun HttpURLConnection.sendJson(body: JSONObject) {
        doOutput = true
        setRequestProperty("Content-Type", "application/json")
        outputStream.use { it.write(body.toString().toByteArray()) }
    }

    /** Throws IOException for the 4xx and 5xx responses. */
    private fun HttpURLConnection.readJson() = JSONObject(inputStream.bufferedReader().use { it.readText() })

    private fun <T> orNullWhenUnreachable(call: () -> T): T? =
        try {
            call()
        } catch (_: IOException) {
            null
        } catch (_: JSONException) {
            null
        } catch (_: IllegalArgumentException) {
            null // The typed address is not valid in a request.
        } catch (e: RuntimeException) {
            // Android's HTTP client wraps some invalid addresses in a plain RuntimeException.
            if (e.cause is URISyntaxException) null else throw e
        }

    private fun connect(address: String, path: String, mac: MacTrust): HttpURLConnection {
        val connection = URL("https://$address$path").openConnection() as HttpsURLConnection
        connection.trustOnly(mac)
        connection.connectTimeout = TIMEOUT_MS
        connection.readTimeout = TIMEOUT_MS
        return connection
    }

    private fun sendAnswer(settings: ServerSettings, request: PermissionRequest, allow: Boolean): Boolean {
        val connection = connect(settings.address, "/decisions", PairedMac(settings.fingerprint))
        try {
            connection.sendJson(signedAnswer(settings.accessCode, request, allow))
            if (connection.responseCode != HttpURLConnection.HTTP_OK) return false
            return isReceipt(connection.readJson().getString("receipt"), settings.accessCode, request, allow)
        } finally {
            connection.disconnect()
        }
    }

    /** A Mac with another certificate has to be paired again, just like one with another access code. */
    private fun requestFromPairedMac(settings: ServerSettings): FetchResult =
        try {
            request(settings)
        } catch (e: SSLException) {
            if (isOtherCertificate(e)) FetchResult.WrongAccessCode else throw e
        }

    private fun request(settings: ServerSettings): FetchResult {
        val connection = connect(settings.address, "/dashboard", PairedMac(settings.fingerprint))
        connection.setRequestProperty(VIEW_KEY_HEADER, viewKey(settings.accessCode))
        try {
            if (connection.responseCode == HttpURLConnection.HTTP_UNAUTHORIZED) return FetchResult.WrongAccessCode
            val body = connection.readJson()
            val windows = body.getJSONObject("windows")
            val result = FetchResult.Success(
                parseLimits(windows),
                if (body.isNull("conversations")) null else parseConversations(body.getJSONArray("conversations")),
            )
            prefs.edit()
                .putString(KEY_LAST_WINDOWS, windows.toString())
                // Servers from before the slider do not send it.
                .putFloat(KEY_BRIGHTNESS, body.optDouble("brightness", 0.0).toFloat())
                .apply()
            return result
        } finally {
            connection.disconnect()
        }
    }
}
