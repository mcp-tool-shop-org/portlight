"""Tests for the contract breach tracking and wanted system."""

import random

from portlight.content.world import new_game
from portlight.engine.contracts import (
    abandon_contract,
    tick_contracts,
    _record_breach,
    get_breach_count_for_family,
    ContractBoard,
    ContractFamily,
    ContractStatus,
    ActiveContract,
)


class TestBreachRecording:
    def test_abandon_records_breach(self):
        """Abandoning a contract should create a breach record."""
        world = new_game()
        board = ContractBoard()
        contract = ActiveContract(
            offer_id="test_01",
            template_id="t01",
            title="Test Contract",
            good_id="grain",
            required_quantity=10,
            reward_silver=200,
            bonus_reward=30,
            destination_port_id="ironhaven",
            source_region="North Atlantic",
            deadline_day=20,
            family="procurement",
            accepted_day=1,
        )
        contract.status = ContractStatus.ACCEPTED
        board.active.append(contract)

        outcome = abandon_contract(board, "test_01", day=5, captain=world.captain)
        assert not isinstance(outcome, str)
        assert len(world.captain.breach_records) == 1
        assert world.captain.breach_records[0]["contract_id"] == "test_01"

    def test_expired_contract_records_breach(self):
        """Expired contracts should create breach records."""
        world = new_game()
        board = ContractBoard()
        contract = ActiveContract(
            offer_id="test_02",
            template_id="t02",
            title="Expired Test",
            good_id="timber",
            required_quantity=5,
            reward_silver=100,
            bonus_reward=20,
            destination_port_id="stormwall",
            source_region="North Atlantic",
            deadline_day=10,
            family="procurement",
            accepted_day=1,
        )
        contract.status = ContractStatus.ACCEPTED
        board.active.append(contract)

        outcomes = tick_contracts(board, day=11, captain=world.captain)
        assert len(outcomes) == 1
        assert len(world.captain.breach_records) == 1


class TestWantedLevel:
    def test_two_breaches_sets_watched(self):
        world = new_game()
        _record_breach(world.captain, "c1", 5, "porto_novo", "procurement")
        assert world.captain.wanted_level == 0  # 1 breach = nothing
        _record_breach(world.captain, "c2", 10, "ironhaven", "procurement")
        assert world.captain.wanted_level == 1  # watched

    def test_three_breaches_sets_wanted(self):
        world = new_game()
        for i in range(3):
            _record_breach(world.captain, f"c{i}", i * 5, "porto_novo", "procurement")
        assert world.captain.wanted_level == 2  # wanted

    def test_five_breaches_sets_hunted(self):
        world = new_game()
        for i in range(5):
            _record_breach(world.captain, f"c{i}", i * 5, "porto_novo", "procurement")
        assert world.captain.wanted_level == 3  # hunted


class TestBountyHunterEncounter:
    def test_bounty_hunter_event_generated(self):
        """Bounty hunter events should be generated for wanted level 3 captains."""
        from portlight.engine.voyage import _bounty_hunter_event
        world = new_game()
        world.captain.wanted_level = 3
        _record_breach(world.captain, "c1", 5, "porto_novo", "procurement")
        event = _bounty_hunter_event(world.captain, random.Random(42))
        assert "Pact colors" in event.message or "commission" in event.message
        assert event._pending_duel is not None

    def test_bounty_hunter_not_at_low_wanted(self):
        """Bounty hunters should not appear at wanted level < 3."""
        from portlight.engine.voyage import advance_day, depart
        world = new_game()
        world.captain.wanted_level = 1  # watched, not hunted
        depart(world, "al_manar")
        # Run many days and check no bounty hunter appears
        bounty_events = 0
        for seed in range(50):
            events = advance_day(world, random.Random(seed))
            for e in events:
                if "commission" in e.message and "Pact" in e.message:
                    bounty_events += 1
            if world.voyage and world.voyage.status.value == "arrived":
                break
        assert bounty_events == 0


class TestBreachFamilyCounting:
    def test_count_breaches_by_family(self):
        world = new_game()
        _record_breach(world.captain, "c1", 5, "porto_novo", "procurement")
        _record_breach(world.captain, "c2", 10, "ironhaven", "luxury_discreet")
        _record_breach(world.captain, "c3", 15, "stormwall", "procurement")
        assert get_breach_count_for_family(world.captain, "procurement") == 2
        assert get_breach_count_for_family(world.captain, "luxury_discreet") == 1
        assert get_breach_count_for_family(world.captain, "smuggling") == 0


class TestSessionContractBreachAndReputationWiring:
    """Session-level wiring: breaches, wanted escalation, and reputation deltas."""

    def _make_contract(
        self,
        offer_id: str,
        *,
        destination_port_id: str = "al_manar",
        good_id: str = "grain",
        required_quantity: int = 10,
        reward_silver: int = 160,
        bonus_reward: int = 20,
        deadline_day: int = 20,
    ) -> ActiveContract:
        return ActiveContract(
            offer_id=offer_id,
            template_id="proc_grain_feed",
            family=ContractFamily.PROCUREMENT,
            title=f"Contract {offer_id}",
            accepted_day=1,
            deadline_day=deadline_day,
            destination_port_id=destination_port_id,
            good_id=good_id,
            required_quantity=required_quantity,
            reward_silver=reward_silver,
            bonus_reward=bonus_reward,
        )

    def test_session_abandon_records_breach_escalates_wanted_and_applies_reputation(self, tmp_path):
        from portlight.app.session import GameSession

        s = GameSession(base_path=tmp_path)
        s.new("BreachTester", captain_type="merchant")
        dest_region = s.world.ports["al_manar"].region
        s.captain.standing.commercial_trust = 20
        s.captain.standing.regional_standing[dest_region] = 15
        s.captain.standing.customs_heat[dest_region] = 2

        for i in range(5):
            s.board.active.append(self._make_contract(f"ab_{i}"))
            err = s.abandon_contract_cmd(f"ab_{i}")
            assert err is None

        assert len(s.captain.breach_records) == 5
        assert s.captain.wanted_level == 3
        # 5 abandonments: each trust -2, standing -1, heat +1
        assert s.captain.standing.commercial_trust == 10
        assert s.captain.standing.regional_standing[dest_region] == 10
        assert s.captain.standing.customs_heat[dest_region] == 7
        assert any(
            inc.incident_type == "contract_abandoned"
            for inc in s.captain.standing.recent_incidents
        )

        # Persists cleanly across save/load
        s2 = GameSession(base_path=tmp_path)
        assert s2.load()
        assert len(s2.captain.breach_records) == 5
        assert s2.captain.wanted_level == 3
        assert s2.captain.standing.commercial_trust == 10

    def test_session_advance_expiry_records_breach_and_applies_reputation(self, tmp_path):
        from portlight.app.session import GameSession

        s = GameSession(base_path=tmp_path)
        s.new("ExpiryTester", captain_type="merchant")
        dest_region = s.world.ports["al_manar"].region
        s.captain.standing.commercial_trust = 15
        s.captain.standing.regional_standing[dest_region] = 10
        s.captain.standing.customs_heat[dest_region] = 0

        # Two overdue contracts trigger watched wanted_level == 1
        s.world.day = 25
        s.captain.day = 25
        s.board.active.append(self._make_contract("exp_1", deadline_day=10))
        s.board.active.append(self._make_contract("exp_2", deadline_day=12))

        s.advance()

        assert len(s.board.active) == 0
        assert len(s.captain.breach_records) == 2
        assert s.captain.wanted_level == 1
        # Two full defaults: each trust -3, standing -2, heat +2
        assert s.captain.standing.commercial_trust == 9
        assert s.captain.standing.regional_standing[dest_region] == 6
        assert s.captain.standing.customs_heat[dest_region] == 4
        assert any(
            inc.incident_type == "contract_expired"
            for inc in s.captain.standing.recent_incidents
        )

    def test_session_sell_completion_applies_contract_reputation_deltas(self, tmp_path):
        from portlight.app.session import GameSession
        from portlight.content.goods import GOODS
        from portlight.engine.economy import execute_buy, recalculate_prices

        s = GameSession(base_path=tmp_path)
        s.new("CompleteTester", captain_type="merchant")

        porto = s.world.ports["porto_novo"]
        dest_region = porto.region
        recalculate_prices(porto, GOODS)
        execute_buy(s.captain, porto, "grain", 5, GOODS)

        s.captain.standing.commercial_trust = 10
        s.captain.standing.regional_standing[dest_region] = 10
        s.captain.standing.customs_heat[dest_region] = 5

        s.board.active.append(
            self._make_contract(
                "complete_1",
                destination_port_id="porto_novo",
                good_id="grain",
                required_quantity=5,
                reward_silver=120,
                bonus_reward=25,
                deadline_day=30,
            )
        )

        silver_before = s.captain.silver

        res = s.sell("grain", 5)
        assert not isinstance(res, str), f"Sell failed: {res}"
        assert len(s.board.active) == 0
        # Silver includes early bonus reward
        assert s.captain.silver >= silver_before + 145
        # Early completion grants exact trust_delta=+2, standing_delta=+1, heat_delta=-1
        assert s.captain.standing.commercial_trust == 12
        assert s.captain.standing.regional_standing[dest_region] == 11
        assert s.captain.standing.customs_heat[dest_region] == 4
        assert any(
            inc.incident_type == "contract_completed_bonus"
            for inc in s.captain.standing.recent_incidents
        )
