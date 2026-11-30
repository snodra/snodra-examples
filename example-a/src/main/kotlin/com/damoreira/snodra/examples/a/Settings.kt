package com.damoreira.snodra.examples.a

import org.springframework.boot.context.properties.ConfigurationProperties

/**
 * The service's own settings (`examples.*` in application.yaml, from the environment variables named there):
 *
 * - [service]: the service's name, `snodra.messaging.service-name` (`example-a`);
 * - [instance]: this instance's host name, the container's `HOSTNAME`, `local` when there is none;
 * - [neighbour]: the next service in the ring, `EXAMPLES_NEIGHBOUR` (`example-b`), one of the [RING] table;
 * - [partner]: where `fake-partner` is and how it answers (contracts/partner.md, "Settings of the services").
 */
@ConfigurationProperties("examples")
data class Settings(
    val service: String,
    val instance: String,
    val neighbour: String,
    val partner: PartnerSettings,
) {
    init {
        require(neighbour in RING) { "EXAMPLES_NEIGHBOUR: '$neighbour' is not one of ${RING.keys}" }
    }
}

/**
 * The partner settings: [url] (`PARTNER_URL`), the shared webhook secret [webhookSecret] (`PARTNER_WEBHOOK_SECRET`, a dev-only
 * value), the service's own webhook as the partner reaches it [replyWebhook] (`PARTNER_REPLY_WEBHOOK`) and its reply topic
 * [topic] (`PARTNER_TOPIC`), both sent with every job.
 */
data class PartnerSettings(
    val url: String,
    val webhookSecret: String,
    val replyWebhook: String,
    val topic: String,
)
