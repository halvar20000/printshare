package io.github.halvar20000.webdata

import android.webkit.CookieManager
import android.webkit.WebStorage
import expo.modules.kotlin.Promise
import expo.modules.kotlin.exception.CodedException
import expo.modules.kotlin.functions.Queues
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLDecoder

/** Website data of the app's WebViews (Printables, Thingiverse):
 *  - clearAsync: react-native-webview can't clear its cookies on Android, so this deletes all WebView cookies and
 *    website data (localStorage, IndexedDB …) - logging out of a website.
 *  - downloadAsync: a file download the user started on a website in the WebView. Android's WebView has no download
 *    callback for the app, so the app loads the file itself, like the system download manager does: with the
 *    WebView's own cookies for that site and its user agent. Redirects are followed by hand (max. 8) so every hop
 *    gets the cookies of its own host. */
class WebDataModule : Module() {
  override fun definition() = ModuleDefinition {
    Name("WebData")

    AsyncFunction("clearAsync") { promise: Promise ->
      val cookies = CookieManager.getInstance()
      cookies.removeAllCookies { removed ->
        cookies.flush()
        WebStorage.getInstance().deleteAllData()
        promise.resolve(removed)
      }
    }.runOnQueue(Queues.MAIN)

    AsyncFunction("downloadAsync") { url: String, userAgent: String?, referer: String?, maxBytes: Double ->
      download(url, userAgent, referer, maxBytes.toLong())
    }
  }

  private fun download(start: String, userAgent: String?, referer: String?, maxBytes: Long): Map<String, Any?> {
    val cookies = CookieManager.getInstance()
    var url = URL(start)
    var hops = 0
    while (true) {
      if (url.protocol != "https" && url.protocol != "http") throw DownloadException("unsupported address")
      val conn = url.openConnection() as HttpURLConnection
      conn.instanceFollowRedirects = false
      conn.connectTimeout = 20000
      conn.readTimeout = 60000
      userAgent?.takeIf { it.isNotBlank() }?.let { conn.setRequestProperty("User-Agent", it) }
      referer?.takeIf { it.isNotBlank() }?.let { conn.setRequestProperty("Referer", it) }
      cookies.getCookie(url.toString())?.takeIf { it.isNotBlank() }?.let { conn.setRequestProperty("Cookie", it) }
      val code = conn.responseCode
      // cookies set on the way (redirects) go back into the WebView's jar, as a browser would keep them
      conn.headerFields["Set-Cookie"]?.forEach { cookies.setCookie(url.toString(), it) }
      if (code in 300..399) {
        val loc = conn.getHeaderField("Location") ?: throw DownloadException("redirect without an address")
        conn.disconnect()
        if (++hops > 8) throw DownloadException("too many redirects")
        url = URL(url, loc)
        continue
      }
      val type = conn.contentType ?: ""
      if (code !in 200..299) {
        conn.disconnect()
        return mapOf("status" to code, "uri" to null, "name" to null, "contentType" to type, "size" to 0.0)
      }
      val name = fileName(conn.getHeaderField("Content-Disposition"), url)
      val dir = File(appContext.cacheDirectory, "web-download/${System.currentTimeMillis()}")
      dir.mkdirs()
      val out = File(dir, name)
      var size = 0L
      conn.inputStream.use { input ->
        out.outputStream().use { output ->
          val buf = ByteArray(64 * 1024)
          while (true) {
            val n = input.read(buf)
            if (n < 0) break
            size += n
            if (size > maxBytes) {
              output.close(); dir.deleteRecursively(); conn.disconnect()
              throw DownloadException("file too large")
            }
            output.write(buf, 0, n)
          }
        }
      }
      conn.disconnect()
      cookies.flush()
      return mapOf("status" to code, "uri" to out.toURI().toString(), "name" to name, "contentType" to type,
        "size" to size.toDouble(), "finalUrl" to url.toString())
    }
  }

  /** File name from Content-Disposition (filename* first), else the last part of the address; never a path. */
  private fun fileName(disposition: String?, url: URL): String {
    var name: String? = null
    if (disposition != null) {
      Regex("filename\\*\\s*=\\s*(?:UTF-8|utf-8)''([^;]+)").find(disposition)?.let {
        name = runCatching { URLDecoder.decode(it.groupValues[1].trim(), "UTF-8") }.getOrNull()
      }
      if (name == null) Regex("filename\\s*=\\s*\"?([^\";]+)\"?").find(disposition)?.let { name = it.groupValues[1].trim() }
    }
    if (name.isNullOrBlank()) {
      name = runCatching { URLDecoder.decode(url.path.substringAfterLast('/'), "UTF-8") }.getOrNull()
    }
    val safe = (name ?: "").substringAfterLast('/').substringAfterLast('\\')
      .replace(Regex("[^\\w.\\- ]+"), "_").trim().trimStart('.')
    return safe.ifBlank { "download" }.take(120)
  }
}

internal class DownloadException(reason: String) : CodedException("Download failed: $reason")
