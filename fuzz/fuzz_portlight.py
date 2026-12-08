"""Atheris fuzzing harness for Portlight save, ledger, contract, and route parsers.

Exercises:
- Save slot filename sanitization (`save_filename`) and disk loader (`load_game`)
- Save migration chain v1->v12 (`migrate_save`) and full world deserialization (`world_from_dict`)
- Trade receipt & ledger deserialization, hashing, verification, and JSON export
- Contract offer, active obligation, outcome, and board deserialization
- Maritime route deserialization, ship class ranking, and route lookup/suitability
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import atheris
except ImportError:  # pragma: no cover - native atheris wheel runs on Linux fuzzers
    atheris = None  # type: ignore[assignment]

if atheris is not None:  # pragma: no cover
    with atheris.instrument_imports():
        from portlight.content.world import new_game
        from portlight.engine.save import (
            SAVE_DIR,
            SaveVersionError,
            _active_contract_from_dict,
            _board_from_dict,
            _ledger_from_dict,
            _offer_from_dict,
            _outcome_from_dict,
            _receipt_from_dict,
            _route_from_dict,
            load_game,
            migrate_save,
            save_filename,
            world_from_dict,
            world_to_dict,
        )
        from portlight.engine.voyage import (
            check_route_suitability,
            depart,
            find_route,
            ship_class_rank,
        )
        from portlight.receipts.core import export_ledger, hash_receipt, verify_receipt
        from portlight.receipts.models import TradeReceipt
else:
    from portlight.content.world import new_game
    from portlight.engine.save import (
        SAVE_DIR,
        SaveVersionError,
        _active_contract_from_dict,
        _board_from_dict,
        _ledger_from_dict,
        _offer_from_dict,
        _outcome_from_dict,
        _receipt_from_dict,
        _route_from_dict,
        load_game,
        migrate_save,
        save_filename,
        world_from_dict,
        world_to_dict,
    )
    from portlight.engine.voyage import (
        check_route_suitability,
        depart,
        find_route,
        ship_class_rank,
    )
    from portlight.receipts.core import export_ledger, hash_receipt, verify_receipt
    from portlight.receipts.models import TradeReceipt

_MAX_INPUT_BYTES = 65_536
_EXPECTED_PARSE_ERRORS = (SaveVersionError, KeyError, TypeError, ValueError)
_BASELINE_WORLD = new_game("FuzzCaptain")


def _exercise_slot_and_disk_loader(data: bytes, text: str) -> None:
    slot_candidate = text[:64]
    fname = save_filename(slot_candidate)
    if not fname.endswith(".json") or "/" in fname or "\\" in fname or "\x00" in fname or ".." in fname:
        raise RuntimeError(f"Unsafe sanitized save filename: {fname!r}")

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        save_dir = base / SAVE_DIR
        save_dir.mkdir(parents=True, exist_ok=True)
        (save_dir / fname).write_bytes(data)
        try:
            loaded = load_game(base_path=base, slot=slot_candidate)
        except SaveVersionError:
            loaded = None
        if loaded is not None:
            world, ledger, board, infra, campaign, narrative = loaded
            serialized = world_to_dict(world, ledger, board, infra, campaign, narrative)
            json.dumps(serialized, ensure_ascii=False)


def _exercise_ledger_and_receipts(payload: Any) -> None:
    try:
        receipt = _receipt_from_dict(payload)
    except _EXPECTED_PARSE_ERRORS:
        receipt = None

    if receipt is not None:
        digest = hash_receipt(receipt)
        if len(digest) != 64:
            raise RuntimeError(f"Unexpected SHA-256 digest length: {len(digest)}")
        _ = verify_receipt(receipt)
        # String action coercion check on TradeReceipt dataclass
        coerced = TradeReceipt(
            receipt_id=digest,
            captain_name=receipt.captain_name,
            port_id=receipt.port_id,
            good_id=receipt.good_id,
            action=receipt.action.value,  # type: ignore[arg-type]
            quantity=receipt.quantity,
            unit_price=receipt.unit_price,
            total_price=receipt.total_price,
            day=receipt.day,
            stock_before=receipt.stock_before,
            stock_after=receipt.stock_after,
        )
        if not verify_receipt(coerced):
            raise RuntimeError("Content-hashed receipt failed verify_receipt()")

    try:
        ledger = _ledger_from_dict(payload)
    except _EXPECTED_PARSE_ERRORS:
        return

    exported = export_ledger(ledger)
    parsed = json.loads(exported)
    if not isinstance(parsed, dict) or "receipts" not in parsed:
        raise RuntimeError("export_ledger produced malformed JSON")


def _exercise_contracts(payload: Any) -> None:
    for parser in (_offer_from_dict, _active_contract_from_dict, _outcome_from_dict, _board_from_dict):
        try:
            parser(payload)
        except _EXPECTED_PARSE_ERRORS:
            pass


def _exercise_routes(payload: Any, text: str) -> None:
    rank = ship_class_rank(text[:48])
    if not isinstance(rank, int) or rank < 0:
        raise RuntimeError(f"Invalid ship_class_rank result: {rank!r}")

    try:
        route = _route_from_dict(payload)
    except _EXPECTED_PARSE_ERRORS:
        route = None

    if route is not None and _BASELINE_WORLD.captain.ship is not None:
        _ = check_route_suitability(route, _BASELINE_WORLD.captain.ship)

    if isinstance(payload, dict):
        dest = payload.get("destination_id") or payload.get("port_b")
        if isinstance(dest, str) and len(dest) <= 64:
            _ = find_route(_BASELINE_WORLD, "porto_novo", dest)
            probe_world = copy.deepcopy(_BASELINE_WORLD)
            _ = depart(probe_world, dest)


def _exercise_save_payload(payload: Any) -> None:
    try:
        migrated = migrate_save(copy.deepcopy(payload))
        world, ledger, board, infra, campaign, narrative = world_from_dict(migrated)
    except _EXPECTED_PARSE_ERRORS:
        return

    roundtrip = world_to_dict(world, ledger, board, infra, campaign, narrative)
    reloaded = world_from_dict(roundtrip)
    if reloaded[0].captain.name != world.captain.name:
        raise RuntimeError("Captain name drifted across world_to_dict/world_from_dict round-trip")


def TestOneInput(data: bytes) -> None:
    if len(data) > _MAX_INPUT_BYTES:
        return

    text = data.decode("utf-8", errors="ignore")
    _exercise_slot_and_disk_loader(data, text)

    try:
        decoded = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return

    _exercise_save_payload(decoded)
    _exercise_ledger_and_receipts(decoded)
    _exercise_contracts(decoded)
    _exercise_routes(decoded, text)


def main() -> int:  # pragma: no cover
    if atheris is None:
        print(
            "atheris is not installed in this environment; run corpus tests via pytest.",
            file=sys.stderr,
        )
        return 2
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
