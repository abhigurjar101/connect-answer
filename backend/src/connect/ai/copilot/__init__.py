"""The in-app copilot: a person asks about their organization's own records.

It runs through the product AI runtime: a language model in our own subscription, offered
only read-only tools, each checked against the asking person's permissions. Every answer
cites the records it came from; an answer that cites nothing is replaced by "I could not
find that in your records". It never changes a record.
"""
