"""Settings for every test run, read before any test builds `Settings`.

Some public sources are on by default in the app (switched on by the owner, 1 December
2026): CMS's Order and Referring data, the NPPES registry, CMS's HCPCS file and CMS's
Current LCDs file. Tests must
never call outside services, so they are switched off here with "off" (settings ignore an
empty environment value); a test that needs one gives it a stand-in
(`httpx.MockTransport`) or sets the value itself.
"""

import os

for _name in (
    "CONNECT_INTAKE_PECOS_ORDER_REFERRING_SOURCE",
    "CONNECT_INTAKE_NPPES_URL",
    "CONNECT_REFERENCE_HCPCS_DOWNLOAD_URL",
    "CONNECT_INTAKE_LCD_DOWNLOAD_URL",
    # Off by default; listed so a developer's own setting never reaches a test.
    "CONNECT_REFERENCE_ICD10_DOWNLOAD_URL",
    "CONNECT_DIRECTORY_OIG_LEIE_SOURCE",
):
    os.environ[_name] = "off"
