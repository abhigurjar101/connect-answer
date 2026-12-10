"""X12 005010 written and read in-house (the `EdiTranslator` port): 837P, 837I and 276 out;
999, 277, 277CA, 835 and 834 in. Built from the public implementation guides' structure."""

from connect.integrations.x12.translator import X12Translator

__all__ = ["X12Translator"]
