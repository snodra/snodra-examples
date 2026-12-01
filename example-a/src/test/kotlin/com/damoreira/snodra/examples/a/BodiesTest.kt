package com.damoreira.snodra.examples.a

import org.junit.jupiter.api.Test
import org.junit.jupiter.api.assertThrows
import org.springframework.http.HttpStatus
import tools.jackson.databind.JsonNode
import tools.jackson.databind.json.JsonMapper
import kotlin.test.assertEquals

class BodiesTest {
    private fun json(text: String): JsonNode = JsonMapper().readTree(text)

    private fun assertBadRequest(call: () -> Any) {
        val e = assertThrows<ApiError> { call() }
        assertEquals(HttpStatus.BAD_REQUEST, e.status)
        assertEquals("BAD_REQUEST", e.code)
    }

    @Test
    fun `a text field that is a number is a bad request`() = assertBadRequest { textField(json("""{"key":5}"""), "key") }

    @Test
    fun `a text field that is null, missing or an object is a bad request`() {
        assertBadRequest { textField(json("""{"key":null}"""), "key") }
        assertBadRequest { textField(json("""{}"""), "key") }
        assertBadRequest { textField(json("""{"key":{}}"""), "key") }
    }

    @Test
    fun `a blank text field is a bad request unless blank is allowed`() {
        assertBadRequest { textField(json("""{"key":" "}"""), "key") }
        assertEquals("", textField(json("""{"key":""}"""), "key", blankAllowed = true))
    }

    @Test
    fun `a text field returns its text`() = assertEquals("k", textField(json("""{"key":"k"}"""), "key"))

    @Test
    fun `an int field that is a string, a boolean, null, a fraction, beyond 32 bits or below the minimum is a bad request`() {
        assertBadRequest { intField(json("""{"n":"3"}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":true}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":null}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":3.5}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":0.35e1}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":1e30}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":99999999999999999999}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":3000000000}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":2147483648}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":3e9}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":0}"""), "n", min = 1) }
        assertBadRequest { intField(json("""{"n":0.0}"""), "n", min = 1) }
    }

    @Test
    fun `an int field returns its number`() {
        assertEquals(3, intField(json("""{"n":3}"""), "n", min = 1))
        assertEquals(2147483647, intField(json("""{"n":2147483647}"""), "n", min = 1))
    }

    @Test
    fun `an int field takes a number with an integral value`() {
        assertEquals(3, intField(json("""{"n":3.0}"""), "n", min = 1))
        assertEquals(3, intField(json("""{"n":3e0}"""), "n", min = 1))
        assertEquals(30, intField(json("""{"n":0.3E2}"""), "n", min = 1))
    }
}
