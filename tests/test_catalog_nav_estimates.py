"""A past catalog's lot list carries each lot's pre-sale model estimate, so the sales price filter
can fall back on it for unsold lots (crossr_core.sales.catalog_nav + crossr_api._attach_filter_prices)."""
from crossr_core import price_predictions, sales


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _FakeConn:
    def execute(self, sql, params=()):
        if "FROM sales_catalogs WHERE id" in sql:
            return _Rows([{"id": 7, "year": 2024, "title": "September Yearling Sale"}])
        lot = {"id": 1, "hip": "12", "name": "Lot 12", "sex": "C", "sex_letter": "C", "sire": "S", "dam": "D",
               "damsire": "DS", "color": "B", "consignor": "", "purchaser": "", "barn": "", "foaled_location": "KY",
               "birth_year": "2023", "price_raw": "RNA", "price_num": 0, "is_rna": 1, "is_out": 0, "is_fasig": 0,
               "year": 2024, "sale_title": "September Yearling Sale", "month_index": 9, "catalog_id": 7,
               "source_file": "sept_2024.csv"}
        return _Rows([lot])

    def close(self):
        pass


ESTIMATE = {"price": 120000.0, "low_80": 60000.0, "high_80": 240000.0, "sold": False}
FULL = dict(ESTIMATE, model="price_rolling_obs", note="Predicted before the sale.")


def test_catalog_lots_keep_the_model_estimate(monkeypatch):
    monkeypatch.setattr(sales, "connect", lambda: _FakeConn())
    monkeypatch.setattr(price_predictions, "for_lot", lambda source_file, hip: FULL)
    lots = sales.catalog_nav(7)["lots"]
    assert lots[0]["model_price"] == ESTIMATE


def test_unsold_lot_filters_on_the_estimate(monkeypatch):
    from crossr_api.app import _attach_filter_prices

    monkeypatch.setattr(sales, "connect", lambda: _FakeConn())
    monkeypatch.setattr(price_predictions, "for_lot", lambda source_file, hip: FULL)
    lots = _attach_filter_prices(sales.catalog_nav(7)["lots"], {})
    assert lots[0]["filter_price_source"] == "model_estimate"
    assert lots[0]["filter_price"] == 120000.0
    assert (lots[0]["filter_price_low"], lots[0]["filter_price_high"]) == (60000.0, 240000.0)
