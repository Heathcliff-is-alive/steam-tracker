"""Регрессии качества формульного ранкера.

Проверяются чистые функции: границы junk-маркеров, монотонность quality,
нормализация разработчиков/издателей и ключ франшизы.
"""

from app.core.ml_engine import (
    _display_entity,
    _entity_set,
    _franchise_key,
    _gate_pool,
    _is_junk,
    _is_porting_studio,
    _normalize_entity,
    _pop_alpha,
    _quality,
)
from app.db.models import Game


def test_junk_uses_word_boundaries():
    assert _is_junk(Game(appid=1, name="Demonologist")) is False
    assert _is_junk(Game(appid=2, name="Observer")) is False
    assert _is_junk(Game(appid=3, name="Speed Demons 2")) is False
    assert _is_junk(Game(appid=4, name="Some Game Demo")) is True
    assert _is_junk(Game(appid=5, name="Beta Test Server")) is True


def test_junk_catches_teasers_and_prologues():
    assert _is_junk(
        Game(appid=1, name="Resident Evil 7 Teaser: Beginning Hour")
    )
    assert _is_junk(Game(appid=2, name="The Planet Crafter: Prologue"))
    assert _is_junk(Game(appid=3, name="Soundtrack Edition"))


def test_quality_is_monotonic():
    values = [_quality(pos, 0) for pos in (0, 1, 10, 100, 1000)]
    assert values == sorted(values)
    assert values[0] < values[-1]
    assert _quality(100, 100) < _quality(100, 0)
    assert all(0.0 <= value <= 1.0 for value in values)


def test_entity_normalization_strips_suffixes_and_platforms():
    assert _normalize_entity("CAPCOM Co.") == "capcom"
    assert _normalize_entity("IO Interactive A/S") == "io interactive"
    assert _normalize_entity("Feral Interactive (Mac)") == "feral interactive"
    assert _normalize_entity("Inc.") == ""
    assert _display_entity("CAPCOM Co.") == "CAPCOM"
    assert _display_entity("IO Interactive A/S") == "IO Interactive"
    assert _entity_set("CAPCOM Co., Ltd.") == {"capcom"}


def test_porting_studios_are_not_affinity():
    assert _is_porting_studio("Feral Interactive (Mac)")
    assert _is_porting_studio("QLOC")
    assert not _is_porting_studio("CAPCOM Co.")


def test_franchise_key_separates_subseries():
    assert (
        _franchise_key(
            Game(appid=1, name="Tom Clancy's Splinter Cell: Chaos Theory")
        )
        == "splinter cell"
    )
    assert (
        _franchise_key(Game(appid=2, name="Tom Clancy's Rainbow Six Siege"))
        == "rainbow six"
    )
    assert (
        _franchise_key(Game(appid=3, name="Tom Clancy's The Division"))
        == "division"
    )
    assert (
        _franchise_key(Game(appid=4, name="Tom Clancy's Ghost Recon Wildlands"))
        == "ghost recon"
    )


def test_franchise_key_keeps_sequels_and_remasters():
    names = ["DARK SOULS III", "DARK SOULS: REMASTERED", "DARK SOULS II"]
    keys = {
        _franchise_key(Game(appid=index, name=name))
        for index, name in enumerate(names)
    }
    assert keys == {"dark souls"}


def test_franchise_key_handles_apostrophes():
    assert _franchise_key(Game(appid=1, name="Don't Starve")) == "dont starve"
    assert (
        _franchise_key(
            Game(appid=2, name="Don't Escape: 4 Days to Survive")
        )
        == "dont escape"
    )
    assert (
        _franchise_key(Game(appid=3, name="I'm on Observation Duty 4"))
        == "im on"
    )


def test_franchise_key_collapses_dotted_acronyms():
    names = [
        "S.T.A.L.K.E.R.: Shadow of Chernobyl",
        "S.T.A.L.K.E.R.: Call of Pripyat",
        "S.T.A.L.K.E.R. 2: Heart of Chornobyl",
    ]
    keys = {
        _franchise_key(Game(appid=index, name=name))
        for index, name in enumerate(names)
    }
    assert keys == {"stalker"}


def test_franchise_key_ignores_numbers():
    assert (
        _franchise_key(Game(appid=1, name="Left 4 Dead"))
        == _franchise_key(Game(appid=2, name="Left 4 Dead 2"))
        == "left dead"
    )
    assert (
        _franchise_key(Game(appid=3, name="Wolfenstein II: The New Colossus"))
        == _franchise_key(Game(appid=4, name="Wolfenstein: The New Order"))
        == "wolfenstein new"
    )


def test_franchise_key_does_not_merge_star_wars_series():
    assert (
        _franchise_key(Game(appid=1, name="STAR WARS: Squadrons"))
        == "squadrons"
    )
    assert (
        _franchise_key(
            Game(appid=2, name="STAR WARS: The Force Unleashed II")
        )
        == "force unleashed"
    )


def test_gate_and_alpha_env_parsing(monkeypatch):
    monkeypatch.setenv("RECS_GATE_POOL", "50")
    monkeypatch.setenv("RECS_POP_ALPHA", "0.5")
    assert _gate_pool() == 50
    assert _pop_alpha() == 0.5

    monkeypatch.delenv("RECS_GATE_POOL", raising=False)
    monkeypatch.delenv("RECS_POP_ALPHA", raising=False)
    assert _gate_pool() == 50
    assert _pop_alpha() == 0.5

    monkeypatch.setenv("RECS_GATE_POOL", "bad")
    monkeypatch.setenv("RECS_POP_ALPHA", "-1")
    assert _gate_pool() == 50
    assert _pop_alpha() == 0.0
