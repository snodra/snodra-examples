package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.HubRegistrationRejectedException
import com.damoreira.snodra.messaging.hub.HubConnections
import jakarta.annotation.PreDestroy
import kotlinx.coroutines.runBlocking
import org.slf4j.LoggerFactory
import org.springframework.beans.factory.annotation.Autowired
import org.springframework.stereotype.Component
import java.time.Duration
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/**
 * How this service stands with the hubs, for `GET /info`: [rejection] is the message of the last refusal of its `Register`
 * by any hub since it started (null when none). The library raises a refusal from `HubConnections.awaitRegistered`, while a
 * hub has not accepted the registration, as a [HubRegistrationRejectedException]; a hub that has merely not confirmed it yet
 * makes the call return false at its timeout. [probe] is that call; this asks every second, and on [rejection].
 */
@Component
class Registration(private val probe: suspend (Duration) -> Boolean) {
    @Autowired
    constructor(hubs: HubConnections) : this({ timeout -> hubs.awaitRegistered(timeout) })

    private val log = LoggerFactory.getLogger(Registration::class.java)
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

    /**
     * Records a refusal; anything else (not registered yet, a hub that cannot be asked) leaves [rejection] as it was. It never
     * throws: an exception would end the scheduled check, and `/info` must not fail for it.
     */
    internal fun check() {
        try {
            runBlocking { probe(PROBE_WAIT) }
        } catch (e: HubRegistrationRejectedException) {
            last.set(e.message)
        } catch (e: Exception) {
            log.debug("registration check failed: {}", e.toString())
        }
    }

    @PreDestroy
    fun stop() {
        timer.shutdownNow()
    }

    private companion object {
        val PROBE_WAIT: Duration = Duration.ofMillis(1)
    }
}
