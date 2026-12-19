package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.CommandBus
import com.damoreira.snodra.messaging.QueryBus
import com.damoreira.snodra.messaging.api.Command
import com.damoreira.snodra.messaging.api.MessageType
import com.damoreira.snodra.messaging.api.Query
import com.fasterxml.jackson.annotation.JsonCreator
import com.fasterxml.jackson.annotation.JsonValue
import org.springframework.stereotype.Component
import tools.jackson.databind.JsonNode
import tools.jackson.databind.node.JsonNodeFactory
import tools.jackson.databind.node.ObjectNode

/**
 * The toy of each service of the ring (contracts/http.md, "The ring and the toy"): its command, its query and their one
 * value field. `POST /ring/command` and `GET /ring/query` send the neighbour's ([Settings.neighbour]).
 *
 * The neighbour's classes are not on this service's classpath, so its command and query are sent by wire name with a JSON
 * payload: each wire name has a small class below that the library writes and reads as one JSON document (an any-JSON class:
 * a `@JsonValue` member), and the reply is read the same way, so it is returned exactly as the neighbour wrote it.
 */
val RING: Map<String, RingToy> = mapOf(
    "example-a" to RingToy("examples.SendGreeting", "examples.CountGreetings", "name", ::SendGreetingByName, ::CountGreetingsByName),
    "example-b" to RingToy("examples.Shout", "examples.Reverse", "text", ::ShoutByName, ::ReverseByName),
    "example-c" to RingToy("examples.RollDice", "examples.CountRolls", "player", ::RollDiceByName, ::CountRollsByName),
    "example-d" to RingToy("examples.FlipCoin", "examples.CountFlips", "caller", ::FlipCoinByName, ::CountFlipsByName),
    "example-e" to RingToy("examples.CheckPalindrome", "examples.CountPalindromes", "word", ::CheckPalindromeByName, ::CountPalindromesByName),
)

/** One row of [RING]: the wire names of a toy's [command] and [query], their value [field], and how to make each. */
class RingToy(
    val command: String,
    val query: String,
    val field: String,
    val commandOf: (ObjectNode) -> Command<JsonReply>,
    val queryOf: (ObjectNode) -> Query<JsonReply>,
)

/** What the ring and toy endpoints answer:the service that owns the type, the wire name sent, and the reply as received. */
data class ToyAnswer(val target: String, val type: String, val reply: Any)

/** Sends the neighbour's toy command and query through the hub. */
@Component
class RingCaller(settings: Settings, private val commands: CommandBus, private val queries: QueryBus) {
    private val neighbour = settings.neighbour
    private val toy = RING.getValue(neighbour)

    suspend fun command(value: String): ToyAnswer =
        ToyAnswer(neighbour, toy.command, commands.send(toy.commandOf(payload(value))).json)

    suspend fun query(value: String): ToyAnswer =
        ToyAnswer(neighbour, toy.query, queries.send(toy.queryOf(payload(value))).json)

    private fun payload(value: String): ObjectNode = JsonNodeFactory.instance.objectNode().put(toy.field, value)
}

/** A reply known only as JSON. */
class JsonReply @JsonCreator(mode = JsonCreator.Mode.DELEGATING) constructor(@get:JsonValue val json: JsonNode)

/** A request known only by its wire name (its subclass's `@MessageType`) and its JSON. */
abstract class ByName(@get:JsonValue val json: ObjectNode)

@MessageType("examples.SendGreeting")
class SendGreetingByName(json: ObjectNode) : ByName(json), Command<JsonReply>

@MessageType("examples.CountGreetings")
class CountGreetingsByName(json: ObjectNode) : ByName(json), Query<JsonReply>

@MessageType("examples.Shout")
class ShoutByName(json: ObjectNode) : ByName(json), Command<JsonReply>

@MessageType("examples.Reverse")
class ReverseByName(json: ObjectNode) : ByName(json), Query<JsonReply>

@MessageType("examples.RollDice")
class RollDiceByName(json: ObjectNode) : ByName(json), Command<JsonReply>

@MessageType("examples.CountRolls")
class CountRollsByName(json: ObjectNode) : ByName(json), Query<JsonReply>

@MessageType("examples.FlipCoin")
class FlipCoinByName(json: ObjectNode) : ByName(json), Command<JsonReply>

@MessageType("examples.CountFlips")
class CountFlipsByName(json: ObjectNode) : ByName(json), Query<JsonReply>

@MessageType("examples.CheckPalindrome")
class CheckPalindromeByName(json: ObjectNode) : ByName(json), Command<JsonReply>

@MessageType("examples.CountPalindromes")
class CountPalindromesByName(json: ObjectNode) : ByName(json), Query<JsonReply>
