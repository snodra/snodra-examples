package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.saga.DeadlineHandler
import com.damoreira.snodra.messaging.saga.DeadlineManager
import com.damoreira.snodra.messaging.saga.EndSaga
import com.damoreira.snodra.messaging.saga.Saga
import com.damoreira.snodra.messaging.saga.SagaCommandFailed
import com.damoreira.snodra.messaging.saga.SagaCommands
import com.damoreira.snodra.messaging.saga.SagaEventHandler
import com.damoreira.snodra.messaging.saga.SagaLifecycle
import com.damoreira.snodra.messaging.saga.StartSaga
import java.time.Duration

/**
 * Gets the postcard of every greeting printed by the partner, whatever way the partner answers (contracts/partner.md).
 *
 * It starts on [GreetingDelivered] (the greeting's id is the job id), sends [PrintPostcard] to the partner adapter
 * ([PartnerAdapter]) and gives the partner 30 seconds. The answer arrives as [PostcardPrinted] by one of three ways, none of
 * which the saga knows: the webhook ([PartnerWebhookController]), the partner topic ([PartnerTranslator]), or a poll the saga
 * asks for (a name starting with `poll-` makes it send [PollPrintJob] every 2 seconds; the adapter publishes [PostcardPrinted]
 * when the job is done). Printed ends the saga, which cancels its deadlines. Otherwise it publishes [PostcardFailed] and ends:
 * when the timeout falls due (`TIMEOUT`), or when a command it sent failed for good ([SagaCommandFailed], for example
 * `UNKNOWN_OUTCOME` when the partner died in the middle of the call: nobody can tell whether the postcard was printed).
 */
@Saga(name = "examples.Postcard")
class PostcardSaga {
    var jobId: String? = null
    var name: String? = null
    var polls = 0

    @StartSaga
    @SagaEventHandler(associationProperty = "id", keyName = "jobId")
    fun on(e: GreetingDelivered, commands: SagaCommands, deadlines: DeadlineManager) {
        jobId = e.id
        name = e.name
        commands.send(PrintPostcard(e.id, e.name))
        deadlines.schedule(TIMEOUT, TIMEOUT_DEADLINE)
        if (e.name.startsWith(POLL_PREFIX)) deadlines.schedule(POLL_EVERY, POLL_DEADLINE)
    }

    @EndSaga
    @SagaEventHandler(associationProperty = "jobId")
    fun on(e: PostcardPrinted) = Unit

    @DeadlineHandler(POLL_DEADLINE)
    fun poll(commands: SagaCommands, deadlines: DeadlineManager) {
        commands.send(PollPrintJob(jobId!!, ++polls))
        deadlines.schedule(POLL_EVERY, POLL_DEADLINE)
    }

    @EndSaga
    @DeadlineHandler(TIMEOUT_DEADLINE)
    fun timeout(commands: SagaCommands) {
        commands.publish(PostcardFailed(jobId!!, name!!, "TIMEOUT"), key = name)
    }

    /** Delivered to this saga by its id: the saga needs no association for it. */
    @EndSaga
    @SagaEventHandler(associationProperty = "sagaId")
    fun on(e: SagaCommandFailed, commands: SagaCommands) {
        commands.publish(PostcardFailed(jobId!!, name!!, e.reason.name), key = name)
    }

    companion object {
        /** How long the partner has to print, from the saga's start. */
        val TIMEOUT: Duration = Duration.ofSeconds(30)

        /** How often a `poll-` job is polled. */
        val POLL_EVERY: Duration = Duration.ofSeconds(2)
        const val TIMEOUT_DEADLINE = "print-timeout"
        const val POLL_DEADLINE = "poll-partner"
        const val POLL_PREFIX = "poll-"
    }
}
