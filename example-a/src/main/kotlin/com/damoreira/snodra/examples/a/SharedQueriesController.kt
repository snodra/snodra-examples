package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.QueryBus
import com.damoreira.snodra.messaging.ScatterOptions
import com.damoreira.snodra.messaging.StreamOptions
import com.damoreira.snodra.messaging.SubscriptionOptions
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.withTimeoutOrNull
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import java.time.Duration

/** One part of a scatter-gather: what the hub says about the target, then its result or its error. */
data class InventoryPart(val service: String, val instance: String, val result: InventoryLevel?, val error: PartError?)

/** A failed part: the hub error code name and its message. */
data class PartError(val code: String, val message: String)

/** `GET /scatter/inventory`'s answer: the parts in arrival order, how many failed, how many targets had not answered. */
data class InventoryGather(val parts: List<InventoryPart>, val failed: Int, val timedOut: Int)

/** One part of the order-facts gather: what the hub says about the target, then its answer or its error. */
data class FactsPart(val service: String, val instance: String, val result: OrderFactsAnswer?, val error: PartError?)

/** `GET /scatter/order-facts`'s answer, as [InventoryGather]. */
data class FactsGather(val parts: List<FactsPart>, val failed: Int, val timedOut: Int)

/** `GET /stream/rows`'s answer: the rows in arrival order, their number, and the service that streamed them. */
data class RowsResult(val rows: List<Row>, val count: Int, val service: String?)

/** `GET /subscribe/counter`'s answer: the initial result, the updates that arrived, and whether all that was asked for came. */
data class CounterWatch(val initial: Counter, val updates: List<CounterChanged>, val complete: Boolean)

/**
 * The caller side of the four shared queries (contracts/http.md, "Shared queries") and of the order facts (`examples.OrderFacts`,
 * "The story"), and the increment of this instance's own counter ([CounterHandler]). The calls themselves are [SharedCaller]'s, which the built-in schedule calls too.
 */
@RestController
class SharedQueriesController(
    private val queries: QueryBus,
    private val shared: SharedCaller,
    private val counters: CounterHandler,
) {

    @GetMapping("/inventory")
    suspend fun inventory(@RequestParam(defaultValue = "widget") item: String): InventoryLevel {
        requireRequest(item.isNotBlank()) { "item must not be blank" }
        return queries.send(Inventory(item))
    }

    @GetMapping("/scatter/inventory")
    suspend fun scatter(
        @RequestParam(defaultValue = "widget") item: String,
        @RequestParam(defaultValue = "0") maxResults: Int,
    ): InventoryGather {
        requireRequest(item.isNotBlank()) { "item must not be blank" }
        requireRequest(maxResults >= 0) { "maxResults must not be negative" }
        return shared.scatter(item, maxResults)
    }

    /** `examples.OrderFacts` to every instance of every service, within the gather's deadline; a missing or blank `orderId` is a 400. */
    @GetMapping("/scatter/order-facts")
    suspend fun orderFacts(@RequestParam orderId: String): FactsGather {
        requireRequest(orderId.isNotBlank()) { "orderId must not be blank" }
        return shared.facts(orderId)
    }

    /**
     * `count` rows from one instance of any service; `credit` is the credit window, `maxResults` lets the hub end the stream
     * after that many rows, `take` stops the collection after that many (a cancel to the hub), `failAt` makes the handler fail
     * on that row.
     */
    @GetMapping("/stream/rows")
    suspend fun rows(
        @RequestParam(defaultValue = "10") count: Int,
        @RequestParam(defaultValue = "64") credit: Int,
        @RequestParam(defaultValue = "0") maxResults: Int,
        @RequestParam(defaultValue = "0") take: Int,
        @RequestParam(defaultValue = "0") failAt: Int,
    ): RowsResult {
        requireRequest(count >= 0) { "count must not be negative" }
        requireRequest(credit >= 1) { "credit must be at least 1" }
        requireRequest(maxResults >= 0) { "maxResults must not be negative" }
        requireRequest(take >= 0) { "take must not be negative" }
        requireRequest(failAt >= 0) { "failAt must not be negative" }
        return shared.rows(count, credit, maxResults, take, failAt)
    }

    /**
     * Subscribes to the counter [name], collects the initial result and up to [updates] updates, and cancels the subscription
     * in every case. [timeoutMs] bounds the initial result and, separately, the wait for the updates.
     */
    @GetMapping("/subscribe/counter")
    suspend fun watch(
        @RequestParam name: String,
        @RequestParam(defaultValue = "1") updates: Int,
        @RequestParam(defaultValue = "10000") timeoutMs: Long,
    ): CounterWatch {
        requireRequest(name.isNotBlank()) { "name must not be blank" }
        requireRequest(updates >= 0) { "updates must not be negative" }
        requireRequest(timeoutMs >= 1) { "timeoutMs must be at least 1" }
        return shared.watch(name, updates, timeoutMs)
    }

    @PostMapping("/counters/{name}/increment")
    fun increment(@PathVariable name: String): Counter {
        requireRequest(name.isNotBlank()) { "name must not be blank" }
        return counters.increment(name)
    }

    /** The subscriptions every instance serves now: one `SubscriptionCount` per instance that answered in time. */
    @GetMapping("/subscribe/open")
    suspend fun open(): List<SubscriptionCount> =
        queries.scatterGather(OpenSubscriptions(), ScatterOptions(timeout = GATHER_DEADLINE)).parts.mapNotNull { it.result }

    companion object {
        /** The deadline of a whole scatter-gather. */
        val GATHER_DEADLINE: Duration = Duration.ofSeconds(3)

        /** The stream's idle timeout: the hub ends it with `TIMEOUT` when no row arrives within it. */
        val STREAM_IDLE_TIMEOUT: Duration = Duration.ofSeconds(5)
    }
}

/**
 * The calls of the shared queries, as `GET /scatter/inventory`, `GET /scatter/order-facts`, `GET /stream/rows` and
 * `GET /subscribe/counter` make them.
 */
@Component
class SharedCaller(private val queries: QueryBus) {
    suspend fun scatter(item: String, maxResults: Int): InventoryGather {
        val options = ScatterOptions(timeout = SharedQueriesController.GATHER_DEADLINE, maxResults = maxResults)
        val result = queries.scatterGather(Inventory(item), options)
        return InventoryGather(
            parts = result.parts.map { p ->
                InventoryPart(p.service, p.instance, p.result, p.error?.let { PartError(it.code, it.message.orEmpty()) })
            },
            failed = result.failed,
            timedOut = result.timedOut,
        )
    }

    /** What every live instance of every service knows of the order [orderId] (`GET /scatter/order-facts`). */
    suspend fun facts(orderId: String): FactsGather {
        val result = queries.scatterGather(OrderFacts(orderId), ScatterOptions(timeout = SharedQueriesController.GATHER_DEADLINE))
        return FactsGather(
            parts = result.parts.map { p ->
                FactsPart(p.service, p.instance, p.result, p.error?.let { PartError(it.code, it.message.orEmpty()) })
            },
            failed = result.failed,
            timedOut = result.timedOut,
        )
    }

    suspend fun rows(count: Int, credit: Int, maxResults: Int, take: Int, failAt: Int): RowsResult {
        val options = StreamOptions(timeout = SharedQueriesController.STREAM_IDLE_TIMEOUT, maxResults = maxResults, initialCredit = credit)
        var flow = queries.stream(Rows(count, failAt), options)
        if (take > 0) flow = flow.take(take)
        val rows = flow.toList()
        return RowsResult(rows, rows.size, rows.firstOrNull()?.service)
    }

    /**
     * Subscribes to the counter [name], calls [opened] once the initial result is in (the subscription is open), collects up
     * to [updates] updates, and cancels the subscription in every case.
     */
    suspend fun watch(name: String, updates: Int, timeoutMs: Long, opened: () -> Unit = {}): CounterWatch {
        val subscription = queries.subscribe(WatchCounter(name), SubscriptionOptions(timeout = Duration.ofMillis(timeoutMs)))
        val collected = mutableListOf<CounterChanged>()
        try {
            opened()
            if (updates > 0) withTimeoutOrNull(timeoutMs) { subscription.updates.take(updates).collect { collected += it } }
        } finally {
            // A failing cancel must not hide the outcome of the collection.
            runCatching { subscription.cancel() }
        }
        return CounterWatch(subscription.initial, collected, complete = collected.size == updates)
    }
}
