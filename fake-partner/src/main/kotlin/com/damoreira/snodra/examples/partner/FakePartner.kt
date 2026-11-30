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
 * notification (example-a and example-b always send both); without them the partner answers its configured customer.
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

/** How the partner reaches its customer: a signed webhook call to [url], or a record on [topic]; null means the configured default. */
interface Notifier {
    fun webhook(n: Notification, url: String?)
    fun topic(n: Notification, topic: String?)
}

/**
 * A fake printer, the sandbox's external partner. What a job does depends on the prefix of its name
 * (`contracts/partner.md`):
 *
 * - `webhook-*` (and any name with no known prefix): a moment after accepting it, posts the notification to the
 *   customer's webhook (the job's `replyWebhook`, else the configured one);
 * - `topic-*`: produces the notification to the job's `replyTopic`, else the configured topic;
 * - `poll-*`: tells nobody; `GET /jobs/{id}` is `PENDING` for [pollDelay] after the job was accepted, then `DONE`;
 * - `silent-*`: accepts and never answers (the customer's timeout path);
 * - `crash-*`: accepts, then takes the process down before replying (the customer's unknown-outcome path; the sandbox
 *   restarts it).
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
            job.name.startsWith("topic-") -> later(printDelay) { notifier.topic(notification, job.replyTopic) }
            else -> later(printDelay) { notifier.webhook(notification, job.replyWebhook) }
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
        val done = job.name.startsWith("poll-") && !clock().isBefore(job.at.plus(pollDelay))
        return JobStatus(jobId, job.name, if (done) "DONE" else "PENDING")
    }
}

/** `sha256=<hex>`: the HMAC-SHA256 of [body] keyed by [secret], as the customer's `X-Snodra-Signature` check wants it. */
fun sign(secret: String, body: ByteArray): String {
    val mac = Mac.getInstance("HmacSHA256")
    mac.init(SecretKeySpec(secret.toByteArray(), "HmacSHA256"))
    return "sha256=" + mac.doFinal(body).joinToString("") { "%02x".format(it) }
}
