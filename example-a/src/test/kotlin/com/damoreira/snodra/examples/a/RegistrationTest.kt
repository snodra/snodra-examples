package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.HubRegistrationRejectedException
import com.damoreira.snodra.messaging.HubUnavailableException
import java.time.Duration
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class RegistrationTest {
    private fun registration(probe: suspend (Duration) -> Boolean) = Registration(probe)

    @Test
    fun `a registration not confirmed yet leaves the rejection null and does not throw`() {
        val registration = registration { false } // awaitRegistered at its timeout
        try {
            registration.check()
            assertNull(registration.rejection)
        } finally {
            registration.stop()
        }
    }

    @Test
    fun `any other failure of the check leaves the rejection as it was and does not throw`() {
        var fail: Exception = HubRegistrationRejectedException("hub hub:7000 rejected the registration: FAILED_PRECONDITION")
        val registration = registration { throw fail }
        try {
            registration.check()
            fail = HubUnavailableException("no hub")
            registration.check()
            fail = IllegalStateException("anything")
            assertEquals("hub hub:7000 rejected the registration: FAILED_PRECONDITION", registration.rejection)
        } finally {
            registration.stop()
        }
    }

    @Test
    fun `a refusal is recorded and kept after the hub accepts`() {
        var rejected = true
        val registration = registration { if (rejected) throw HubRegistrationRejectedException("refused") else true }
        try {
            registration.check()
            rejected = false
            assertEquals("refused", registration.rejection)
        } finally {
            registration.stop()
        }
    }
}
