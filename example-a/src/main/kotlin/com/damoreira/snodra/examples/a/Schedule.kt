package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.MessagingException
import com.damoreira.snodra.messaging.hub.HubConnections
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import org.slf4j.LoggerFactory
import org.springframework.boot.context.event.ApplicationReadyEvent
import org.springframework.context.event.ContextClosedEvent
import org.springframework.context.event.EventListener
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.RestController
import java.security.SecureRandom
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import kotlin.random.Random

/**
 * The built-in schedule's settings (contracts/http.md, "GET /schedule"), read by `main` before Spring starts, so that a wrong
 * value stops the service with one line:
 *
 * - [enabled]: `EXAMPLES_SCHEDULE`, `on` (the default) or `off`;
 * - [min], [max]: `EXAMPLES_SCHEDULE_MIN` (`30s`) and `EXAMPLES_SCHEDULE_MAX` (`60s`), the bounds of the wait before each
 *   round: a whole number followed by `ms`, `s` or `m`, the minimum not above the maximum. [minText] and [maxText] are the
 *   values as given, which `GET /schedule` shows.
 */
data class ScheduleSettings(
    val enabled: Boolean,
    val min: Duration,
    val max: Duration,
    val minText: String,
    val maxText: String,
) {
    companion object {
        private val DURATION = Regex("([0-9]+)(ms|s|m)")

        /** The settings over any variable lookup; a blank variable counts as unset. A wrong value is an [IllegalArgumentException] whose message is `<VARIABLE>: <what is wrong>`. */
        fun from(lookup: (String) -> String?): ScheduleSettings {
            fun value(name: String, default: String) = lookup(name)?.trim()?.ifEmpty { null } ?: default
            val switch = value("EXAMPLES_SCHEDULE", "on")
            require(switch == "on" || switch == "off") { "EXAMPLES_SCHEDULE: '$switch' is neither on nor off" }
            val minText = value("EXAMPLES_SCHEDULE_MIN", "30s")
            val maxText = value("EXAMPLES_SCHEDULE_MAX", "60s")
            val min = duration("EXAMPLES_SCHEDULE_MIN", minText)
            val max = duration("EXAMPLES_SCHEDULE_MAX", maxText)
            require(min <= max) { "EXAMPLES_SCHEDULE_MIN: $minText is greater than EXAMPLES_SCHEDULE_MAX ($maxText)" }
            return ScheduleSettings(switch == "on", min, max, minText, maxText)
        }

        private fun duration(name: String, text: String): Duration {
            val match = DURATION.matchEntire(text)
            requireNotNull(match) { "$name: '$text' is not a duration (a whole number followed by ms, s or m)" }
            val amount = requireNotNull(match.groupValues[1].toLongOrNull()) { "$name: '$text' is too large" }
            val millis = when (match.groupValues[2]) {
                "ms" -> 1L
                "s" -> 1_000L
                else -> 60_000L
            }
            return try {
                Duration.ofMillis(Math.multiplyExact(amount, millis))
            } catch (_: ArithmeticException) {
                throw IllegalArgumentException("$name: '$text' is too large")
            }
        }
    }
}

/** `GET /schedule`'s answer: the settings, the rounds run so far, and the last one (`null` before the first). */
data class ScheduleView(val enabled: Boolean, val min: String, val max: String, val rounds: Long, val last: RoundView?)

/** One round: its number, when it started, `ok` when every step was ok (else `failed`), and its steps in order. */
data class RoundView(val round: Long, val at: String, val outcome: String, val steps: List<StepView>)

/** One step of a round: its name, whether it was ok, and what went wrong (text, `null` when ok). */
data class StepView(val step: String, val ok: Boolean, val error: String?)

/**
 * The built-in schedule: while [ScheduleSettings.enabled], once registered with a hub, this instance runs a round after a wait
 * drawn uniformly between the bounds (from a generator seeded with its instance's host name), again and again. A round calls
 * the same code the HTTP endpoints call, in the order of contracts/http.md, and goes on after a failed step; it logs one line.
 */
@Component
class Schedule(
    private val settings: Settings,
    private val schedule: ScheduleSettings,
    private val hubs: HubConnections,
    private val toy: ToyCaller,
    private val ring: RingCaller,
    private val shared: SharedCaller,
    private val orders: OrderCaller,
    private val counters: CounterHandler,
    private val notes: AuditNotes,
) {
    private val log = LoggerFactory.getLogger(Schedule::class.java)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @Volatile
    private var job: Job? = null

    /** This process's run: unique per start, so the values of a round never repeat those of an earlier start. */
    private val run = newRun()

    @Volatile
    private var state = ScheduleView(schedule.enabled, schedule.minText, schedule.maxText, 0, null)

    val view: ScheduleView get() = state

    @EventListener(ApplicationReadyEvent::class)
    fun start() {
        if (!schedule.enabled) return
        job = scope.launch {
            awaitRegistered()
            val random = Random(settings.instance.hashCode())
            var round = 0L
            while (true) {
                delay(random.nextLong(schedule.min.toMillis(), schedule.max.toMillis() + 1))
                round += 1
                val result = round(round)
                state = state.copy(rounds = round, last = result)
                val failed = result.steps.filterNot { it.ok }.joinToString(",") { it.step }
                log.info("schedule round={} outcome={} failed={}", round, result.outcome, failed)
            }
        }
    }

    /** Before the library stops its hub connections: the round in flight is cancelled, nothing is logged for it. */
    @EventListener(ContextClosedEvent::class)
    fun stop() {
        runBlocking { withTimeoutOrNull(STOP_WAIT) { job?.cancelAndJoin() } }
    }

    /** Until any hub has confirmed the registration: one hub of the pair being down must not hold the schedule back. */
    private suspend fun awaitRegistered() {
        while (true) {
            try {
                if (awaitAnyHub(hubs.connected, REGISTRATION_WAIT)) return
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Refused for now (GET /info shows why), or no hub to ask: the library keeps trying.
                delay(REGISTRATION_WAIT.toMillis())
            }
        }
    }

    /** Round [r]: every step in order, with `v` = `<service>-<run>-r<r>`. */
    private suspend fun round(r: Long): RoundView {
        val at = AT.format(Instant.now())
        val v = roundValue(settings.service, run, r)
        val (customer, sku, quantity) = orderOf(v, r)
        val steps = listOf(
            step("story.command") { orders.place(v, customer, sku, quantity) },
            step("story.query") {
                if (orders.get(v).status == Order.UNKNOWN) throw ApiError.notFound("no order $v")
            },
            step("toy.command") { toy.command(toyValue(settings.service, v, r)) },
            step("toy.query") { toy.query(v) },
            step("ring.command") { ring.command(v) },
            step("ring.query") { ring.query(v) },
            step("inventory.scatter") { shared.scatter("widget", 0) },
            step("facts.scatter") { shared.facts(v) },
            step("rows.stream") { shared.rows(count = 20, credit = 8, maxResults = 0, take = 0, failAt = 0) },
            step("counter.subscribe") {
                val watch = shared.watch(v, updates = 1, timeoutMs = SUBSCRIBE_TIMEOUT_MS) { counters.increment(v) }
                check(watch.updates.any { it.service == settings.service && it.instance == settings.instance }) {
                    "no update of its own increment within $SUBSCRIBE_TIMEOUT_MS ms"
                }
            },
            step("audit.note") { notes.publish(v, if (r % 6 == 0L) "fail-$v" else v) },
        )
        return RoundView(r, at, if (steps.all { it.ok }) "ok" else "failed", steps)
    }

    companion object {
        /**
         * Runs one step. The schedule's own cancellation (the service stops) ends the round; any other cancellation, such as
         * a timeout of a callee, is a failed step like any other failure.
         */
        suspend fun step(name: String, call: suspend () -> Unit): StepView = try {
            call()
            StepView(name, true, null)
        } catch (e: CancellationException) {
            currentCoroutineContext().ensureActive()
            StepView(name, false, e.toString())
        } catch (e: MessagingException) {
            StepView(name, false, "${ErrorAdvice.hubCode(e)}: ${e.message}")
        } catch (e: ApiError) {
            StepView(name, false, "${e.code}: ${e.message}")
        } catch (e: Exception) {
            StepView(name, false, e.toString())
        }

        /** How long `counter.subscribe` waits for the initial result, and then for the update of its own increment. */
        const val SUBSCRIBE_TIMEOUT_MS = 5_000L

        private val REGISTRATION_WAIT: Duration = Duration.ofSeconds(5)
        private const val STOP_WAIT = 10_000L
        private val AT = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'").withZone(ZoneOffset.UTC)

        /**
         * True once [connected] is true, false if [wait] passes first. [HubConnections.connected] is true while at least one
         * hub is live, that is its stream completed the handshake: the hub accepted the `Register` and answered `RegisterAck`.
         * (`HubConnections.awaitRegistered` waits for every configured hub instead.)
         */
        suspend fun awaitAnyHub(connected: Flow<Boolean>, wait: Duration): Boolean =
            withTimeoutOrNull(wait.toMillis()) { connected.first { it } } != null

        /** 6 lower-case hex characters from the default (OS-seeded) random source, never from the schedule's generator. */
        fun newRun(): String = "%06x".format(SecureRandom().nextInt(1 shl 24))

        /** The value `v` of round [r] of the run [run]: `<service>-<run>-r<r>`. */
        fun roundValue(service: String, run: String, r: Long): String = "$service-$run-r$r"

        /**
         * The order of round [r], whose value is [v]: (customer, SKU, quantity), walking the outcomes by `r % 7` (contracts/http.md,
         * "GET /schedule"): 1 and 6 paid, invoiced and delivered, 2 out of stock, 3 declined, 4 the slow partner (paid and
         * delivered), 5 the silent partner (the payment deadline), 0 never invoiced (the shipment's invoice deadline cancels
         * it and the order ends `SHIPMENT_CANCELLED` / `NOT_INVOICED`).
         */
        fun orderOf(v: String, r: Long): Triple<String, String, Int> = when (r % 7) {
            0L -> Triple("noinvoice-$v", "sku-$v", 1)
            2L -> Triple(v, "out-$v", 1)
            3L -> Triple("declined-$v", "sku-$v", 1)
            4L -> Triple("poll-$v", "sku-$v", 1)
            5L -> Triple("silent-$v", "sku-$v", 1)
            else -> Triple(v, "sku-$v", 1)
        }

        /**
         * The toy command's value in round [r], whose value is [v]: on the services with a partner saga (`example-a`,
         * `example-b`) the prefix makes the partner answer by webhook, by polling or on the topic in turn; elsewhere [v] as it is.
         */
        fun toyValue(service: String, v: String, r: Long): String {
            if (service != "example-a" && service != "example-b") return v
            return when (r % 4) {
                0L -> "webhook-$v"
                1L -> "poll-$v"
                2L -> "topic-$v"
                else -> v
            }
        }
    }
}

/** `GET /schedule`: the built-in schedule's settings and its last round. */
@RestController
class ScheduleController(private val schedule: Schedule) {
    @GetMapping("/schedule")
    fun schedule(): ScheduleView = schedule.view
}
