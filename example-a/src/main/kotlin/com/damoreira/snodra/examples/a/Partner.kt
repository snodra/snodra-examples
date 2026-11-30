package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.external.ExternalCallUnknownOutcomeException
import com.damoreira.snodra.messaging.external.RetryableExternalException
import org.springframework.context.annotation.Bean
import org.springframework.context.annotation.Configuration
import org.springframework.http.client.JdkClientHttpRequestFactory
import org.springframework.web.client.HttpClientErrorException
import org.springframework.web.client.HttpServerErrorException
import org.springframework.web.client.ResourceAccessException
import org.springframework.web.client.RestClient
import java.net.ConnectException
import java.net.UnknownHostException
import java.net.http.HttpClient
import java.net.http.HttpConnectTimeoutException
import java.time.Duration

/** A job as the partner reports it: [done] once the postcard is printed. */
data class PartnerJob(val jobId: String, val name: String, val done: Boolean)

/** The partner, a printer, as the adapter sees it (contracts/partner.md, "The partner's API"). */
interface Partner {
    /** Submits the job under [idempotencyKey]: the partner prints once per key however often it is asked. */
    fun submit(jobId: String, name: String, idempotencyKey: String)

    /** The partner's view of the job, null when it does not know it. */
    fun status(jobId: String): PartnerJob?
}

/**
 * The partner over HTTP (`POST /jobs`, `GET /jobs/{jobId}`), classifying what goes wrong as contracts/partner.md ("The saga's
 * side") says: a connection never made (refused, connect timeout, unknown host), a 5xx or a 429 are
 * [RetryableExternalException] (the saga relay backs off and calls again); another 4xx is permanent; a connection that broke
 * **after** a submit went out leaves the outcome unknown ([ExternalCallUnknownOutcomeException]: nobody calls again by itself
 * and the saga is told `UNKNOWN_OUTCOME`). A read can always be repeated, so a failed [status] is retryable; a 404 is null.
 *
 * Every job names the service's own webhook ([replyWebhook]) and reply topic ([replyTopic]), where the partner answers.
 */
class HttpPartner(private val http: RestClient, private val replyWebhook: String, private val replyTopic: String) : Partner {
    override fun submit(jobId: String, name: String, idempotencyKey: String) {
        val job = mapOf("jobId" to jobId, "name" to name, "replyWebhook" to replyWebhook, "replyTopic" to replyTopic)
        try {
            http.post().uri("/jobs").header("Idempotency-Key", idempotencyKey).body(job).retrieve().toBodilessEntity()
        } catch (e: HttpServerErrorException) {
            throw RetryableExternalException("The partner failed with ${e.statusCode.value()} submitting $jobId", e)
        } catch (e: HttpClientErrorException) {
            if (e.statusCode.value() == TOO_MANY_REQUESTS) throw RetryableExternalException("The partner is rate limiting (429) submitting $jobId", e)
            throw IllegalStateException("The partner refused job $jobId with ${e.statusCode.value()}", e)
        } catch (e: ResourceAccessException) {
            if (neverSent(e)) throw RetryableExternalException("The partner could not be reached submitting $jobId: ${e.message}", e)
            throw ExternalCallUnknownOutcomeException("The connection to the partner broke after job $jobId was sent (${e.message}): it may or may not print")
        }
    }

    override fun status(jobId: String): PartnerJob? = try {
        http.get().uri("/jobs/{jobId}", jobId).retrieve().body(JobStatus::class.java)?.let { PartnerJob(it.jobId, it.name, it.status == "DONE") }
    } catch (e: HttpClientErrorException) {
        when (e.statusCode.value()) {
            NOT_FOUND -> null
            TOO_MANY_REQUESTS -> throw RetryableExternalException("The partner is rate limiting (429) polling $jobId", e)
            else -> throw IllegalStateException("The partner refused polling job $jobId with ${e.statusCode.value()}", e)
        }
    } catch (e: HttpServerErrorException) {
        throw RetryableExternalException("The partner failed with ${e.statusCode.value()} polling $jobId", e)
    } catch (e: ResourceAccessException) {
        throw RetryableExternalException("The partner could not be read polling $jobId: ${e.message}", e)
    }

    private fun neverSent(e: ResourceAccessException) = generateSequence<Throwable>(e) { it.cause?.takeIf { c -> c !== it } }
        .any { it is ConnectException || it is HttpConnectTimeoutException || it is UnknownHostException }

    private data class JobStatus(val jobId: String, val name: String, val status: String)

    private companion object {
        const val TOO_MANY_REQUESTS = 429
        const val NOT_FOUND = 404
    }
}

/**
 * The partner client: HTTP/1.1, 3 seconds to connect and 5 to read, so a dead partner is noticed in seconds. The bean is not
 * named `partner`: that name is the translator of the external source of the same name ([PartnerTranslator]).
 */
@Configuration(proxyBeanMethods = false)
class PartnerConfiguration {
    @Bean
    fun partnerClient(settings: Settings): Partner {
        val client = HttpClient.newBuilder().version(HttpClient.Version.HTTP_1_1).connectTimeout(Duration.ofSeconds(3)).build()
        val factory = JdkClientHttpRequestFactory(client).apply { setReadTimeout(Duration.ofSeconds(5)) }
        val http = RestClient.builder().baseUrl(settings.partner.url).requestFactory(factory).build()
        return HttpPartner(http, settings.partner.replyWebhook, settings.partner.topic)
    }
}
