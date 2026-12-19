"""The message types of the order story (contracts/messages.md, "The story"): the shipments example-d owns, the
shipment saga's private types, the nineteen story events every service consumes, and the shared query
``examples.OrderFacts``.

As in :mod:`example_d.messages`, the library writes the fields in camelCase on the wire (``shipment_id`` is
``shipmentId``). The nineteen events and ``examples.OrderFacts`` are declared by all five services, so they carry their
checked-in schemas as overrides (:func:`example_d.schemas.shared_type`); the shipments' commands and queries and the
saga's private types are example-d's own, declared by no other service, so the library generates their documents.
"""

from dataclasses import dataclass, field

import snodra

from example_d.schemas import shared_type

# --- The shipments, example-d's own ----------------------------------------------------------------------------------


@dataclass
class Shipment:
    """A shipment as example-d keeps it; one it does not know is written with status ``UNKNOWN``."""

    shipment_id: str
    order_id: str = ""
    customer: str = ""
    sku: str = ""
    quantity: int = 0
    status: str = "UNKNOWN"
    reason: str = ""
    paid: bool = False
    order_cancelled: bool = False


@dataclass
class ShipmentStatus:
    """The reply of the three shipment commands: the status after the command."""

    shipment_id: str
    status: str


@snodra.message_type("shipping.CreateShipment")
@dataclass
class CreateShipment:
    shipment_id: str
    order_id: str
    customer: str
    sku: str
    quantity: int


@snodra.message_type("shipping.CancelShipment")
@dataclass
class CancelShipment:
    shipment_id: str


@snodra.message_type("shipping.MarkDelivered")
@dataclass
class MarkDelivered:
    shipment_id: str


@snodra.message_type("shipping.GetShipment")
@dataclass
class GetShipment:
    shipment_id: str


@snodra.message_type("shipping.ListShipments")
@dataclass
class ListShipments:
    prefix: str = ""


@snodra.message_type("shipping.WatchShipment")
@dataclass
class WatchShipment:
    shipment_id: str


# --- The shipment saga's private types -------------------------------------------------------------------------------


@snodra.message_type("shipping.RequestLabel")
@dataclass
class RequestLabel:
    """Submits the carrier's job ``{jobId, name: customer}``; ``job_id`` is the shipment's id."""

    job_id: str
    customer: str


@snodra.message_type("shipping.PollCarrier")
@dataclass
class PollCarrier:
    """Asks the carrier about the job ``job_id``, poll number ``attempt`` (from 1)."""

    job_id: str
    attempt: int


@snodra.message_type("shipping.LabelReady")
@dataclass
class LabelReady:
    """The carrier's label of the shipment is ready; ``customer`` is the job's name."""

    shipment_id: str
    customer: str


# --- The nineteen story events, consumed in the default processor -----------------------------------------------------


@shared_type("orders.OrderPlaced")
@dataclass
class OrderPlaced:
    order_id: str
    customer: str
    sku: str
    quantity: int
    amount: int
    at: str


@shared_type("orders.OrderConfirmed")
@dataclass
class OrderConfirmed:
    order_id: str
    at: str


@shared_type("orders.OrderCancelled")
@dataclass
class OrderCancelled:
    order_id: str
    reason: str
    detail: str
    at: str


@shared_type("orders.OrderCompleted")
@dataclass
class OrderCompleted:
    order_id: str
    at: str


@shared_type("stock.StockReserved")
@dataclass
class StockReserved:
    order_id: str
    sku: str
    quantity: int
    level: int
    at: str


@shared_type("stock.StockReleased")
@dataclass
class StockReleased:
    order_id: str
    sku: str
    quantity: int
    level: int
    at: str


@shared_type("stock.StockRestocked")
@dataclass
class StockRestocked:
    sku: str
    quantity: int
    level: int
    at: str


@shared_type("stock.StockLow")
@dataclass
class StockLow:
    sku: str
    level: int
    restock_id: str
    at: str


@shared_type("payments.PaymentAuthorized")
@dataclass
class PaymentAuthorized:
    payment_id: str
    order_id: str
    amount: int
    at: str


@shared_type("payments.PaymentDeclined")
@dataclass
class PaymentDeclined:
    payment_id: str
    order_id: str
    reason: str
    at: str


@shared_type("payments.PaymentCaptured")
@dataclass
class PaymentCaptured:
    payment_id: str
    order_id: str
    amount: int
    at: str


@shared_type("payments.PaymentRefunded")
@dataclass
class PaymentRefunded:
    payment_id: str
    order_id: str
    amount: int
    at: str


@shared_type("shipping.ShipmentCreated")
@dataclass
class ShipmentCreated:
    shipment_id: str
    order_id: str
    customer: str
    at: str


@shared_type("shipping.ShipmentDispatched")
@dataclass
class ShipmentDispatched:
    shipment_id: str
    order_id: str
    at: str


@shared_type("shipping.ShipmentDelivered")
@dataclass
class ShipmentDelivered:
    shipment_id: str
    order_id: str
    at: str


@shared_type("shipping.ShipmentCancelled")
@dataclass
class ShipmentCancelled:
    shipment_id: str
    order_id: str
    reason: str
    at: str


@shared_type("billing.InvoiceIssued")
@dataclass
class InvoiceIssued:
    """Published by example-e's invoicing saga when the invoice of the order is issued, keyed by ``orderId``."""

    invoice_id: str
    order_id: str
    customer: str
    sku: str
    amount: int
    number: str
    at: str


@shared_type("billing.InvoiceVoided")
@dataclass
class InvoiceVoided:
    """Published by example-e while handling ``billing.VoidInvoice``, keyed by ``orderId``."""

    invoice_id: str
    order_id: str
    reason: str
    at: str


@shared_type("billing.CreditNoteIssued")
@dataclass
class CreditNoteIssued:
    """Published by example-e while handling ``billing.CreditInvoice``, keyed by ``orderId``."""

    credit_note_id: str
    invoice_id: str
    order_id: str
    amount: int
    reason: str
    at: str


STORY_EVENTS = (
    OrderPlaced,
    OrderConfirmed,
    OrderCancelled,
    OrderCompleted,
    StockReserved,
    StockReleased,
    StockRestocked,
    StockLow,
    PaymentAuthorized,
    PaymentDeclined,
    PaymentCaptured,
    PaymentRefunded,
    ShipmentCreated,
    ShipmentDispatched,
    ShipmentDelivered,
    ShipmentCancelled,
    InvoiceIssued,
    InvoiceVoided,
    CreditNoteIssued,
)
"""The nineteen story events, in the order of the contract's Types table."""

# --- The order facts, served by all five services --------------------------------------------------------------------


@shared_type("examples.OrderFacts", response=True)
@dataclass
class OrderFacts:
    order_id: str


@dataclass
class Fact:
    """A story event this instance published for an order: its wire name and its ``at``."""

    type: str
    at: str


@dataclass
class OrderFactsAnswer:
    service: str
    instance: str
    order_id: str
    status: str
    facts: list[Fact] = field(default_factory=list)
