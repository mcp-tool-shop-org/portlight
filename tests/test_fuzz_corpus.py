"""Deterministic corpus and regression tests for fuzz/fuzz_portlight.py.

Runs `TestOneInput` under pytest without requiring the native Linux `atheris`
wheel on Windows/macOS runners, verifying that malformed save, ledger, contract,
and route inputs never trigger uncaught exceptions (such as `AttributeError`).
"""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path

import pytest

from fuzz.fuzz_portlight import TestOneInput
from portlight.content.world import new_game
from portlight.engine.campaign import CampaignState, MilestoneCompletion
from portlight.engine.contracts import (
    ActiveContract,
    ContractBoard,
    ContractFamily,
    ContractOffer,
    ContractOutcome,
    ContractStatus,
)
from portlight.engine.infrastructure import (
    BrokerOffice,
    BrokerTier,
    CreditState,
    CreditTier,
    InfrastructureState,
    OwnedLicense,
    WarehouseLease,
    WarehouseTier,
)
from portlight.engine.narrative import JournalEntry, NarrativeState
from portlight.engine.save import CURRENT_SAVE_VERSION, SaveVersionError, load_game, save_filename, world_to_dict
from portlight.engine.voyage import depart
from portlight.receipts.core import hash_receipt, verify_receipt
from portlight.receipts.models import ReceiptLedger, TradeAction, TradeReceipt


def _rich_save_dict() -> dict:
    world = new_game("CorpusCaptain")
    depart(world, "al_manar")
    ledger = ReceiptLedger(run_id="corpus-run")
    receipt = TradeReceipt(
        receipt_id="",
        captain_name="CorpusCaptain",
        port_id="porto_novo",
        good_id="grain",
        action=TradeAction.BUY,
        quantity=5,
        unit_price=10,
        total_price=50,
        day=1,
        stock_before=40,
        stock_after=35,
    )
    receipt.receipt_id = hash_receipt(receipt)
    assert verify_receipt(receipt)
    ledger.append(receipt)

    board = ContractBoard(
        offers=[
            ContractOffer(
                id="offer_1",
                template_id="tpl_grain",
                family=ContractFamily.PROCUREMENT,
                title="Grain for Al-Manar",
                description="Deliver grain",
                issuer_port_id="porto_novo",
                destination_port_id="al_manar",
                good_id="grain",
                quantity=10,
                created_day=1,
                deadline_day=20,
                reward_silver=200,
                bonus_reward=40,
                required_trust_tier="unproven",
                required_standing=0,
                heat_ceiling=None,
                inspection_modifier=0.0,
                source_region=None,
                source_port=None,
                offer_reason="shortage",
            )
        ],
        active=[
            ActiveContract(
                offer_id="offer_2",
                template_id="tpl_spice",
                family=ContractFamily.SHORTAGE,
                title="Spice Run",
                accepted_day=1,
                deadline_day=25,
                destination_port_id="silva_bay",
                good_id="spice",
                required_quantity=5,
                reward_silver=300,
                status=ContractStatus.ACCEPTED,
            )
        ],
        completed=[
            ContractOutcome(
                contract_id="offer_0",
                outcome_type="completed",
                silver_delta=150,
                trust_delta=2,
                standing_delta=1,
                heat_delta=0,
                completion_day=1,
                summary="Delivered on time",
                family=ContractFamily.PROCUREMENT,
            )
        ],
    )
    infra = InfrastructureState(
        warehouses=[
            WarehouseLease(
                id="wh_1",
                port_id="porto_novo",
                tier=WarehouseTier.DEPOT,
                capacity=50,
                lease_cost=100,
                upkeep_per_day=2,
            )
        ],
        brokers=[BrokerOffice(region="Mediterranean", tier=BrokerTier.LOCAL, opened_day=1)],
        licenses=[OwnedLicense(license_id="med_charter", purchased_day=1)],
        credit=CreditState(tier=CreditTier.MERCHANT_LINE, credit_limit=500, active=True),
    )
    campaign = CampaignState(
        completed=[MilestoneCompletion(milestone_id="first_cargo", completed_day=1, evidence="5 grain")]
    )
    narrative = NarrativeState(
        fired=["intro"],
        journal=[JournalEntry(beat_id="intro", day=1, port_id="porto_novo", region="Mediterranean")],
    )
    return world_to_dict(world, ledger, board, infra, campaign, narrative)


@pytest.mark.parametrize(
    "raw_bytes",
    [
        b"",
        b"\x00\xff\xfe\xfd",
        b"{",
        b"null",
        b"true",
        b"false",
        b"12345",
        b'"plain-string"',
        b"[1, 2, 3]",
        b'{"version": null}',
        b'{"version": true}',
        b'{"version": "12"}',
        b'{"version": []}',
        b'{"version": -1}',
        b'{"version": 999}',
        b'{"version": 2, "captain": null}',
        b'{"version": 2, "captain": {"standing": null}}',
        b'{"version": 2, "captain": {"standing": {"regional_standing": []}}}',
        b'{"version": 5, "captain": {"combat_gear": "none", "ship": "sloop"}}',
        b'{"version": 6, "captain": {"ship": {"upgrades": 123}}}',
        b'{"version": 8, "captain": {"fleet": [null]}}',
        b'{"version": 11, "voyage": "at_sea", "pirate_state": []}',
        b'{"action": "buy", "receipt_id": "r1", "captain_name": "c", "port_id": "p", "good_id": "g", "quantity": true, "unit_price": 1, "total_price": 1, "day": 1}',
        b'{"run_id": "r", "receipts": [null, "bad", 42]}',
        b'{"offers": [null], "active": ["bad"], "completed": [123]}',
        b'{"port_a": "porto_novo", "port_b": "al_manar", "distance": "far", "danger": true}',
        b"../../etc/passwd\x00",
    ],
)
def test_fuzz_raw_byte_seeds(raw_bytes: bytes) -> None:
    TestOneInput(raw_bytes)


def test_fuzz_valid_and_legacy_version_corpus() -> None:
    base = _rich_save_dict()
    TestOneInput(json.dumps(base).encode("utf-8"))

    for legacy_version in (1, 2, 5, 6, 8, 10, 11, CURRENT_SAVE_VERSION):
        sample = copy.deepcopy(base)
        sample["version"] = legacy_version
        if legacy_version == 1:
            sample.pop("campaign", None)
            sample.pop("infrastructure", None)
            sample.pop("contract_board", None)
            sample.pop("ledger", None)
        TestOneInput(json.dumps(sample).encode("utf-8"))


@pytest.mark.parametrize(
    ("mutator_desc", "mutator"),
    [
        ("captain_null", lambda d: d.__setitem__("captain", None)),
        ("captain_ship_scalar", lambda d: d["captain"].__setitem__("ship", "sloop")),
        ("ship_officers_null_elem", lambda d: d["captain"]["ship"].__setitem__("officers", [None])),
        ("ship_roster_list", lambda d: d["captain"]["ship"].__setitem__("roster", [1, 2])),
        ("ship_upgrades_int_elem", lambda d: d["captain"]["ship"].__setitem__("upgrades", [99])),
        ("standing_list", lambda d: d["captain"].__setitem__("standing", [])),
        ("combat_gear_provenance_list", lambda d: d["captain"]["combat_gear"].__setitem__("weapon_provenance", [])),
        ("combat_gear_provenance_null_entry", lambda d: d["captain"]["combat_gear"].__setitem__("weapon_provenance", {"cutlass": None})),
        ("party_companions_null", lambda d: d["captain"].__setitem__("party", {"companions": [None]})),
        ("ports_list", lambda d: d.__setitem__("ports", [])),
        ("port_value_null", lambda d: d["ports"].__setitem__("porto_novo", None)),
        ("routes_scalar_elem", lambda d: d.__setitem__("routes", ["bad_route"])),
        ("route_bool_distance", lambda d: d["routes"][0].__setitem__("distance", True)),
        ("voyage_scalar", lambda d: d.__setitem__("voyage", "sailing")),
        ("pirate_memories_list", lambda d: d["pirate_state"].__setitem__("captain_memories", [])),
        ("pirate_memory_null_rel", lambda d: d["pirate_state"].__setitem__("captain_memories", {"gnaw": {"relationship": None}})),
        ("culture_festivals_scalar", lambda d: d["cultural_state"].__setitem__("active_festivals", ["fest"])),
        ("ledger_scalar", lambda d: d.__setitem__("ledger", "none")),
        ("contract_board_scalar", lambda d: d.__setitem__("contract_board", 123)),
        ("infrastructure_scalar", lambda d: d.__setitem__("infrastructure", False)),
        ("narrative_journal_null", lambda d: d["narrative"].__setitem__("journal", [None])),
    ],
)
def test_fuzz_structural_corruption_regressions(mutator_desc: str, mutator, tmp_path: Path) -> None:
    corrupted = _rich_save_dict()
    mutator(corrupted)
    payload = json.dumps(corrupted).encode("utf-8")

    # Exercise full fuzzer entrypoint
    TestOneInput(payload)

    # Direct load_game contract: corrupt JSON structure returns None, never AttributeError
    save_dir = tmp_path / "saves"
    save_dir.mkdir(exist_ok=True)
    (save_dir / save_filename("corrupt")).write_bytes(payload)
    assert load_game(base_path=tmp_path, slot="corrupt") is None, mutator_desc


def test_fuzz_deterministic_byte_mutations() -> None:
    rng = random.Random(20261208)
    seed_bytes = json.dumps(_rich_save_dict()).encode("utf-8")

    for _ in range(120):
        buf = bytearray(seed_bytes)
        ops = rng.randint(1, 6)
        for _ in range(ops):
            idx = rng.randrange(len(buf))
            mode = rng.randrange(3)
            if mode == 0:
                buf[idx] = rng.randrange(256)
            elif mode == 1 and len(buf) > 1:
                del buf[idx]
            else:
                buf[idx:idx] = bytes([rng.randrange(256)])
        TestOneInput(bytes(buf))


def test_future_save_version_still_raises_save_version_error(tmp_path: Path) -> None:
    future = _rich_save_dict()
    future["version"] = CURRENT_SAVE_VERSION + 10
    save_dir = tmp_path / "saves"
    save_dir.mkdir()
    (save_dir / save_filename("future")).write_text(json.dumps(future), encoding="utf-8")
    with pytest.raises(SaveVersionError):
        load_game(base_path=tmp_path, slot="future")
