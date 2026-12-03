package com.ravenwatcher.mobile

import android.content.Intent
import android.os.Bundle
import java.io.File
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels

/** One launcher chooses the saved interface without changing the package or the server-side account. */
class NativeActivity : ComponentActivity() {
    private val model by viewModels<NativeChatModel>()
    private var native = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (getSharedPreferences("raven_connection", MODE_PRIVATE).getString("interface_mode", "native") == "web") {
            openWeb()
            return
        }
        native = true
        enableEdgeToEdge()
        lifecycleScope.launch(Dispatchers.IO) { clearOldPreviews() }
        setContent {
            RavenMobile(model, openWeb = { openWeb() })
        }
    }

    /** Expire private copies shared with Android viewers without disturbing files currently in use. */
    private fun clearOldPreviews() {
        val cutoff = System.currentTimeMillis() - 24 * 60 * 60 * 1000L
        File(cacheDir, "raven-open").listFiles()?.filter { it.lastModified() < cutoff }?.forEach { directory ->
            if (directory.isDirectory) directory.listFiles()?.forEach(File::delete)
            directory.delete()
        }
        cacheDir.listFiles()?.filter {
            (it.name.startsWith("raven-photo-") || it.name.startsWith("raven-layout-")) && it.lastModified() < cutoff
        }?.forEach(File::delete)
    }

    private fun openWeb() {
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT))
        finish()
    }

    override fun onStart() {
        super.onStart()
        if (native) model.setForeground(true)
    }

    override fun onStop() {
        if (native) model.setForeground(false)
        super.onStop()
    }
}
