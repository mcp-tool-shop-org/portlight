"""Regression tests for Wave L gameplay and save/load invariants.

Covers:
- [321c534d] Save/load preserves RNG determinism and route lore fields
- [dd750e69] Cargo sales preserve FIFO lot provenance and exact cost basis
- [0a38cf2b] Crew hire/fire and fleet transfer reject non-positive counts
- [b83664f6] Weight-based cargo trim, upgrade removal checks, hunt cap, warehouse clear
- [ef5ea1d5] Frozen credit line remains repayable until debt is cleared
- [a1bf3641] Zero-hull flagships cannot depart; zero-hull escorts stay docked
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from portlight.app.session import GameSession, _trim_cargo_to_capacity
from portlight.app.tui.screens.dock import _infra_credit_repay
from portlight.content.infrastructure import WAREHOUSE_TIERS, get_credit_spec
from portlight.content.ships import SHIPS, create_ship_from_template
from portlight.content.upgrades import UPGRADES
from portlight.content.world import new_game
from portlight.engine.contracts import ActiveContract, ContractFamily, ContractStatus
from portlight.engine.economy import cargo_weight, execute_sell
from portlight.engine.fleet import transfer_cargo
from portlight.engine.infrastructure import (
    CreditTier,
    InfrastructureState,
    WarehouseTier,
    deposit_cargo,
    draw_credit,
    lease_warehouse,
    open_credit_line,
    repay_credit,
    tick_credit,
)
from portlight.engine.models import (
    CargoItem,
    InstalledUpgrade,
    OwnedShip,
    ReputationState,
    VoyageStatus,
)
from portlight.engine.save import (
    DEFAULT_SLOT,
    SAVE_DIR,
    load_game,
    save_filename,
    save_game,
    world_from_dict,
    world_to_dict,
)
from portlight.engine.ship_stats import resolve_cargo_capacity
from portlight.engine.voyage import depart


# ---------------------------------------------------------------------------
# [321c534d] Save/load RNG determinism and route lore
# ---------------------------------------------------------------------------

class TestSaveDeterminismAndRouteLore:
    def test_save_load_preserves_route_lore(self, tmp_path: Path):
        world = new_game("Lorekeeper", seed=42)
        named_before = {
            (r.port_a, r.port_b): (r.lore_name, r.lore)
            for r in world.routes
            if r.lore_name
        }
        assert len(named_before) >= 10
        assert ("porto_novo", "al_manar") in named_before
        assert named_before[("porto_novo", "al_manar")][0] == "The Grain Road"

        save_game(world, base_path=tmp_path)
        loaded_tuple = load_game(base_path=tmp_path)
        assert loaded_tuple is not None
        loaded_world = loaded_tuple[0]

        named_after = {
            (r.port_a, r.port_b): (r.lore_name, r.lore)
            for r in loaded_world.routes
            if r.lore_name
        }
        assert named_after == named_before

    def test_legacy_route_without_lore_deserializes_cleanly(self):
        world = new_game("Legacy", seed=7)
        data = world_to_dict(world)
        for route_dict in data["routes"]:
            route_dict.pop("lore_name", None)
            route_dict.pop("lore", None)
        loaded_world, *_ = world_from_dict(data)
        assert len(loaded_world.routes) == len(world.routes)
        assert all(r.lore_name == "" and r.lore == "" for r in loaded_world.routes)

    def test_save_load_preserves_rng_determinism(self, tmp_path: Path):
        dir_cont = tmp_path / "continuous"
        dir_reload = tmp_path / "reloaded"

        s_cont = GameSession(base_path=dir_cont)
        s_cont.new("Determinist", seed=12345)

        s_reload = GameSession(base_path=dir_reload)
        s_reload.new("Determinist", seed=12345)

        # Advance RNG identically in both sessions without changing day
        draws_before_cont = [s_cont._rng.random() for _ in range(7)]
        draws_before_reload = [s_reload._rng.random() for _ in range(7)]
        assert draws_before_cont == draws_before_reload

        # Save and reload the second session
        s_reload._save()
        s_loaded = GameSession(base_path=dir_reload)
        assert s_loaded.load() is True
        assert s_loaded.world.rng_state is not None

        # Subsequent RNG draws must match the continuous session bit-for-bit
        draws_after_cont = [s_cont._rng.random() for _ in range(10)]
        draws_after_loaded = [s_loaded._rng.random() for _ in range(10)]
        assert draws_after_loaded == draws_after_cont

    def test_malformed_rng_state_returns_none_on_load(self, tmp_path: Path):
        s = GameSession(base_path=tmp_path)
        s.new("CorruptRng", seed=99)
        slot_path = tmp_path / SAVE_DIR / save_filename(DEFAULT_SLOT)
        raw = json.loads(slot_path.read_text(encoding="utf-8"))
        raw["rng_state"] = [3, "not_a_list"]  # invalid shape
        slot_path.write_text(json.dumps(raw), encoding="utf-8")
        assert load_game(base_path=tmp_path) is None


# ---------------------------------------------------------------------------
# [dd750e69] Cargo sales lot provenance and cost basis
# ---------------------------------------------------------------------------

class TestCargoSaleProvenanceAndCostBasis:
    def test_execute_sell_populates_consumed_slices_fifo(self):
        world = new_game("Seller", seed=10)
        port = world.ports["silva_bay"]
        world.captain.day = 10
        world.captain.cargo = [
            CargoItem(
                good_id="grain", quantity=3, cost_basis=30,
                acquired_port="porto_novo", acquired_region="Mediterranean", acquired_day=1,
            ),
            CargoItem(
                good_id="grain", quantity=5, cost_basis=100,
                acquired_port="al_manar", acquired_region="Mediterranean", acquired_day=2,
            ),
        ]
        slices: list[CargoItem] = []
        receipt = execute_sell(
            world.captain, port, "grain", 6, seq=1, consumed_slices=slices,
        )
        assert not isinstance(receipt, str)
        assert len(slices) == 2
        assert slices[0].quantity == 3
        assert slices[0].cost_basis == 30
        assert slices[0].acquired_port == "porto_novo"
        assert slices[1].quantity == 3
        assert slices[1].cost_basis == 60
        assert slices[1].acquired_port == "al_manar"
        assert len(world.captain.cargo) == 1
        assert world.captain.cargo[0].quantity == 2
        assert world.captain.cargo[0].cost_basis == 40

    def test_session_sell_credits_source_restricted_contract_from_second_lot(self, tmp_path: Path):
        s = GameSession(base_path=tmp_path)
        s.new("Merchant", starting_port="porto_novo", seed=21)
        # Move captain to silva_bay and stage two lots of grain from different ports
        s.world.voyage.destination_id = "silva_bay"
        s.world.voyage.status = VoyageStatus.IN_PORT
        s.world.day = 10
        s.captain.day = 10
        s.captain.cargo = [
            CargoItem(
                good_id="grain", quantity=3, cost_basis=36,
                acquired_port="porto_novo", acquired_region="Mediterranean", acquired_day=1,
            ),
            CargoItem(
                good_id="grain", quantity=5, cost_basis=50,
                acquired_port="al_manar", acquired_region="Mediterranean", acquired_day=2,
            ),
        ]
        contract = ActiveContract(
            offer_id="c-al-manar",
            template_id="t-grain",
            family=ContractFamily.PROCUREMENT,
            title="Al Manar Grain for Silva Bay",
            accepted_day=1,
            deadline_day=30,
            destination_port_id="silva_bay",
            good_id="grain",
            required_quantity=5,
            reward_silver=120,
            source_port="al_manar",
            status=ContractStatus.ACCEPTED,
        )
        s.board.active.append(contract)

        receipt = s.sell("grain", 8)
        assert not isinstance(receipt, str)
        assert s.captain.cargo == []
        # Contract should be completed via the 5 units from al_manar (second lot)
        assert any(o.contract_id == "c-al-manar" for o in s.board.completed)
        assert all(c.offer_id != "c-al-manar" for c in s.board.active)

    def test_session_sell_uses_exact_cost_basis_when_emptying_hold(self, tmp_path: Path):
        # Compare customs heat on a luxury sale when emptying the hold:
        # Lot A has very low cost_basis (high margin), Lot B has high cost_basis (low margin).
        # With exact consumed-slice cost basis, Lot A and Lot B must produce distinct margins.
        s_low = GameSession(base_path=tmp_path / "low_cost")
        s_low.new("Trader", starting_port="porto_novo", seed=33)
        s_low.world.day = 10
        s_low.captain.day = 10
        s_low.captain.cargo = [
            CargoItem(
                good_id="porcelain", quantity=4, cost_basis=20,
                acquired_port="al_manar", acquired_region="Mediterranean", acquired_day=1,
            ),
        ]

        s_high = GameSession(base_path=tmp_path / "high_cost")
        s_high.new("Trader", starting_port="porto_novo", seed=33)
        s_high.world.day = 10
        s_high.captain.day = 10
        s_high.captain.cargo = [
            CargoItem(
                good_id="porcelain", quantity=4, cost_basis=800,
                acquired_port="al_manar", acquired_region="Mediterranean", acquired_day=1,
            ),
        ]

        r_low = s_low.sell("porcelain", 4)
        r_high = s_high.sell("porcelain", 4)
        assert not isinstance(r_low, str)
        assert not isinstance(r_high, str)
        assert s_low.captain.cargo == []
        assert s_high.captain.cargo == []
        # High-margin luxury sale generates more customs heat than a loss/low-margin sale
        heat_low_cost = s_low.captain.standing.customs_heat.get("Mediterranean", 0)
        heat_high_cost = s_high.captain.standing.customs_heat.get("Mediterranean", 0)
        assert heat_low_cost > heat_high_cost


# ---------------------------------------------------------------------------
# [0a38cf2b] Crew commands and fleet transfer reject non-positive counts
# ---------------------------------------------------------------------------

class TestCrewAndTransferPositiveCounts:
    @pytest.mark.parametrize("bad_count", [0, -1, -50])
    def test_hire_crew_rejects_non_positive(self, tmp_path: Path, bad_count: int):
        s = GameSession(base_path=tmp_path)
        s.new("Captain", seed=5)
        silver_before = s.captain.silver
        crew_before = s.captain.ship.crew

        err = s.hire_crew(bad_count)
        assert err is not None
        assert "positive" in err.lower()
        assert s.captain.silver == silver_before
        assert s.captain.ship.crew == crew_before

    @pytest.mark.parametrize("bad_count", [0, -1, -25])
    def test_fire_crew_rejects_non_positive(self, tmp_path: Path, bad_count: int):
        s = GameSession(base_path=tmp_path)
        s.new("Captain", seed=5)
        crew_before = s.captain.ship.crew

        err = s.fire_crew(bad_count)
        assert err is not None
        assert "positive" in err.lower()
        assert s.captain.ship.crew == crew_before

    @pytest.mark.parametrize("bad_qty", [0, -3])
    def test_transfer_cargo_rejects_non_positive(self, bad_qty: int):
        world = new_game("Admiral", seed=5)
        escort = create_ship_from_template(SHIPS["coastal_sloop"], name="Escort One")
        world.captain.fleet.append(OwnedShip(ship=escort, docked_port_id="porto_novo"))
        world.captain.cargo.append(CargoItem(good_id="grain", quantity=5, cost_basis=50))

        err = transfer_cargo(
            world.captain, "grain", bad_qty,
            world.captain.ship.name, "Escort One", "porto_novo",
        )
        assert err is not None
        assert "positive" in err.lower()


# ---------------------------------------------------------------------------
# [b83664f6] Ship, hunt, and warehouse capacity & inventory invariants
# ---------------------------------------------------------------------------

class TestShipHuntWarehouseInvariants:
    def test_trim_cargo_to_capacity_uses_weight_not_unit_count(self):
        # black_powder weighs 1.5 per unit: 10 units = 15.0 weight.
        # Capacity 9 must trim 4 units -> 6 units (9.0 weight <= 9).
        heavy_cargo = [CargoItem(good_id="black_powder", quantity=10, cost_basis=200)]
        jettisoned = _trim_cargo_to_capacity(heavy_cargo, 9)
        assert jettisoned == [("black_powder", 4)]
        assert len(heavy_cargo) == 1
        assert heavy_cargo[0].quantity == 6
        assert heavy_cargo[0].cost_basis == 120
        assert cargo_weight(heavy_cargo) <= 9.0

        # opium weighs 0.5 per unit: 16 units = 8.0 weight <= capacity 10.
        # Unit-count trimming would wrongly drop 6 units; weight-based drops 0.
        light_cargo = [CargoItem(good_id="opium", quantity=16, cost_basis=800)]
        jettisoned_light = _trim_cargo_to_capacity(light_cargo, 10)
        assert jettisoned_light == []
        assert light_cargo[0].quantity == 16
        assert cargo_weight(light_cargo) == 8.0

    def test_remove_upgrade_enforces_cargo_crew_and_clamps_hull(self, tmp_path: Path):
        s = GameSession(base_path=tmp_path)
        s.new("Shipwright", starting_port="porto_novo", seed=11)
        ship = s.captain.ship
        base_cap = ship.cargo_capacity
        base_crew_max = ship.crew_max
        base_hull_max = ship.hull_max

        # Cargo upgrade: extended_hold (+10)
        ship.upgrades.append(InstalledUpgrade(upgrade_id="extended_hold", installed_day=1))
        s.captain.cargo = [CargoItem(good_id="grain", quantity=base_cap + 5, cost_basis=100)]
        err = s.remove_upgrade("extended_hold")
        assert err is not None
        assert "cargo" in err.lower()
        assert any(u.upgrade_id == "extended_hold" for u in ship.upgrades)

        # Unload excess cargo -> removal succeeds
        s.captain.cargo[0].quantity = base_cap
        assert s.remove_upgrade("extended_hold") is None
        assert all(u.upgrade_id != "extended_hold" for u in ship.upgrades)

        # Crew upgrade: hammock_deck (+5)
        ship.upgrades.append(InstalledUpgrade(upgrade_id="hammock_deck", installed_day=1))
        ship.roster.sailors = base_crew_max + 2
        ship.sync_crew()
        err_crew = s.remove_upgrade("hammock_deck")
        assert err_crew is not None
        assert "crew" in err_crew.lower()
        assert any(u.upgrade_id == "hammock_deck" for u in ship.upgrades)

        # Hull upgrade: iron_strapping (+15) -> removal clamps hull to base_hull_max
        ship.upgrades.append(InstalledUpgrade(upgrade_id="iron_strapping", installed_day=1))
        ship.hull = base_hull_max + 15
        assert s.remove_upgrade("iron_strapping") is None
        assert ship.hull == base_hull_max

    def test_hunt_caps_pelts_to_remaining_cargo_capacity(self, tmp_path: Path):
        s = GameSession(base_path=tmp_path)
        s.new("Hunter", starting_port="porto_novo", seed=17)
        cap = resolve_cargo_capacity(s.captain.ship, UPGRADES)

        # Fill hold completely to capacity
        s.captain.cargo = [CargoItem(good_id="grain", quantity=cap, cost_basis=100)]
        for _ in range(15):
            res = s.hunt()
            assert not isinstance(res, str)
            assert res.pelts_gained == 0
            assert cargo_weight(s.captain.cargo) <= cap + 1e-9

        # Leave room for exactly 1 pelt (0.5 weight)
        s.captain.cargo = [CargoItem(good_id="grain", quantity=cap - 1, cost_basis=100)]
        s.captain.cargo.append(CargoItem(good_id="opium", quantity=1, cost_basis=50))  # 0.5 weight
        # Remaining capacity is 0.5 -> at most 1 pelt can ever be added
        total_pelts_added = 0
        for _ in range(25):
            res = s.hunt()
            assert not isinstance(res, str)
            total_pelts_added += res.pelts_gained
            assert cargo_weight(s.captain.cargo) <= cap + 1e-9
        assert total_pelts_added <= 1

    def test_lease_warehouse_upgrade_clears_inactive_lease_inventory(self, tmp_path: Path):
        world = new_game("Factor", seed=19)
        world.captain.silver = 5000
        world.captain.cargo = [
            CargoItem(good_id="grain", quantity=10, cost_basis=120, acquired_port="porto_novo"),
        ]
        infra = InfrastructureState()

        depot = lease_warehouse(infra, world.captain, "porto_novo", WAREHOUSE_TIERS[WarehouseTier.DEPOT], day=1)
        assert not isinstance(depot, str)
        dep_res = deposit_cargo(infra, "porto_novo", world.captain, "grain", 10, day=1)
        assert dep_res == 10
        assert len(depot.inventory) == 1

        upgraded = lease_warehouse(
            infra, world.captain, "porto_novo", WAREHOUSE_TIERS[WarehouseTier.REGIONAL], day=2,
        )
        assert not isinstance(upgraded, str)
        assert depot.active is False
        assert depot.inventory == []
        assert len(upgraded.inventory) == 1
        assert upgraded.inventory[0].quantity == 10

        # Round-trip save/load must not duplicate stored inventory across leases
        save_game(world, infra=infra, base_path=tmp_path)
        loaded = load_game(base_path=tmp_path)
        assert loaded is not None
        loaded_infra = loaded[3]
        total_stored = sum(
            item.quantity for w in loaded_infra.warehouses for item in w.inventory
        )
        assert total_stored == 10


# ---------------------------------------------------------------------------
# [ef5ea1d5] Frozen credit line remains repayable
# ---------------------------------------------------------------------------

class TestFrozenCreditRepayment:
    def test_frozen_credit_line_can_still_be_repaid(self):
        world = new_game("Debtor", seed=23)
        infra = InfrastructureState()
        rep = ReputationState(
            commercial_trust=30,
            regional_standing={"Mediterranean": 10},
            customs_heat={"Mediterranean": 0},
        )
        spec = get_credit_spec(CreditTier.MERCHANT_LINE)
        assert open_credit_line(infra, spec, rep, day=1) is None
        assert draw_credit(infra, world.captain, 100) is None

        # Trigger 3rd default -> credit line freezes with unpaid balance
        credit = infra.credit
        assert credit is not None
        credit.defaults = 2
        world.captain.silver = 0
        msgs = tick_credit(infra, world.captain, day=credit.next_due_day)
        assert any("frozen" in m.lower() for m in msgs)
        assert credit.active is False
        owed = credit.outstanding + credit.interest_accrued
        assert owed > 0

        # Cannot draw new credit while frozen
        assert draw_credit(infra, world.captain, 10) is not None

        # CAN repay existing debt even though line is frozen
        world.captain.silver = owed + 50
        assert repay_credit(infra, world.captain, owed) is None
        assert credit.outstanding == 0
        assert credit.interest_accrued == 0
        assert world.captain.silver == 50

        # Once debt is cleared on an inactive line, repay reports no credit line
        assert repay_credit(infra, world.captain, 10) == "No credit line"

    def test_tui_credit_repay_allows_frozen_line_with_debt(self, tmp_path: Path):
        s = GameSession(base_path=tmp_path)
        s.new("TuiDebtor", seed=29)
        spec = get_credit_spec(CreditTier.MERCHANT_LINE)
        s.captain.standing.commercial_trust = 30
        assert open_credit_line(s.infra, spec, s.captain.standing, day=1) is None
        assert draw_credit(s.infra, s.captain, 100) is None
        s.infra.credit.active = False  # frozen after defaults
        s.captain.silver = 200

        notifications: list[str] = []
        pushed: list[object] = []

        class _StubApp:
            def notify(self, msg: str, **_kwargs):
                notifications.append(msg)

            def push_screen(self, screen, callback=None):
                pushed.append((screen, callback))

            def refresh_views(self):
                pass

        _infra_credit_repay(_StubApp(), s)
        assert len(pushed) == 1
        assert not any("no credit line" in n.lower() for n in notifications)


# ---------------------------------------------------------------------------
# [a1bf3641] Zero-hull flagship and escort departure guard
# ---------------------------------------------------------------------------

class TestZeroHullDepartureBlocked:
    def test_depart_blocks_zero_hull_flagship(self):
        world = new_game("Sinker", seed=31)
        world.captain.ship.hull = 0
        res = depart(world, "al_manar")
        assert isinstance(res, str)
        assert "hull" in res.lower()
        assert world.voyage.status != VoyageStatus.AT_SEA

    def test_depart_leaves_zero_hull_escort_docked(self):
        world = new_game("ConvoyLead", seed=37)
        healthy_escort = create_ship_from_template(SHIPS["coastal_sloop"], name="Sea Lark")
        broken_escort = create_ship_from_template(SHIPS["coastal_sloop"], name="Wrecked Hull")
        broken_escort.hull = 0

        world.captain.fleet.append(OwnedShip(ship=healthy_escort, docked_port_id="porto_novo"))
        world.captain.fleet.append(OwnedShip(ship=broken_escort, docked_port_id="porto_novo"))

        voyage = depart(world, "al_manar")
        assert not isinstance(voyage, str)
        assert voyage.status == VoyageStatus.AT_SEA
        assert world.captain.fleet[0].docked_port_id == ""
        assert world.captain.fleet[1].docked_port_id == "porto_novo"
