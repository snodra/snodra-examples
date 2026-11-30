package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.QueryUpdateEmitter
import com.damoreira.snodra.messaging.emit
import com.damoreira.snodra.messaging.handler.QueryHandler
import com.damoreira.snodra.messaging.hub.SubscriptionRegistry
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import org.springframework.stereotype.Component
import java.util.concurrent.atomic.AtomicLong

/*
 * example-a's share of the four shared queries, which all four services serve (`@QueryHandler(shared = true)`), so a
 * point query reaches one instance of any of them and a scatter-gather asks every instance of all of them
 * (contracts/messages.md, "Shared queries").
 */

/** `examples.Inventory`: example-a holds [COUNT] of every item, and counts the inventory queries it answered. */
@Component
class InventoryHandler(private val settings: Settings) {
    private val answered = AtomicLong()

    @QueryHandler(shared = true)
    fun handle(q: Inventory): InventoryLevel =
        InventoryLevel(settings.service, settings.instance, q.item, COUNT, answered.incrementAndGet())

    companion object {
        const val COUNT = 7L
    }
}

/**
 * `examples.Rows`: streams the rows 1..count, paced by the collector's credits. With `failAt > 0` the flow throws on reaching
 * that row, so the collector gets `HANDLER_ERROR` after `failAt - 1` rows.
 */
@Component
class RowsHandler(private val settings: Settings) {
    @QueryHandler(shared = true)
    fun handle(q: Rows): Flow<Row> = flow {
        for (n in 1..q.count) {
            if (q.failAt > 0 && n == q.failAt) throw IllegalStateException("Rows failed at row $n")
            emit(Row(settings.service, settings.instance, n))
        }
    }
}

/**
 * `examples.WatchCounter`: an in-memory counter per name. The handler answers the initial result (the counter's current
 * value, 0 for a name nobody incremented here); [increment] (`POST /counters/{name}/increment`) adds one and pushes the new
 * value to every subscription of that name this instance serves.
 */
@Component
class CounterHandler(private val settings: Settings, private val emitter: QueryUpdateEmitter) {
    private val counters = HashMap<String, Long>() // guarded by `this`

    @QueryHandler(shared = true)
    @Synchronized
    fun handle(q: WatchCounter): Counter = Counter(settings.service, settings.instance, q.name, counters[q.name] ?: 0)

    /** Synchronized, so that two increments emit in the order of their values: a subscriber sees 1, then 2. */
    @Synchronized
    fun increment(name: String): Counter {
        val value = (counters[name] ?: 0) + 1
        counters[name] = value
        emitter.emit<WatchCounter, CounterChanged>({ it.name == name }, CounterChanged(settings.service, settings.instance, name, value))
        return Counter(settings.service, settings.instance, name, value)
    }
}

/** `examples.OpenSubscriptions`: how many subscriptions this instance serves now, of every type, over every hub. */
@Component
class OpenSubscriptionsHandler(private val settings: Settings, private val registry: SubscriptionRegistry) {
    @QueryHandler(shared = true)
    fun handle(q: OpenSubscriptions): SubscriptionCount =
        SubscriptionCount(settings.service, settings.instance, registry.size.toLong())
}
