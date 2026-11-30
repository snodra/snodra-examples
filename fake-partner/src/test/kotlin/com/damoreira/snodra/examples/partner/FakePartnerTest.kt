package com.damoreira.snodra.examples.partner

import java.time.Duration
import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

private const val HOOK = "http://example-b:8080/printer/webhook"

/** A clock the test moves and a scheduler that runs what was scheduled when the test says so. */
private class Fixture(val pollDelay: Duration = Duration.ofSeconds(5)) {
    var now: Instant = Instant.parse("2026-11-30T10:00:00Z")
    val webhooks = mutableListOf<Notification>()
    val topic = mutableListOf<Notification>()
    val webhookUrls = mutableListOf<String>()
    val topics = mutableListOf<String>()
    var crashes = 0
    private val scheduled = mutableListOf<() -> Unit>()

    val partner = FakePartner(
        clock = { now },
        notifier = object : Notifier {
            override fun webhook(n: Notification, url: String) { webhooks += n; webhookUrls += url }
            override fun topic(n: Notification, topic: String) { this@Fixture.topic += n; topics += topic }
        },
        later = { _, task -> scheduled += task },
        crash = { crashes++ },
        replyHosts = setOf("example-b"),
        pollDelay = pollDelay,
    )

    fun runScheduled() {
        val tasks = scheduled.toList()
        scheduled.clear()
        tasks.forEach { it() }
    }
}

class FakePartnerTest {
    @Test fun `a webhook job notifies the webhook, later, with the delivery id printed-jobId-key`() {
        val f = Fixture()

        f.partner.submit("k1", JobRequest("g1", "webhook-ada", replyWebhook = HOOK))
        assertTrue(f.webhooks.isEmpty(), "the partner takes a moment")
        f.runScheduled()

        assertEquals(listOf(Notification("printed-g1-k1", "g1", "webhook-ada")), f.webhooks)
        assertTrue(f.topic.isEmpty())
    }

    @Test fun `a job without a reply webhook is notified to nobody`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "webhook-ada"))
        f.partner.submit("k2", JobRequest("g2", "Ada"))
        f.runScheduled()

        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty(), "nothing is sent anywhere")
        f.now = f.now.plusSeconds(1)
        assertEquals("DONE", f.partner.status("g1")!!.status, "but the job is printed")
    }

    @Test fun `a topic job without a reply topic is notified to nobody`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "topic-ada", replyWebhook = "http://example-b:8080/printer/webhook"))
        f.runScheduled()

        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty(), "nothing is sent anywhere")
    }

    @Test fun `a webhook job reads DONE after the print delay`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "webhook-ada"))

        assertEquals(JobStatus("g1", "webhook-ada", "PENDING"), f.partner.status("g1"))
        f.now = f.now.plusSeconds(1)
        assertEquals(JobStatus("g1", "webhook-ada", "DONE"), f.partner.status("g1"))
    }

    @Test fun `an unprefixed and a topic job read DONE after the print delay`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "Ada"))
        f.partner.submit("k2", JobRequest("g2", "topic-ada"))

        assertEquals(listOf("PENDING", "PENDING"), listOf("g1", "g2").map { f.partner.status(it)!!.status })
        f.now = f.now.plusSeconds(1)
        assertEquals(listOf("DONE", "DONE"), listOf("g1", "g2").map { f.partner.status(it)!!.status })
    }

    @Test fun `a job's reply target is where its notification goes`() {
        val f = Fixture()
        val webhook = "http://example-b:8080/printer/webhook"
        f.partner.submit("k1", JobRequest("banner-webhook-1", "webhook-1", replyWebhook = webhook, replyTopic = "partner.example-b.events"))
        f.partner.submit("k2", JobRequest("banner-topic-1", "topic-1", replyWebhook = webhook, replyTopic = "partner.example-b.events"))
        f.runScheduled()

        assertEquals(listOf(Notification("printed-banner-webhook-1-k1", "banner-webhook-1", "webhook-1")), f.webhooks)
        assertEquals(listOf(webhook), f.webhookUrls)
        assertEquals(listOf(Notification("printed-banner-topic-1-k2", "banner-topic-1", "topic-1")), f.topic)
        assertEquals(listOf("partner.example-b.events"), f.topics)
    }

    @Test fun `a reply webhook on a host the partner does not serve is refused and nothing is sent anywhere`() {
        val f = Fixture()
        val refused = listOf(
            "http://169.254.169.254/latest/meta-data/", // not a customer
            "http://example-b.attacker.example/printer/webhook", // a longer name is another host
            "http://example-b@attacker.example/printer/webhook", // user info is not the host
            "file:///etc/passwd", // not HTTP
            "printer/webhook", // not absolute
        )
        refused.forEachIndexed { i, url ->
            val e = assertFailsWith<IllegalArgumentException>(url) { f.partner.submit("k$i", JobRequest("g$i", "webhook-$i", replyWebhook = url)) }
            assertTrue("reply webhook" in e.message!!, e.message)
        }
        f.runScheduled()

        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty())
        assertNull(f.partner.status("g0"), "a refused job is not accepted")
        assertEquals(false, f.partner.submit("k0", JobRequest("g0", "webhook-0")).duplicate, "nor is its key used up")
    }

    @Test fun `a name with no known prefix is a webhook job`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "Ada", replyWebhook = HOOK))
        f.runScheduled()

        assertEquals(1, f.webhooks.size)
    }

    @Test fun `the prefix is matched case-sensitively`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "TOPIC-ada", replyWebhook = HOOK))
        f.runScheduled()

        assertEquals(1, f.webhooks.size, "an upper-case prefix is no prefix: a webhook job")
        assertTrue(f.topic.isEmpty())
    }

    @Test fun `a topic job produces to the topic`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "topic-ada", replyTopic = "t"))
        f.runScheduled()

        assertEquals(listOf(Notification("printed-g1-k1", "g1", "topic-ada")), f.topic)
        assertTrue(f.webhooks.isEmpty())
    }

    @Test fun `a poll job tells nobody and is pending until the poll delay has passed`() {
        val f = Fixture(pollDelay = Duration.ofSeconds(5))
        f.partner.submit("k1", JobRequest("g1", "poll-ada"))
        f.runScheduled()

        assertEquals(JobStatus("g1", "poll-ada", "PENDING"), f.partner.status("g1"))
        f.now = f.now.plusSeconds(1)
        assertEquals("PENDING", f.partner.status("g1")!!.status, "the print delay does not finish a poll job")
        f.now = f.now.plusMillis(3900)
        assertEquals("PENDING", f.partner.status("g1")!!.status)
        f.now = f.now.plusMillis(100)
        assertEquals(JobStatus("g1", "poll-ada", "DONE"), f.partner.status("g1"))
        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty())
    }

    @Test fun `a silent job never reads DONE`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "silent-ada"))
        f.runScheduled()
        f.now = f.now.plusSeconds(60)

        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty())
        assertEquals("PENDING", f.partner.status("g1")!!.status)
        assertEquals(0, f.crashes)
    }

    @Test fun `a crash job takes the process down before replying`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "crash-ada"))

        assertEquals(1, f.crashes)
        f.runScheduled()
        assertTrue(f.webhooks.isEmpty() && f.topic.isEmpty())
        f.now = f.now.plusSeconds(60)
        assertEquals("PENDING", f.partner.status("g1")!!.status)
    }

    @Test fun `the same idempotency key twice prints once`() {
        val f = Fixture()
        val first = f.partner.submit("k1", JobRequest("g1", "webhook-ada", replyWebhook = HOOK))
        val second = f.partner.submit("k1", JobRequest("g1", "webhook-ada", replyWebhook = HOOK))
        f.runScheduled()

        assertEquals(false, first.duplicate)
        assertEquals(true, second.duplicate)
        assertEquals(1, f.webhooks.size)
    }

    @Test fun `a new key for the same job id prints again, with a delivery id of its own`() {
        val f = Fixture()
        f.partner.submit("k1", JobRequest("g1", "webhook-ada", replyWebhook = HOOK))
        f.partner.submit("k2", JobRequest("g1", "webhook-ada", replyWebhook = HOOK))
        f.runScheduled()

        assertEquals(listOf("printed-g1-k1", "printed-g1-k2"), f.webhooks.map { it.deliveryId })
    }

    @Test fun `an unknown job has no status`() {
        assertNull(Fixture().partner.status("nope"))
    }
}

class WebhookSignatureTest {
    @Test fun `the signature is the HMAC-SHA256 of the body keyed by the secret, as sha256 prefixed hex`() {
        assertEquals(
            "sha256=9f69fed2d08d376e0365531041e58607a2b2120e6509f22664dbe31be53defc1",
            sign("test-secret", """{"deliveryId":"printed-g1"}""".toByteArray()),
        )
    }
}
