package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.handler.QueryHandler
import org.springframework.stereotype.Component

/**
 * example-a's share of `examples.OrderFacts` (contracts/messages.md, "The order facts"), which all four services serve: the
 * order's status on this instance and the orders events it published for it ([Orders.facts]). The gather that asks every
 * instance of every service is [SharedCaller.facts] (`GET /scatter/order-facts`).
 */
@Component
class OrderFactsHandler(private val settings: Settings, private val orders: Orders) {
    @QueryHandler(shared = true)
    fun handle(q: OrderFacts): OrderFactsAnswer {
        val (status, facts) = orders.facts(q.orderId)
        return OrderFactsAnswer(settings.service, settings.instance, q.orderId, status, facts)
    }
}
