package com.damoreira.snodra.examples.partner

import org.slf4j.LoggerFactory
import java.net.URI
import java.time.Duration
import java.time.Instant
import java.util.concurrent.ConcurrentHashMap
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * A print job as the customer submits it. [replyWebhook] and [replyTopic] say where this customer wants its
 * notification; a customer that sends none (it polls) is notified at nothing.
 */
data class JobRequest(val jobId: String, val name: String, val replyWebhook: String? = null, val replyTopic: String? = null)

/** The answer to a submit; [duplicate] when the idempotency key was already seen (nothing printed again). */
data class SubmitResult(val jobId: String, val status: String, val duplicate: Boolean)

/** A job as [FakePartner.status] reports it: `PENDING`, then `DONE`. */
data class JobStatus(val jobId: String, val name: String, val status: String)

/**
 * What the partner tells its customer when a job is printed (webhook body and topic record alike). [deliveryId] is
 * `printed-<jobId>-<idempotency key>`: one per print, so a job id printed again (a new key) is a new delivery, while every
 * repeat of one notification carries the same id.
 */
data class Notification(val deliveryId: String, val jobId: String, val name: String)

/** How the partner reaches its customer: a signed webhook call to [url], or a record on [topic]. */
interface Notifier {
    fun webhook(n: Notification, url: String)
    fun topic(n: Notification, topic: String)
}

/**
 * A fake printer, the sandbox's external partner. What a job does depends on the prefix of its name
 * (`contracts/partner.md`):
 *
 * - `webhook-*` (and any name with no known prefix): a moment after accepting it ([printDelay]), posts the notification
 *   to the job's `replyWebhook`; a job with none is notified to nobody;
 * - `topic-*`: produces the notification to the job's `replyTopic`; a job with none is notified to nobody;
 * - `poll-*`: tells nobody, and is printed [pollDelay] after it was accepted;
 * - `silent-*`: accepts and never answers (the customer's timeout path), never printed;
 * - `crash-*`: accepts, then takes the process down before replying (the customer's unknown-outcome path; the sandbox
 *   restarts it).
 *
 * `GET /jobs/{id}` ([status]) reads `PENDING`, then `DONE` once the job is printed: after [pollDelay] for `poll-*`,
 * never for `silent-*` and `crash-*`, after [printDelay] for every other name, whatever reply target the job named.
 *
 * A job submitted twice under the same idempotency key is accepted twice and printed once, as a real partner that
 * de-duplicates by the key it is given; a job id submitted again under a new key is printed again, with a delivery id of
 * its own. A job's `replyWebhook` must be an absolute `http(s)` URL on one of [replyHosts]
 * (the customers the partner serves): any other is refused before anything is accepted, so a caller cannot make the
 * partner post its signed notifications to an address of its choosing. [later] runs a task after a delay (the printing
 * time); the other collaborators are seams for the tests.
 */
class FakePartner(
    private val clock: () -> Instant,
    private val notifier: Notifier,
    private val later: (Duration, () -> Unit) -> Unit,
    private val crash: () -> Unit,
    private val replyHosts: Set<String>,
    private val pollDelay: Duration = Duration.ofSeconds(5),
    private val printDelay: Duration = Duration.ofSeconds(1),
) {
    private val log = LoggerFactory.getLogger(FakePartner::class.java)
    private val seen = ConcurrentHashMap.newKeySet<String>()
    private val jobs = ConcurrentHashMap<String, Accepted>()

    private class Accepted(val name: String, val at: Instant)

    /** @throws IllegalArgumentException when the job's reply webhook is not an `http(s)` URL on one of the [replyHosts] */
    fun submit(idempotencyKey: String, job: JobRequest): SubmitResult {
        job.replyWebhook?.let(::checkReplyWebhook)
        if (!seen.add(idempotencyKey)) {
            log.info("Partner: job {} under key {} already accepted, not printing again", job.jobId, idempotencyKey)
            return SubmitResult(job.jobId, "ACCEPTED", duplicate = true)
        }
        jobs.putIfAbsent(job.jobId, Accepted(job.name, clock()))
        val notification = Notification("printed-${job.jobId}-$idempotencyKey", job.jobId, job.name)
        when {
            job.name.startsWith("silent-") -> log.info("Partner: job {} accepted, going silent", job.jobId)
            job.name.startsWith("poll-") -> log.info("Partner: job {} accepted, done in {}", job.jobId, pollDelay)
            job.name.startsWith("crash-") -> {
                log.warn("Partner: job {} accepted, crashing before the reply", job.jobId)
                crash()
            }
            job.name.startsWith("topic-") -> job.replyTopic?.let { topic -> later(printDelay) { notifier.topic(notification, topic) } }
            else -> job.replyWebhook?.let { url -> later(printDelay) { notifier.webhook(notification, url) } }
        }
        return SubmitResult(job.jobId, "ACCEPTED", duplicate = false)
    }

    private fun checkReplyWebhook(url: String) {
        val uri = runCatching { URI(url) }.getOrNull()
        require(uri != null && uri.isAbsolute && uri.scheme.lowercase() in setOf("http", "https") && uri.host in replyHosts) {
            "the reply webhook must be an http(s) URL on one of the partner's customers ${replyHosts.sorted()}, was $url"
        }
    }

    fun status(jobId: String): JobStatus? {
        val job = jobs[jobId] ?: return null
        val delay = when {
            job.name.startsWith("silent-") || job.name.startsWith("crash-") -> null
            job.name.startsWith("poll-") -> pollDelay
            else -> printDelay
        }
        val done = delay != null && !clock().isBefore(job.at.plus(delay))
        return JobStatus(jobId, job.name, if (done) "DONE" else "PENDING")
    }
}

/** `sha256=<hex>`: the HMAC-SHA256 of [body] keyed by [secret], as the customer's `X-Snodra-Signature` check wants it. */
fun sign(secret: String, body: ByteArray): String {
    val mac = Mac.getInstance("HmacSHA256")
    mac.init(SecretKeySpec(secret.toByteArray(), "HmacSHA256"))
    return "sha256=" + mac.doFinal(body).joinToString("") { "%02x".format(it) }
}
