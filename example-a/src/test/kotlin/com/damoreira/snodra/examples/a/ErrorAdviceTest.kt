package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.AccessDeniedException
import com.damoreira.snodra.messaging.HubUnavailableException
import com.damoreira.snodra.messaging.MessageTimeoutException
import com.damoreira.snodra.messaging.MessagingException
import com.damoreira.snodra.messaging.NoHandlerException
import com.damoreira.snodra.messaging.RemoteHandlerException
import com.damoreira.snodra.messaging.StreamCancelledException
import org.springframework.http.HttpMethod
import org.springframework.http.HttpStatus
import org.springframework.web.HttpRequestMethodNotSupportedException
import org.springframework.web.servlet.resource.NoResourceFoundException
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

/** The hub error → HTTP table of contracts/http.md, "Errors", and the service's own error answers. */
class ErrorAdviceTest {
    private val advice = ErrorAdvice()

    private fun assertAnswer(e: MessagingException, status: HttpStatus, code: String) {
        val answer = advice.hub(e)
        assertEquals(status.value(), answer.statusCode.value(), code)
        assertEquals(code, answer.body!!.error)
    }

    @Test
    fun `hub errors answer the contract's code and status`() {
        assertAnswer(NoHandlerException("examples.Shout"), HttpStatus.SERVICE_UNAVAILABLE, "NO_HANDLER")
        assertAnswer(HubUnavailableException("no hub"), HttpStatus.SERVICE_UNAVAILABLE, "UNAVAILABLE")
        assertAnswer(MessageTimeoutException("examples.Shout"), HttpStatus.GATEWAY_TIMEOUT, "TIMEOUT")
        assertAnswer(AccessDeniedException("denied"), HttpStatus.FORBIDDEN, "PERMISSION_DENIED")
        assertAnswer(RemoteHandlerException("examples.Rows", "Rows failed at row 3", ByteArray(0)), HttpStatus.BAD_GATEWAY, "HANDLER_ERROR")
        assertAnswer(StreamCancelledException("cancelled by the hub"), HttpStatus.BAD_GATEWAY, "CANCELLED")
    }

    @Test
    fun `an unknown path is a 404 NOT_FOUND`() {
        val answer = advice.unknownPath(NoResourceFoundException(HttpMethod.GET, "/no/such/path", "no/such/path"))
        assertEquals(404, answer.statusCode.value())
        assertEquals("NOT_FOUND", answer.body!!.error)
    }

    @Test
    fun `an unexpected failure is a 502 ERROR_CODE_UNSPECIFIED`() {
        val answer = advice.unexpected(IllegalStateException("a bug"))
        assertEquals(502, answer.statusCode.value())
        assertEquals("ERROR_CODE_UNSPECIFIED", answer.body!!.error)
        assertEquals("java.lang.IllegalStateException: a bug", answer.body!!.message)
    }

    @Test
    fun `Spring's own refusals are left to Spring`() {
        val refusal = HttpRequestMethodNotSupportedException("DELETE")
        assertEquals(refusal, assertFailsWith<HttpRequestMethodNotSupportedException> { advice.unexpected(refusal) })
    }
}
