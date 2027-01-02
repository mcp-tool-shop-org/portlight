"""GG10 regression tests for stale pirate encounter cleanup after duel resolution and site theme contrast."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from portlight.app import cli as cli_mod
from portlight.app.session import GameSession
from portlight.engine.models import PendingDuel


def test_session_resolve_pending_duel_clears_encounter_phase_and_state(tmp_path: Path) -> None:
    session = GameSession(tmp_path)
    session.new("Test Captain", captain_type="merchant")
    session.world.pirates.pending_duel = PendingDuel(
        captain_id="scarlet_ana",
        captain_name="Scarlet Ana",
        faction_id="red_hand",
        personality="aggressive",
        strength=5,
        region="Mediterranean",
    )
    session.world.pirates.encounter_phase = "duel"
    session.world.pirates.encounter_state = {"phase": "duel", "player_hp": 18}

    session._resolve_pending_duel()

    assert session.world.pirates.pending_duel is None
    assert session.world.pirates.encounter_phase == ""
    assert session.world.pirates.encounter_state == {}


def test_cli_duel_clears_active_encounter_and_persisted_encounter_state(tmp_path: Path) -> None:
    session = GameSession(tmp_path)
    session.new("Duel Captain", captain_type="merchant")
    session.world.pirates.pending_duel = PendingDuel(
        captain_id="scarlet_ana",
        captain_name="Scarlet Ana",
        faction_id="red_hand",
        personality="aggressive",
        strength=5,
        region="Mediterranean",
    )
    session.world.pirates.encounter_phase = "duel"
    session.world.pirates.encounter_state = {"phase": "duel", "pending_victory": True}
    cli_mod._active_encounter = object()  # type: ignore[assignment]
    cli_mod._pending_victory = True

    try:
        with patch.object(cli_mod, "_session", return_value=session):
            cli_mod.duel("thrust,parry,slash,thrust,parry")

        assert session.world.pirates.pending_duel is None
        assert session.world.pirates.encounter_phase == ""
        assert session.world.pirates.encounter_state == {}
        assert cli_mod._active_encounter is None
        assert cli_mod._pending_victory is False
    finally:
        cli_mod._clear_encounter(session)


def test_starlight_custom_css_defines_high_contrast_light_mode_accent() -> None:
    css_path = Path(__file__).resolve().parents[1] / "site" / "src" / "styles" / "starlight-custom.css"
    css = css_path.read_text(encoding="utf-8")
    assert ":root[data-theme='light']" in css
    assert "--sl-color-accent: #92400e;" in css
