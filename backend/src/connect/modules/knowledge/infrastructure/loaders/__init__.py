"""The dataset parsers, by the loader name the catalogue gives each source."""

from __future__ import annotations

from connect.modules.knowledge.application.ports import DatasetParser
from connect.modules.knowledge.infrastructure.loaders.cms_coverage import (
    ArticleParser,
    LcdParser,
    NcdParser,
)
from connect.modules.knowledge.infrastructure.loaders.dmepos import DmeposFeeParser
from connect.modules.knowledge.infrastructure.loaders.lists import (
    CompetitiveBiddingParser,
    GudidParser,
    LeieParser,
    PdacParser,
    RecallParser,
    RequiredListParser,
)

PARSERS: dict[str, DatasetParser] = {
    "cms_lcd": LcdParser(),
    "cms_ncd": NcdParser(),
    "cms_articles": ArticleParser(),
    "cms_required_list": RequiredListParser(),
    "oig_leie": LeieParser(),
    "dmepos_cbp": CompetitiveBiddingParser(),
    "fda_gudid": GudidParser(),
    "fda_recalls": RecallParser(),
    "pdac_dmecs": PdacParser(),
    "cms_dmepos": DmeposFeeParser(),
}
