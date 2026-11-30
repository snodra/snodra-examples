package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.EventBus
import com.damoreira.snodra.messaging.handler.CommandHandler
import com.damoreira.snodra.messaging.handler.QueryHandler
import org.slf4j.LoggerFactory
import org.springframework.stereotype.Component
import java.time.Instant
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

/**
 * The toy of example-a: `examples.SendGreeting` and `examples.CountGreetings`. Greetings are counted per name in memory
 * (lost on restart, and per instance). Every greeting publishes `examples.GreetingDelivered`, which also starts the postcard
 * saga ([PostcardSaga]).
 */
@Component
class Greetings(private val events: EventBus) {
    private val log = LoggerFactory.getLogger(Greetings::class.java)
    private val counts = ConcurrentHashMap<String, AtomicLong>()

    @CommandHandler
    suspend fun handle(cmd: SendGreeting): GreetingAccepted {
        val id = UUID.randomUUID().toString()
        counts.computeIfAbsent(cmd.name) { AtomicLong() }.incrementAndGet()
        events.publish(GreetingDelivered(id, cmd.name, Instant.now().toString()), key = cmd.name)
        log.info("greeted name={} id={}", cmd.name, id)
        return GreetingAccepted(id, cmd.name)
    }

    @QueryHandler
    fun handle(q: CountGreetings): GreetingCount = GreetingCount(q.name, counts[q.name]?.get() ?: 0L)
}
