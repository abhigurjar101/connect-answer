"""Documents: a record for any file a client keeps, with its kind, the record it belongs to,
its page versions and its links to more records.

New in wave 1, step 7. The bytes stay in the object store; the record keeps where, how
large and a SHA-256. A document is never deleted, only deactivated, and every download
names the organization. Any module or AI employee reaches documents through a port its
host wires to `DocumentService`; Intake's faxes are work items that point at their
documents.
"""
