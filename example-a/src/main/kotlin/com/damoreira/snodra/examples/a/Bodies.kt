package com.damoreira.snodra.examples.a

import tools.jackson.databind.JsonNode

/*
 * Reading a JSON body field with the JSON type its endpoint names (contracts/http.md, head of the page): a string field
 * given as a number, boolean, object, array or null is a 400 `BAD_REQUEST`. An integer field takes any JSON number
 * with an integral value (`3`, `3.0`, `3e0`, as JSON Schema's `integer`) and refuses a number with a fractional part,
 * a string, a boolean and null with a 400, and so is one beyond a 32-bit signed integer (above 2147483647). Nothing is
 * converted from one JSON type into another.
 */

/** The string field [name] of [body]; blank is refused unless [blankAllowed]. */
fun textField(body: JsonNode, name: String, blankAllowed: Boolean = false): String {
    val value = body.get(name)
    requireRequest(value != null && value.isString) { "$name must be a JSON string" }
    val text = value!!.asString()
    requireRequest(blankAllowed || text.isNotBlank()) { "$name must not be blank" }
    return text
}

/**
 * The integer field [name] of [body]: a JSON number with an integral value (`3.0` is 3) within a 32-bit signed integer,
 * at least [min].
 */
fun intField(body: JsonNode, name: String, min: Int): Int {
    val value = body.get(name)
    requireRequest(value != null && value.isNumber && value.canConvertToExactIntegral()) { "$name must be a JSON integer" }
    requireRequest(value!!.canConvertToInt()) { "$name is too large" }
    val number = value.asInt()
    requireRequest(number >= min) { "$name must be at least $min" }
    return number
}
