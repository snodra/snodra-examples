package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.EventBus
import com.damoreira.snodra.messaging.MessageContext
import com.damoreira.snodra.messaging.codec.JsonCodec
import com.damoreira.snodra.messaging.external.ExternalRecord
import com.damoreira.snodra.messaging.external.ExternalRecordTranslator
import com.damoreira.snodra.messaging.external.IdempotentHandler
import com.damoreira.snodra.messaging.external.TranslatedEvent
import com.damoreira.snodra.messaging.handler.CommandHandler
import org.springframework.stereotype.Component

/** What the partner tells the service when a job is printed, on the webhook and on the topic alike. */
data class PartnerNotification(val deliveryId: String, val jobId: String, val name: String)

/**
 * The edge of example-a towards the partner: the saga's commands, handled by command handlers made idempotent by
 * `@IdempotentHandler`, so a command the saga relay sends twice runs once. They are plain blocking methods: the external call
 * must not run inside a coroutine's thread hop or a Mongo transaction.
 */
@Component
class PartnerAdapter(private val partner: Partner, private val events: EventBus) {

    /** Submits the postcard; the command's `idempotency-key` (`<sagaId>:<seq>`) goes to the partner, which de-duplicates by it. */
    @CommandHandler
    @IdempotentHandler
    fun print(cmd: PrintPostcard, ctx: MessageContext) {
        val key = checkNotNull(ctx.headers["idempotency-key"]) { "PrintPostcard ${cmd.jobId} arrived without an idempotency-key header" }
        partner.submit(cmd.jobId, cmd.name, key)
    }

    /** Asks the partner about the job once per attempt number; publishes [PostcardPrinted] when it is done. */
    @CommandHandler
    @IdempotentHandler(key = "'poll:' + message.jobId + ':' + message.attempt")
    fun poll(cmd: PollPrintJob) {
        val job = partner.status(cmd.jobId) ?: return
        if (job.done) events.publishBlocking(PostcardPrinted(job.jobId, job.name), key = job.name)
    }
}

/**
 * Turns a record of the partner topic (`snodra.messaging.external.kafka.sources.partner`) into [PostcardPrinted]. The bean is
 * named like the source; the notification's `deliveryId` is the de-duplication key, the same the webhook uses, so one delivery
 * applies once whichever way it comes.
 */
@Component("partner")
class PartnerTranslator(private val codec: JsonCodec) : ExternalRecordTranslator {
    override fun translate(record: ExternalRecord): TranslatedEvent {
        val notification = codec.decode(record.payload, PartnerNotification::class)
        return TranslatedEvent(PostcardPrinted(notification.jobId, notification.name), dedupeKey = notification.deliveryId)
    }
}
