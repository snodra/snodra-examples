package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.AccessDeniedException
import com.damoreira.snodra.messaging.HandlerBusyException
import com.damoreira.snodra.messaging.HandlerDisconnectedException
import com.damoreira.snodra.messaging.HubConnectionLostException
import com.damoreira.snodra.messaging.HubUnavailableException
import com.damoreira.snodra.messaging.InvalidMessageException
import com.damoreira.snodra.messaging.MessageTimeoutException
import com.damoreira.snodra.messaging.MessagingException
import com.damoreira.snodra.messaging.NoHandlerException
import com.damoreira.snodra.messaging.RemoteHandlerException
import com.damoreira.snodra.messaging.StreamCancelledException
import com.damoreira.snodra.messaging.UnauthenticatedException
import org.slf4j.LoggerFactory
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.http.converter.HttpMessageNotReadableException
import org.springframework.web.ErrorResponse
import org.springframework.web.bind.MissingServletRequestParameterException
import org.springframework.web.bind.annotation.ExceptionHandler
import org.springframework.web.bind.annotation.RestControllerAdvice
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException
import org.springframework.web.servlet.resource.NoResourceFoundException

/** Every error answer's body (contracts/http.md, "Errors"); [message] is for people. */
data class ErrorBody(val error: String, val message: String)

/** An error this service answers itself: [code] `BAD_REQUEST` (400) or `NOT_FOUND` (404). */
class ApiError(val status: HttpStatus, val code: String, message: String) : RuntimeException(message) {
    companion object {
        fun badRequest(message: String) = ApiError(HttpStatus.BAD_REQUEST, "BAD_REQUEST", message)
        fun notFound(message: String) = ApiError(HttpStatus.NOT_FOUND, "NOT_FOUND", message)
    }
}

/** Fails with a 400 `BAD_REQUEST` saying [message] unless [condition] holds. */
fun requireRequest(condition: Boolean, message: () -> String) {
    if (!condition) throw ApiError.badRequest(message())
}

/**
 * Maps failures to the contract's error answers: the service's own 400 and 404; a parameter or body Spring cannot read (a
 * missing parameter, a number that is none, a body that is not JSON) as 400; an unknown path as 404 `NOT_FOUND`; a failed
 * request through the hub as the hub's error code name with its status, `UNAVAILABLE` (503) when no hub could take the
 * request; and any other failure as 502 `ERROR_CODE_UNSPECIFIED`.
 */
@RestControllerAdvice
class ErrorAdvice {
    private val log = LoggerFactory.getLogger(ErrorAdvice::class.java)

    @ExceptionHandler(ApiError::class)
    fun api(e: ApiError) = answer(e.status, e.code, e.message)

    @ExceptionHandler(
        MissingServletRequestParameterException::class,
        MethodArgumentTypeMismatchException::class,
        HttpMessageNotReadableException::class,
    )
    fun unreadable(e: Exception) = answer(HttpStatus.BAD_REQUEST, "BAD_REQUEST", e.message)

    @ExceptionHandler(MessagingException::class)
    fun hub(e: MessagingException): ResponseEntity<ErrorBody> {
        val code = hubCode(e)
        return answer(STATUS[code] ?: HttpStatus.BAD_GATEWAY, code, e.message)
    }

    @ExceptionHandler(NoResourceFoundException::class)
    fun unknownPath(e: NoResourceFoundException) = answer(HttpStatus.NOT_FOUND, "NOT_FOUND", "no such resource")

    /**
     * Anything else is unexpected: 502 `ERROR_CODE_UNSPECIFIED`, logged. Spring's own refusals (a 405, a 415) are rethrown, so
     * Spring answers them as before.
     */
    @ExceptionHandler(Exception::class)
    fun unexpected(e: Exception): ResponseEntity<ErrorBody> {
        if (e is ErrorResponse) throw e
        log.error("request failed", e)
        return answer(HttpStatus.BAD_GATEWAY, "ERROR_CODE_UNSPECIFIED", e.toString())
    }

    private fun answer(status: HttpStatus, code: String, message: String?) =
        ResponseEntity.status(status).body(ErrorBody(code, message.orEmpty()))

    companion object {
        /** The hub error code (or `UNAVAILABLE`) a failed request through the hub stands for. */
        fun hubCode(e: MessagingException): String = when (e) {
            is NoHandlerException -> "NO_HANDLER"
            is MessageTimeoutException -> "TIMEOUT"
            is HandlerDisconnectedException -> "HANDLER_DISCONNECTED"
            is RemoteHandlerException -> e.code
            is UnauthenticatedException -> "UNAUTHENTICATED"
            is InvalidMessageException -> "INVALID_REQUEST"
            is AccessDeniedException -> "PERMISSION_DENIED"
            is HandlerBusyException -> "RESOURCE_EXHAUSTED"
            is StreamCancelledException -> "CANCELLED"
            is HubUnavailableException, is HubConnectionLostException -> "UNAVAILABLE"
            else -> "ERROR_CODE_UNSPECIFIED"
        }

        /** The status of each code (contracts/http.md, "Errors"); any other code is a 502. */
        private val STATUS = mapOf(
            "NO_HANDLER" to HttpStatus.SERVICE_UNAVAILABLE,
            "TIMEOUT" to HttpStatus.GATEWAY_TIMEOUT,
            "HANDLER_DISCONNECTED" to HttpStatus.SERVICE_UNAVAILABLE,
            "PERMISSION_DENIED" to HttpStatus.FORBIDDEN,
            "RESOURCE_EXHAUSTED" to HttpStatus.SERVICE_UNAVAILABLE,
            "UNAVAILABLE" to HttpStatus.SERVICE_UNAVAILABLE,
        )
    }
}
