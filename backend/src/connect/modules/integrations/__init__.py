"""Integrations: records exchanged with an outside system (a health system, a partner
portal, a lab).

New in wave 7, step 1. A connection is one outside system, reached through the
`PartnerFeed` integration port (a local fake only), or for HL7 version 2 feeds through the
`Hl7Transport` port: HL7 is read and written by the module's own pure-Python encoding
(`domain/hl7.py`), acknowledged, and its results kept per patient. A message in is kept
once per connection and external id, mapped by a versioned field map and applied only
through the owner modules' services (contacts, orders, documents, coverage, scheduling),
reached through ports the host wires; a person is matched only by exact, agreed
identifiers, and anything unclear becomes a "Needs you" item. A message out is queued when
an event happens (an order's status change for a connection that sent the order in; on an
HL7 feed a patient, a booking, a result or an order's charges) and sent by a job with tries
and the outside system's answer. It is never gated by organization type, imports no other
module, and no module imports it.
"""
