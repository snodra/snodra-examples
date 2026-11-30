package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.AccessDeniedException
import com.damoreira.snodra.messaging.HubUnavailableException
import com.damoreira.snodra.messaging.MessageTimeoutException
import com.damoreira.snodra.messaging.MessagingException
import com.damoreira.snodra.messaging.NoHandlerException
import com.damoreira.snodra.messaging.RemoteHandlerException
import com.damoreira.snodra.messaging.StreamCancelledException
import org.springframework.http.HttpStatus
import kotlin.test.Test
import kotlin.test.assertEquals

/** The hub error → HTTP table of contracts/http.md, "Errors". */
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
}
