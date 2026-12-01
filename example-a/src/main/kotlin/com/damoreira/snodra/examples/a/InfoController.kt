package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.config.SnodraMessagingProperties
import com.damoreira.snodra.messaging.hub.HubProtocol
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RestController

/** `GET /info`'s answer (contracts/http.md). */
data class Info(
    val service: String,
    val language: String,
    val library: String,
    val libraryVersion: String,
    val instance: String,
    val neighbour: String,
    val rejection: String?,
    val throughHub: Boolean,
)

/**
 * `GET /info`: what the service is and how it stands with the hub. `throughHub` is the library's
 * `snodra.messaging.hub.always-route-through-hub`, as the library bound it.
 */
@RestController
class InfoController(
    private val settings: Settings,
    private val registration: Registration,
    private val messaging: SnodraMessagingProperties,
) {
    @GetMapping("/info")
    fun info() = Info(
        service = settings.service,
        language = "kotlin",
        library = "com.damoreira.snodra:snodra-messaging",
        libraryVersion = LIBRARY_VERSION,
        instance = settings.instance,
        neighbour = settings.neighbour,
        rejection = registration.rejection,
        throughHub = messaging.hub.alwaysRouteThroughHub,
    )

    companion object {
        /** The version of the library on the classpath, as it announces itself to the hub (`snodra-messaging/<version>`). */
        val LIBRARY_VERSION: String = HubProtocol.CLIENT_VERSION.substringAfter('/')
    }
}
