"""The data loader: loads a client's records from a load folder into the platform.

New in wave 7, step 2. A staff tool, run by `connect-load` (`hosts/load/main.py`), never on
a host's start. A load folder holds a manifest and one CSV file per kind in a neutral,
documented format (`domain/format.py`). A run validates (writing nothing to the
organization's records), loads or reconciles, with counts per kind and a problem list
that keeps no values. Every record goes in through its owner module's own service, wired
in `composition/loader/wiring.py`; loading again changes nothing that is unchanged and never a
record someone changed since. It imports no other module, and no module imports it.
"""
