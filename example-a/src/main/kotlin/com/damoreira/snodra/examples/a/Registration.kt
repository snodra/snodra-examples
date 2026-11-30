package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.HubRegistrationRejectedException
import com.damoreira.snodra.messaging.hub.HubConnections
import jakarta.annotation.PreDestroy
import kotlinx.coroutines.runBlocking
import org.springframework.stereotype.Component
import java.time.Duration
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/**
 * How this service stands with the hubs, for `GET /info`: [rejection] is the message of the last refusal of its `Register`
 * by any hub since it started (null when none). The library raises a refusal from `HubConnections.awaitRegistered`, while a
 * hub has not accepted the registration, as a [HubRegistrationRejectedException]; this asks every second, and on [rejection].
 */
@Component
class Registration(private val hubs: HubConnections) {
    private val last = AtomicReference<String?>()
    private val timer = Executors.newSingleThreadScheduledExecutor { Thread(it, "registration-watch").apply { isDaemon = true } }

    init {
        timer.scheduleWithFixedDelay(::check, 1, 1, TimeUnit.SECONDS)
    }

    val rejection: String?
        get() {
            check()
            return last.get()
        }

    private fun check() {
        try {
            runBlocking { hubs.awaitRegistered(Duration.ofMillis(1)) }
        } catch (e: HubRegistrationRejectedException) {
            last.set(e.message)
        }
    }

    @PreDestroy
    fun stop() {
        timer.shutdownNow()
    }
}
