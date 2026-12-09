from fama_poc.catalog import Catalog
from fama_poc.config import ROOT
from fama_poc.search import HybridSearch

CAT = Catalog.load(ROOT / "data" / "catalog.json")
S = HybridSearch(CAT)


def top(q):
    hits = S.search(q, 3)
    return CAT.get(hits[0].sku).name if hits else None


def test_synonym_and_plural_resolution():
    assert top("thermos bottles") == "Insulated Steel Bottle 20oz"
    assert top("tote bags") in {"Cotton Canvas Tote Bag", "Non-Woven Grocery Tote"}
    assert top("kids t-shirts") == "Youth Cotton T-Shirt"
    assert top("umbrellas") == "Compact Umbrella"


def test_unknown_products_have_no_lexical_match():
    hits = S.search("spaceship", 3)
    assert not hits or all(h.lexical_rank is None for h in hits)


def test_search_is_deterministic():
    assert S.search("pens", 3) == S.search("pens", 3)
