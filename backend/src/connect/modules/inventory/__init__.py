"""Inventory: items, locations, stock, serial units, lots, and every change of stock.

New in wave 3, step 2. An item is what a client stocks (serialized, lot-tracked, with a
reorder point); a location is a warehouse, a vehicle or a branch shelf. Every change of
stock is a movement, written with the quantities it changes in one transaction; the
database refuses stock below zero, allocated above on hand, a serial unit in two places,
and any change to a movement. Orders hold, give back and consume stock for their items
through a port of their own; inventory imports no other module.
"""
