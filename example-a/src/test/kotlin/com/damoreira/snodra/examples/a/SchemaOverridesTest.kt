package com.damoreira.snodra.examples.a

import com.damoreira.snodra.messaging.codec.MessageContracts
import com.damoreira.snodra.messaging.codec.MessageTypeResolver
import com.damoreira.snodra.messaging.codec.SchemaGenerator
import java.io.File
import kotlin.reflect.KClass
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Every type example-a declares and another service declares too uses the checked-in schema of contracts/schemas/ as its
 * override, byte for byte (contracts/messages.md, "Which types have schema files"); its own types are generated.
 */
class SchemaOverridesTest {
    private val resolver = MessageTypeResolver("examples")
    private val loader = SchemaOverridesTest::class.java.classLoader
    private val contracts = MessageContracts(resolver, SchemaGenerator(resolver), loader)
    private val checkedIn = File(System.getProperty("contracts.schemas"))

    private val sharedEvents = listOf(
        GreetingDelivered::class, TextShouted::class, TextReversed::class, DiceRolled::class, CoinFlipped::class,
        PalindromeChecked::class, AuditNote::class,
        OrderPlaced::class, OrderConfirmed::class, OrderCancelled::class, OrderCompleted::class,
        StockReserved::class, StockReleased::class, StockRestocked::class, StockLow::class,
        PaymentAuthorized::class, PaymentDeclined::class, PaymentCaptured::class, PaymentRefunded::class,
        ShipmentCreated::class, ShipmentDispatched::class, ShipmentDelivered::class, ShipmentCancelled::class,
        InvoiceIssued::class, InvoiceVoided::class, CreditNoteIssued::class,
    )
    private val sharedQueries = listOf(Inventory::class, Rows::class, WatchCounter::class, OpenSubscriptions::class, OrderFacts::class)
    private val ownTypes = listOf(
        SendGreeting::class, CountGreetings::class, PrintPostcard::class, PollPrintJob::class,
        PostcardPrinted::class, PostcardFailed::class,
        PlaceOrder::class, CancelOrder::class, ConfirmOrder::class, CompleteOrder::class,
        GetOrder::class, ListOrders::class, WatchOrder::class,
    )

    private fun file(name: String): String = File(checkedIn, name).readText()

    private fun assertOverride(document: MessageContracts.Document, file: String) {
        assertTrue(document.override, "$file is not used as an override")
        assertEquals(file(file), document.schema, file)
    }

    @Test
    fun `the shared events and queries declare the checked-in schemas`() {
        val used = mutableSetOf<String>()
        for (klass in sharedEvents + sharedQueries) {
            val type = resolver.typeNameOf(klass)
            assertOverride(contracts.payload(klass), "$type.json").also { used += "$type.json" }
            if (klass in sharedQueries) assertOverride(contracts.response(klass), "$type.response.json").also { used += "$type.response.json" }
        }
        assertEquals(checkedIn.list()!!.toSet(), used, "every checked-in schema is declared, and the other way round")
    }

    @Test
    fun `the copies on the classpath equal the checked-in files`() {
        for (name in checkedIn.list()!!) {
            val resource = if (name.endsWith(".response.json")) name.removeSuffix(".response.json") + ".Response.v1.schema.json"
            else name.removeSuffix(".json") + ".v1.schema.json"
            val copy = loader.getResourceAsStream("snodra/schemas/$resource")?.use { it.readBytes() }
            assertContentEquals(File(checkedIn, name).readBytes(), copy, resource)
        }
    }

    @Test
    fun `the service's own types are generated`() {
        for (klass: KClass<*> in ownTypes) assertFalse(contracts.payload(klass).override, "${resolver.typeNameOf(klass)} is an override")
    }
}
