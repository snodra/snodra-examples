package com.damoreira.snodra.examples.a

import tools.jackson.databind.JsonNode

/*
 * Reading a JSON body field with the JSON type its endpoint names (contracts/http.md, head of the page): a string field
 * given as a number, boolean, object, array or null, and a number field given as a string or with a fraction, is a 400
 * `BAD_REQUEST`. Nothing is converted from one type into another.
 */

/** The string field [name] of [body]; blank is refused unless [blankAllowed]. */
fun textField(body: JsonNode, name: String, blankAllowed: Boolean = false): String {
    val value = body.get(name)
    requireRequest(value != null && value.isString) { "$name must be a JSON string" }
    val text = value!!.asString()
    requireRequest(blankAllowed || text.isNotBlank()) { "$name must not be blank" }
    return text
}

/** The integer field [name] of [body], at least [min]. */
fun intField(body: JsonNode, name: String, min: Long): Long {
    val value = body.get(name)
    requireRequest(value != null && value.isIntegralNumber && value.canConvertToLong()) { "$name must be a JSON integer" }
    val number = value!!.asLong()
    requireRequest(number >= min) { "$name must be at least $min" }
    return number
}
