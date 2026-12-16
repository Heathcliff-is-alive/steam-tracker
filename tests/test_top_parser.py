from app.core.steam_api import header_image_rank, parse_top_snapshot_html

TOP_RESULTS_HTML = """
<a class="search_result_row" data-ds-appid="570" href="/app/570/">
  <div class="search_capsule">
    <img src="https://cdn.example/570/capsule_231x87.jpg"/>
  </div>
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">Dota 2</span></div>
    <div class="search_released responsive_secondrow">9 Jul, 2013</div>
    <div class="search_reviewscore responsive_secondrow">
      <span class="search_review_summary positive"
            data-tooltip-html="Very Positive&lt;br&gt;87% of the 844,783 user reviews for this game are positive."></span>
    </div>
    <div class="search_price_discount_combined responsive_secondrow" data-price-final="0">
      <div class="discount_block no_discount search_discount_block">
        <div class="discount_prices"><div class="discount_final_price free">Free</div></div>
      </div>
    </div>
  </div>
</a>

<a class="search_result_row" data-ds-appid="227300" href="/app/227300/">
  <div class="search_capsule">
    <img src="https://cdn.example/227300/capsule_231x87.jpg"/>
  </div>
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">Euro Truck Simulator 2</span></div>
    <div class="search_released responsive_secondrow">12 Oct, 2012</div>
    <div class="search_reviewscore responsive_secondrow">
      <span class="search_review_summary positive"
            data-tooltip-html="Overwhelmingly Positive&lt;br&gt;97% of the 148,165 user reviews for this game are positive."></span>
    </div>
    <div class="search_price_discount_combined responsive_secondrow" data-price-final="31700">
      <div class="discount_block search_discount_block" data-discount="75" data-price-final="31700">
        <div class="discount_pct">-75%</div>
        <div class="discount_prices">
          <div class="discount_original_price">1269 руб.</div>
          <div class="discount_final_price">317 руб.</div>
        </div>
      </div>
    </div>
  </div>
</a>

<a class="search_result_row" data-ds-appid="999001" href="/app/999001/">
  <div class="search_capsule"><img src="https://cdn.example/999001/capsule_231x87.jpg"/></div>
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">Coming Soon Game</span></div>
    <div class="search_released responsive_secondrow">Coming soon</div>
  </div>
</a>

<a class="search_result_row" data-ds-appid="730" href="/app/730/">
  <div class="search_capsule"><img src="https://cdn.example/730/capsule_231x87.jpg"/></div>
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">Counter-Strike 2</span></div>
    <div class="search_released responsive_secondrow">21 Aug, 2012</div>
    <div class="search_reviewscore responsive_secondrow">
      <span class="search_review_summary positive"
            data-tooltip-html="Very Positive&lt;br&gt;85% of the 2,653,115 user reviews for this game are positive."></span>
    </div>
    <div class="search_price_discount_combined responsive_secondrow" data-price-final="127500">
      <div class="discount_block no_discount search_discount_block">
        <div class="discount_prices"><div class="discount_final_price free">Free</div></div>
      </div>
    </div>
  </div>
</a>

<a class="search_result_row" data-ds-appid="999002" href="/app/999002/">
  <div class="search_capsule"><img src="https://cdn.example/999002/capsule_231x87.jpg"/></div>
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">Region Locked</span></div>
    <div class="search_released responsive_secondrow">2025</div>
    <div class="search_price_discount_combined responsive_secondrow">
      <div class="discount_final_price">Not available in your region</div>
    </div>
  </div>
</a>

<a class="search_result_row" href="/app/unknown/">
  <div class="responsive_search_name_combined">
    <div class="search_name ellipsis"><span class="title">No Appid</span></div>
  </div>
</a>
"""


def test_parse_top_snapshot_html():
    games = parse_top_snapshot_html(TOP_RESULTS_HTML)

    assert [game["appid"] for game in games] == [570, 227300, 999001, 730, 999002]

    free = games[0]
    assert free["name"] == "Dota 2"
    assert free["header_image"] == "https://cdn.example/570/capsule_231x87.jpg"
    assert free["final_price"] == 0
    assert free["initial_price"] == 0
    assert free["discount_percent"] == 0
    assert free["status"] == "free"
    assert free["release_year"] == 2013
    assert free["review_score_desc"] == "Very Positive"
    assert free["total_positive"] == 734961
    assert free["total_negative"] == 109822

    discounted = games[1]
    assert discounted["final_price"] == 31700
    assert discounted["initial_price"] == 126800
    assert discounted["discount_percent"] == 75
    assert discounted["status"] == "priced"
    assert discounted["release_year"] == 2012
    assert discounted["review_score_desc"] == "Overwhelmingly Positive"
    assert discounted["total_positive"] == 143720
    assert discounted["total_negative"] == 4445

    coming_soon = games[2]
    assert coming_soon["final_price"] == -2
    assert coming_soon["initial_price"] == 0
    assert coming_soon["discount_percent"] == 0
    assert coming_soon["status"] == "coming_soon"
    assert coming_soon["release_year"] is None
    assert coming_soon["review_score_desc"] is None

    # Free-to-play с ненулевым data-price-final: текст «Free» важнее.
    free_to_play = games[3]
    assert free_to_play["final_price"] == 0
    assert free_to_play["status"] == "free"

    unavailable = games[4]
    assert unavailable["final_price"] == -1
    assert unavailable["status"] == "unavailable"


def test_fetch_top_sellers_is_thin_wrapper(monkeypatch):
    from app.core import steam_api

    monkeypatch.setattr(
        steam_api,
        "fetch_top_snapshot",
        lambda region="us", limit=100: [
            {"appid": 1, "name": "One", "final_price": 0},
            {"appid": 2, "name": "Two", "final_price": 100},
        ],
    )

    assert steam_api.fetch_top_sellers("ru") == [
        {"appid": 1, "name": "One"},
        {"appid": 2, "name": "Two"},
    ]


def test_header_image_rank():
    assert header_image_rank(None) == 0
    assert header_image_rank("") == 0
    assert header_image_rank(
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        "steam/apps/4150720/abc/capsule_231x87.jpg?t=1"
    ) == 1
    assert header_image_rank(
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        "steam/apps/4150720/def/header.jpg?t=1"
    ) == 2
    assert header_image_rank(
        "https://cdn.akamai.steamstatic.com/steam/apps/570/capsule_616x353.jpg"
    ) == 2
    assert header_image_rank(
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        "steam/apps/594650/abc/header_alt_assets_30.jpg?t=1"
    ) == 2
