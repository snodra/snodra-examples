package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.CommandBus
import com.damoreira.snodra.messaging.QueryBus
import org.springframework.stereotype.Component
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestParam
import org.springframework.web.bind.annotation.RestController
import tools.jackson.databind.JsonNode

/**
 * The ring and the toy (contracts/http.md): `/ring/command` and `/ring/query` send the neighbour's toy through the hub
 * ([RingCaller]); `/toy/command` and `/toy/query` send
 * this service's own ([ToyCaller]), which the library answers in-process by default (a command or a not-shared query
 * this instance handles), and through a hub when it sends everything through one, as in the sandbox
 * (`EXAMPLES_THROUGH_HUB`); with one instance the count is this instance's.
 */
@RestController
class ToyController(private val ring: RingCaller, private val toy: ToyCaller) {
    @PostMapping("/ring/command")
    suspend fun ringCommand(@RequestBody body: JsonNode): ToyAnswer = ring.command(value(body))

    @GetMapping("/ring/query")
    suspend fun ringQuery(@RequestParam value: String): ToyAnswer = ring.query(nonBlank(value))

    @PostMapping("/toy/command")
    suspend fun toyCommand(@RequestBody body: JsonNode): ToyAnswer = toy.command(value(body))

    @GetMapping("/toy/query")
    suspend fun toyQuery(@RequestParam value: String): ToyAnswer = toy.query(nonBlank(value))

    /** The request's `value`: a JSON string that is not blank. */
    private fun value(body: JsonNode): String {
        val value = body.get("value")
        requireRequest(value != null && value.isString) { "value must be a JSON string" }
        return nonBlank(value!!.asString())
    }

    private fun nonBlank(value: String): String = value.also { requireRequest(it.isNotBlank()) { "value must not be blank" } }
}

/** Sends this service's own toy command and query (`examples.SendGreeting`, `examples.CountGreetings`). */
@Component
class ToyCaller(private val settings: Settings, private val commands: CommandBus, private val queries: QueryBus) {
    suspend fun command(value: String): ToyAnswer =
        ToyAnswer(settings.service, "examples.SendGreeting", commands.send(SendGreeting(value)))

    suspend fun query(value: String): ToyAnswer =
        ToyAnswer(settings.service, "examples.CountGreetings", queries.send(CountGreetings(value)))
}
