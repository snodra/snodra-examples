package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.InvalidMessageException
import com.damoreira.snodra.messaging.codec.JsonCodec
import com.damoreira.snodra.messaging.external.ExternalEventIngress
import com.damoreira.snodra.messaging.external.WebhookSignatureVerifier
import org.slf4j.LoggerFactory
import org.springframework.http.HttpHeaders
import org.springframework.http.HttpStatus
import org.springframework.http.ResponseEntity
import org.springframework.web.bind.annotation.GetMapping
import org.springframework.web.bind.annotation.PathVariable
import org.springframework.web.bind.annotation.PostMapping
import org.springframework.web.bind.annotation.RequestBody
import org.springframework.web.bind.annotation.RequestHeader
import org.springframework.web.bind.annotation.RestController

/** The postcard saga's HTTP side (contracts/http.md, "Partner sagas"): the partner's webhook and the outcomes. */
@RestController
class PostcardsController(
    private val verifier: WebhookSignatureVerifier,
    private val ingress: ExternalEventIngress,
    private val codec: JsonCodec,
    private val postcards: Postcards,
    private val settings: Settings,
) {
    private val log = LoggerFactory.getLogger(PostcardsController::class.java)

    /**
     * The partner's webhook: the raw body is verified against the shared secret before it is read, then the notification goes
     * to the library's ingress, which applies a delivery once by its `deliveryId` (the source `partner`, shared with the topic).
     * No body: 200 for a new and a repeated delivery, 401 for a missing or wrong secret or signature, 400 for a body that is no
     * notification, 500 for any other failure (the partner retries).
     */
    @PostMapping("/printer/webhook")
    fun webhook(@RequestBody(required = false) body: ByteArray?, @RequestHeader headers: HttpHeaders): ResponseEntity<Void> {
        val raw = body ?: ByteArray(0)
        if (!verifier.verify(settings.partner.webhookSecret, null, headers.toSingleValueMap(), raw)) {
            return ResponseEntity.status(HttpStatus.UNAUTHORIZED).build()
        }
        val notification = try {
            codec.decode(raw, PartnerNotification::class)
        } catch (_: InvalidMessageException) {
            return ResponseEntity.badRequest().build()
        }
        return try {
            ingress.accept("partner", notification.deliveryId, PostcardPrinted(notification.jobId, notification.name))
            ResponseEntity.ok().build()
        } catch (e: Exception) {
            log.warn("webhook delivery {} failed: {}", notification.deliveryId, e.toString())
            ResponseEntity.internalServerError().build()
        }
    }

    /** How the postcard of [jobId] ended; 404 `NOT_FOUND` while it is in flight or for an unknown job. */
    @GetMapping("/postcards/{jobId}")
    fun outcome(@PathVariable jobId: String): PostcardOutcome =
        postcards.of(jobId) ?: throw ApiError.notFound("no outcome for the postcard $jobId yet")
}
