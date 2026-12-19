package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.MessageContext
import com.damoreira.snodra.messaging.codec.JsonCodec
import com.damoreira.snodra.messaging.handler.EventHandler
import org.springframework.stereotype.Component
import tools.jackson.databind.JsonNode

/** One event as `GET /events/seen` shows it: its wire [type] and its JSON [payload]. */
data class SeenEvent(val type: String, val payload: JsonNode)

/**
 * The events `GET /events/seen` shows, consumed by this service's `default` processor (no `@ProcessingGroup`): the six toy
 * events, handled here (every service's, so this instance sees its own greetings and, across the ring, everyone else's
 * toys), and the nineteen story events, which [StoryEvents] records through [add]. It keeps the last [CAPACITY] in memory,
 * newest last.
 */
@Component
class EventsSeen(private val codec: JsonCodec) {
    private val events = ArrayDeque<SeenEvent>() // guarded by `this`

    @EventHandler
    fun on(event: GreetingDelivered, ctx: MessageContext) = add(ctx, event)

    @EventHandler
    fun on(event: TextShouted, ctx: MessageContext) = add(ctx, event)

    @EventHandler
    fun on(event: TextReversed, ctx: MessageContext) = add(ctx, event)

    @EventHandler
    fun on(event: DiceRolled, ctx: MessageContext) = add(ctx, event)

    @EventHandler
    fun on(event: CoinFlipped, ctx: MessageContext) = add(ctx, event)

    /** Published by example-e while handling `examples.CheckPalindrome`. */
    @EventHandler
    fun on(event: PalindromeChecked, ctx: MessageContext) = add(ctx, event)

    /** The events kept, of exactly [type] when given, and with a string value containing [contains] (case-sensitive) when given. */
    @Synchronized
    fun seen(type: String?, contains: String?): List<SeenEvent> = events.filter { e ->
        (type == null || e.type == type) && (contains == null || strings(e.payload).any { contains in it })
    }

    /** Records [event], received as [MessageContext.type]. */
    @Synchronized
    fun add(ctx: MessageContext, event: Any) {
        events.addLast(SeenEvent(ctx.type, codec.decodeTree(codec.encode(event))))
        while (events.size > CAPACITY) events.removeFirst()
    }

    /** Every string value of [node], at any depth. */
    private fun strings(node: JsonNode): Sequence<String> = when {
        node.isString -> sequenceOf(node.asString())
        node.isContainer -> node.values().asSequence().flatMap(::strings)
        else -> emptySequence()
    }

    companion object {
        const val CAPACITY = 200
    }
}
