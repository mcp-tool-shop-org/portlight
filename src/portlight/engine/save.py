"""Save/load system — serialize WorldState to/from JSON.

Contract:
  - save_game(world, path) -> writes JSON file
  - load_game(path) -> WorldState | None
  - WorldState round-trips without data loss
"""

# ruff: noqa: N818  — SaveVersionError inherits ValueError for back-compat

from __future__ import annotations

import json
from pathlib import Path

from portlight.engine.models import (
    ActiveFestival,
    ActiveInjury,
    Captain,
    CargoItem,
    CombatGear,
    CrewRoster,
    CulturalState,
    InstalledUpgrade,
    MarketSlot,
    OwnedShip,
    PendingDuel,
    PirateEncounterRecord,
    PirateState,
    Port,
    PortFeature,
    ReputationIncident,
    ReputationState,
    Route,
    Ship,
    VoyageState,
    VoyageStatus,
    WorldState,
)
from portlight.engine.contracts import (
    ActiveContract,
    ContractBoard,
    ContractFamily,
    ContractOffer,
    ContractOutcome,
    ContractStatus,
)
from portlight.engine.infrastructure import (
    ActivePolicy,
    BrokerOffice,
    BrokerTier,
    CreditState,
    CreditTier,
    InfrastructureState,
    InsuranceClaim,
    OwnedLicense,
    PolicyFamily,
    PolicyScope,
    StoredLot,
    WarehouseLease,
    WarehouseTier,
)
from portlight.engine.campaign import CampaignState, MilestoneCompletion
from portlight.engine.narrative import JournalEntry, NarrativeState
from portlight.receipts.models import ReceiptLedger, TradeAction, TradeReceipt

SAVE_DIR = "saves"
SAVE_FILE = "portlight_save.json"  # legacy filename, kept for migration
DEFAULT_SLOT = "default"
CURRENT_SAVE_VERSION = 12


def _try_enum(enum_cls, raw, default=None):
    """Parse an enum token; return default on unknown/missing values.

    Unknown content tokens must not fail the whole load (officer roles
    already degrade this way). Callers skip list items when default is None.
    """
    if raw is None:
        return default
    try:
        return enum_cls(raw)
    except (ValueError, KeyError, TypeError):
        return default


def _require_dict(value, label: str = "section") -> dict:
    if not isinstance(value, dict):
        raise TypeError(f"Expected dict for {label}, got {type(value).__name__}")
    return value


def _require_list(value, label: str = "list") -> list:
    if not isinstance(value, list):
        raise TypeError(f"Expected list for {label}, got {type(value).__name__}")
    return value


def _require_int(value, label: str = "int") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Expected int for {label}, got {type(value).__name__}")
    return value


def _require_num(value, label: str = "number") -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Expected number for {label}, got {type(value).__name__}")
    return value


def _require_str(value, label: str = "str") -> str:
    if not isinstance(value, str):
        raise TypeError(f"Expected str for {label}, got {type(value).__name__}")
    return value


class SaveVersionError(ValueError):
    """Save file version is incompatible (newer than code or migration chain broken)."""


def save_filename(slot: str = DEFAULT_SLOT) -> str:
    """Return the JSON filename for a named save slot."""
    # Sanitize: only allow alphanumeric, dash, underscore
    safe = "".join(c for c in slot if c.isalnum() or c in "-_")
    if not safe:
        safe = DEFAULT_SLOT
    return f"{safe}.json"


# ---------------------------------------------------------------------------
# Save migration chain
# ---------------------------------------------------------------------------

def _migrate_v1_to_v2(data: dict) -> dict:
    """v1 -> v2: Add save_version tracking, ensure all subsections have defaults."""
    # Ensure campaign section exists
    if "campaign" not in data:
        data["campaign"] = {"completed": [], "completed_paths": []}
    # Ensure infrastructure section exists
    if "infrastructure" not in data:
        data["infrastructure"] = {
            "warehouses": [], "brokers": [], "licenses": [],
            "policies": [], "claims": [],
        }
    # Ensure contract_board section exists
    if "contract_board" not in data:
        data["contract_board"] = {
            "offers": [], "active": [], "completed": [],
            "last_refresh_day": 0, "max_offers": 5,
        }
    # Ensure ledger section exists
    if "ledger" not in data:
        data["ledger"] = {
            "run_id": "", "receipts": [],
            "total_buys": 0, "total_sells": 0, "net_profit": 0,
        }
    data["version"] = 2
    return data


def _migrate_v2_to_v3(data: dict) -> dict:
    """v2 -> v3: Add North Atlantic and South Seas regions to reputation state."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    standing = _require_dict(captain.get("standing") if captain.get("standing") is not None else {}, "standing")

    # Add new regions to regional_standing
    rs = _require_dict(standing.get("regional_standing") if standing.get("regional_standing") is not None else {}, "regional_standing")
    rs.setdefault("North Atlantic", 0)
    rs.setdefault("South Seas", 0)
    standing["regional_standing"] = rs

    # Add new regions to customs_heat
    ch = _require_dict(standing.get("customs_heat") if standing.get("customs_heat") is not None else {}, "customs_heat")
    ch.setdefault("North Atlantic", 0)
    ch.setdefault("South Seas", 0)
    standing["customs_heat"] = ch

    captain["standing"] = standing
    data["captain"] = captain
    data["version"] = 3
    return data


def _migrate_v3_to_v4(data: dict) -> dict:
    """v3 -> v4: Add cultural state tracking."""
    if "cultural_state" not in data:
        data["cultural_state"] = {
            "active_festivals": [],
            "regions_entered": [],
            "cultural_encounters": 0,
            "port_visits": {},
        }
    data["version"] = 4
    return data


# Ordered migration functions: (from_version, to_version, migrator)
def _migrate_v4_to_v5(data: dict) -> dict:
    """v4 -> v5: Add underworld standing and pirate state."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    standing = _require_dict(captain.get("standing") if captain.get("standing") is not None else {}, "standing")
    standing.setdefault("underworld_standing", {})
    standing.setdefault("underworld_heat", 0)
    captain["standing"] = standing
    data["captain"] = captain
    data.setdefault("pirate_state", {"encounters": [], "nemesis_id": None, "duels_won": 0, "duels_lost": 0})
    data["version"] = 5
    return data


def _migrate_v5_to_v6(data: dict) -> dict:
    """v5 -> v6: Add armor, melee weapons, weapon upgrades to combat gear. Add ship upgrades."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    gear = _require_dict(captain.get("combat_gear") if captain.get("combat_gear") is not None else {}, "combat_gear")
    gear.setdefault("armor", None)
    gear.setdefault("melee_weapon", None)
    gear.setdefault("weapon_upgrades", {})
    captain["combat_gear"] = gear
    ship = captain.get("ship")
    if ship is not None:
        _require_dict(ship, "ship").setdefault("upgrades", [])
    data["version"] = 6
    return data


def _migrate_v6_to_v7(data: dict) -> dict:
    """v6 -> v7: Evolve ship upgrades from list[str] to list[dict] with upgrade_slots."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    ship = captain.get("ship")
    if ship is not None:
        ship = _require_dict(ship, "ship")
        old_upgrades = _require_list(ship.get("upgrades", []), "ship.upgrades")
        if old_upgrades and isinstance(old_upgrades[0], str):
            ship["upgrades"] = [
                {"upgrade_id": _require_str(uid, "upgrade_id"), "installed_day": 0}
                for uid in old_upgrades
            ]
        ship.setdefault("upgrade_slots", 2)
    data["version"] = 7
    return data


def _migrate_v7_to_v8(data: dict) -> dict:
    """v7 -> v8: Add fleet to captain."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    captain.setdefault("fleet", [])
    data["version"] = 8
    return data


def _migrate_v8_to_v9(data: dict) -> dict:
    """v8 -> v9: Add crew roster to ships."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    ship = captain.get("ship")
    if ship is not None:
        ship = _require_dict(ship, "ship")
        crew_count = ship.get("crew", 0)
        ship.setdefault("roster", {
            "sailors": crew_count, "gunners": 0, "navigators": 0,
            "surgeons": 0, "marines": 0, "quartermasters": 0,
        })
    # Also add roster to fleet ships
    for owned in _require_list(captain.get("fleet", []), "fleet"):
        owned = _require_dict(owned, "fleet_entry")
        fleet_ship = owned.get("ship")
        if fleet_ship is not None:
            fleet_ship = _require_dict(fleet_ship, "fleet_ship")
            fc = fleet_ship.get("crew", 0)
            fleet_ship.setdefault("roster", {
                "sailors": fc, "gunners": 0, "navigators": 0,
                "surgeons": 0, "marines": 0, "quartermasters": 0,
            })
    data["version"] = 9
    return data


_MIGRATIONS = [
    (1, 2, _migrate_v1_to_v2),
    (2, 3, _migrate_v2_to_v3),
    (3, 4, _migrate_v3_to_v4),
    (4, 5, _migrate_v4_to_v5),
    (5, 6, _migrate_v5_to_v6),
    (6, 7, _migrate_v6_to_v7),
    (7, 8, _migrate_v7_to_v8),
    (8, 9, _migrate_v8_to_v9),
]


def _migrate_v9_to_v10(data: dict) -> dict:
    """v9 -> v10: Add morale to ships."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    ship = captain.get("ship")
    if ship is not None:
        _require_dict(ship, "ship").setdefault("morale", 50)
    for owned in _require_list(captain.get("fleet", []), "fleet"):
        owned = _require_dict(owned, "fleet_entry")
        fleet_ship = owned.get("ship")
        if fleet_ship is not None:
            _require_dict(fleet_ship, "fleet_ship").setdefault("morale", 50)
    data["version"] = 10
    return data


# Add v9->v10 and v10->v11 to migration chain
_MIGRATIONS.append((9, 10, _migrate_v9_to_v10))


def _migrate_v10_to_v11(data: dict) -> dict:
    """v10 -> v11: Add officers to ships."""
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    ship = captain.get("ship")
    if ship is not None:
        _require_dict(ship, "ship").setdefault("officers", [])
    for owned in _require_list(captain.get("fleet", []), "fleet"):
        owned = _require_dict(owned, "fleet_entry")
        fleet_ship = owned.get("ship")
        if fleet_ship is not None:
            _require_dict(fleet_ship, "fleet_ship").setdefault("officers", [])
    data["version"] = 11
    return data


_MIGRATIONS.append((10, 11, _migrate_v10_to_v11))


def _migrate_v11_to_v12(data: dict) -> dict:
    """v11 -> v12: Add recent_events to voyage, breach tracking, bounty fields."""
    voyage = data.get("voyage")
    if voyage is not None:
        _require_dict(voyage, "voyage").setdefault("recent_events", [])
    # Future phases will add more fields here with safe defaults
    captain = _require_dict(data.get("captain") if data.get("captain") is not None else {}, "captain")
    captain.setdefault("breach_records", [])
    captain.setdefault("wanted_level", 0)
    captain.setdefault("deferred_fees", [])
    captain.setdefault("active_bounties", [])
    captain.setdefault("claimed_bounties", [])
    data["captain"] = captain
    pirates = data.setdefault("pirate_state", {})
    if not isinstance(pirates, dict):
        pirates = {}
        data["pirate_state"] = pirates
    pirates.setdefault("bounty_board", [])
    data["version"] = 12
    return data


_MIGRATIONS.append((11, 12, _migrate_v11_to_v12))


def migrate_save(data: dict) -> dict:
    """Apply all necessary migrations to bring save data to current version.

    Returns migrated data dict. Raises ValueError if version is unsupported.
    """
    _require_dict(data, "save root")
    version = data.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int):
        raise TypeError(f"Save version must be an integer, got {type(version).__name__}")
    if version == CURRENT_SAVE_VERSION:
        return data
    if version > CURRENT_SAVE_VERSION:
        raise SaveVersionError(
            f"Save file version {version} is newer than supported "
            f"version {CURRENT_SAVE_VERSION}. Update Portlight to load this save."
        )

    for from_v, to_v, fn in _MIGRATIONS:
        if version == from_v:
            data = fn(data)
            version = to_v

    if version != CURRENT_SAVE_VERSION:
        raise SaveVersionError(
            f"Migration chain broken: reached version {version}, "
            f"expected {CURRENT_SAVE_VERSION}"
        )
    return data


def _ship_to_dict(ship: Ship) -> dict:
    return {
        "template_id": ship.template_id,
        "name": ship.name,
        "hull": ship.hull,
        "hull_max": ship.hull_max,
        "cargo_capacity": ship.cargo_capacity,
        "speed": ship.speed,
        "crew": ship.crew,
        "crew_max": ship.crew_max,
        "cannons": getattr(ship, "cannons", 0),
        "maneuver": getattr(ship, "maneuver", 0.5),
        "upgrades": [
            {"upgrade_id": u.upgrade_id, "installed_day": u.installed_day}
            for u in (ship.upgrades or [])
        ],
        "upgrade_slots": getattr(ship, "upgrade_slots", 2),
        "roster": {
            "sailors": ship.roster.sailors,
            "gunners": ship.roster.gunners,
            "navigators": ship.roster.navigators,
            "surgeons": ship.roster.surgeons,
            "marines": ship.roster.marines,
            "quartermasters": ship.roster.quartermasters,
        } if hasattr(ship, "roster") else None,
        "morale": getattr(ship, "morale", 50),
        "officers": [
            {"name": o.name, "role": o.role.value if hasattr(o.role, 'value') else o.role,
             "experience": o.experience, "origin_port": o.origin_port, "trait": o.trait}
            for o in (ship.officers if hasattr(ship, "officers") else [])
        ],
    }


def _ship_from_dict(d: dict) -> Ship:
    d = dict(_require_dict(d, "ship"))
    # Derive cannons/maneuver from template if not in save data (migration)
    if "cannons" not in d or "maneuver" not in d:
        from portlight.content.ships import SHIPS
        tpl_id = d.get("template_id", "")
        template = SHIPS.get(tpl_id) if isinstance(tpl_id, str) else None
        d.setdefault("cannons", template.cannons if template else 0)
        d.setdefault("maneuver", template.maneuver if template else 0.5)
    # Deserialize upgrades from dicts to InstalledUpgrade objects
    raw_upgrades = _require_list(d.pop("upgrades", []), "ship.upgrades")
    upgrades = []
    for item in raw_upgrades:
        if isinstance(item, dict):
            upgrades.append(InstalledUpgrade(**item))
        elif isinstance(item, str):
            upgrades.append(InstalledUpgrade(upgrade_id=item, installed_day=0))
        else:
            raise TypeError(f"Invalid ship upgrade entry: {type(item).__name__}")
    d["upgrades"] = upgrades
    d.setdefault("upgrade_slots", 2)
    # Deserialize roster
    raw_roster = d.pop("roster", None)
    if raw_roster is not None:
        roster = CrewRoster(**_require_dict(raw_roster, "ship.roster"))
    else:
        # Legacy: create roster with all current crew as sailors
        roster = CrewRoster(sailors=d.get("crew", 0))
    d["roster"] = roster
    d.setdefault("morale", 50)
    # Deserialize officers
    from portlight.engine.models import CrewRole, Officer
    raw_officers = _require_list(d.pop("officers", []), "ship.officers")
    officers = []
    for o in raw_officers:
        o = _require_dict(o, "officer")
        role = _try_enum(CrewRole, o.get("role", "sailor"), CrewRole.SAILOR)
        officers.append(Officer(
            name=_require_str(o.get("name", "Unknown"), "officer.name"),
            role=role,
            experience=_require_int(o.get("experience", 0), "officer.experience"),
            origin_port=_require_str(o.get("origin_port", ""), "officer.origin_port"),
            trait=_require_str(o.get("trait", ""), "officer.trait"),
        ))
    d["officers"] = officers
    return Ship(**d)


def _incident_to_dict(inc: ReputationIncident) -> dict:
    return {
        "day": inc.day,
        "port_id": inc.port_id,
        "region": inc.region,
        "incident_type": inc.incident_type,
        "description": inc.description,
        "heat_delta": inc.heat_delta,
        "standing_delta": inc.standing_delta,
        "trust_delta": inc.trust_delta,
    }


def _incident_from_dict(d: dict) -> ReputationIncident:
    return ReputationIncident(**_require_dict(d, "incident"))


def _reputation_to_dict(rep: ReputationState) -> dict:
    return {
        "regional_standing": rep.regional_standing,
        "port_standing": rep.port_standing,
        "customs_heat": rep.customs_heat,
        "commercial_trust": rep.commercial_trust,
        "recent_incidents": [_incident_to_dict(i) for i in rep.recent_incidents],
        "underworld_standing": rep.underworld_standing,
        "underworld_heat": rep.underworld_heat,
    }


def _reputation_from_dict(d: dict) -> ReputationState:
    d = _require_dict(d, "standing")
    incidents = [_incident_from_dict(i) for i in _require_list(d.get("recent_incidents", []), "recent_incidents")]
    # Ensure all 5 regions exist (migration from 3-region saves)
    default_standing = {"Mediterranean": 0, "North Atlantic": 0, "West Africa": 0, "East Indies": 0, "South Seas": 0}
    default_heat = {"Mediterranean": 0, "North Atlantic": 0, "West Africa": 0, "East Indies": 0, "South Seas": 0}
    standing = {**default_standing, **_require_dict(d.get("regional_standing", {}), "regional_standing")}
    heat = {**default_heat, **_require_dict(d.get("customs_heat", {}), "customs_heat")}
    return ReputationState(
        regional_standing=standing,
        port_standing=_require_dict(d.get("port_standing", {}), "port_standing"),
        customs_heat=heat,
        commercial_trust=_require_int(d.get("commercial_trust", 0), "commercial_trust"),
        recent_incidents=incidents,
        underworld_standing=_require_dict(d.get("underworld_standing", {}), "underworld_standing"),
        underworld_heat=_require_int(d.get("underworld_heat", 0), "underworld_heat"),
    )


def _combat_gear_to_dict(gear: CombatGear) -> dict:
    return {
        "firearm": gear.firearm,
        "firearm_ammo": gear.firearm_ammo,
        "throwing_weapons": gear.throwing_weapons,
        "mechanical_weapon": gear.mechanical_weapon,
        "mechanical_ammo": gear.mechanical_ammo,
        "armor": gear.armor,
        "melee_weapon": gear.melee_weapon,
        "weapon_upgrades": gear.weapon_upgrades,
        "weapon_quality": gear.weapon_quality,
        "weapon_usage": gear.weapon_usage,
        "weapon_provenance": _provenance_dict_to_save(gear.weapon_provenance),
    }


def _provenance_dict_to_save(prov_dict: dict) -> dict:
    """Serialize weapon provenance dict for save."""
    from portlight.engine.weapon_provenance import WeaponProvenance
    result = {}
    for wid, prov in prov_dict.items():
        if isinstance(prov, WeaponProvenance):
            result[wid] = {
                "weapon_id": prov.weapon_id,
                "acquired_port": prov.acquired_port,
                "acquired_day": prov.acquired_day,
                "acquired_region": prov.acquired_region,
                "kills": prov.kills,
                "named_kills": prov.named_kills,
                "epithet": prov.epithet,
                "custom_name": prov.custom_name,
                "times_recognized": prov.times_recognized,
            }
        else:
            result[wid] = prov  # already a dict
    return result


def _provenance_dict_from_save(data: dict) -> dict:
    """Deserialize weapon provenance from save."""
    from portlight.engine.weapon_provenance import WeaponProvenance
    data = _require_dict(data, "weapon_provenance")
    result = {}
    for wid, pd in data.items():
        pd = _require_dict(pd, "weapon_provenance_entry")
        result[wid] = WeaponProvenance(
            weapon_id=_require_str(pd.get("weapon_id", wid), "weapon_id"),
            acquired_port=_require_str(pd.get("acquired_port", ""), "acquired_port"),
            acquired_day=_require_int(pd.get("acquired_day", 0), "acquired_day"),
            acquired_region=_require_str(pd.get("acquired_region", ""), "acquired_region"),
            kills=_require_int(pd.get("kills", 0), "kills"),
            named_kills=_require_list(pd.get("named_kills", []), "named_kills"),
            epithet=pd.get("epithet"),
            custom_name=pd.get("custom_name"),
            times_recognized=_require_int(pd.get("times_recognized", 0), "times_recognized"),
        )
    return result


def _combat_gear_from_dict(d: dict) -> CombatGear:
    d = _require_dict(d, "combat_gear")
    return CombatGear(
        firearm=d.get("firearm"),
        firearm_ammo=_require_int(d.get("firearm_ammo", 0), "firearm_ammo"),
        throwing_weapons=_require_dict(d.get("throwing_weapons", {}), "throwing_weapons"),
        mechanical_weapon=d.get("mechanical_weapon"),
        mechanical_ammo=_require_int(d.get("mechanical_ammo", 0), "mechanical_ammo"),
        armor=d.get("armor"),
        melee_weapon=d.get("melee_weapon"),
        weapon_upgrades=_require_dict(d.get("weapon_upgrades", {}), "weapon_upgrades"),
        weapon_quality=_require_dict(d.get("weapon_quality", {}), "weapon_quality"),
        weapon_usage=_require_dict(d.get("weapon_usage", {}), "weapon_usage"),
        weapon_provenance=_provenance_dict_from_save(d.get("weapon_provenance", {})),
    )


def _injury_to_dict(inj: ActiveInjury) -> dict:
    return {
        "injury_id": inj.injury_id,
        "acquired_day": inj.acquired_day,
        "heal_remaining": inj.heal_remaining,
        "treated": inj.treated,
    }


def _injury_from_dict(d: dict) -> ActiveInjury:
    return ActiveInjury(**_require_dict(d, "injury"))


def _captain_to_dict(captain: Captain) -> dict:
    return {
        "name": captain.name,
        "captain_type": captain.captain_type,
        "silver": captain.silver,
        "reputation": captain.reputation,
        "ship": _ship_to_dict(captain.ship) if captain.ship else None,
        "cargo": [{
            "good_id": c.good_id, "quantity": c.quantity, "cost_basis": c.cost_basis,
            "acquired_port": c.acquired_port, "acquired_region": c.acquired_region,
            "acquired_day": c.acquired_day,
        } for c in captain.cargo],
        "provisions": captain.provisions,
        "day": captain.day,
        "standing": _reputation_to_dict(captain.standing),
        "learned_styles": captain.learned_styles,
        "active_style": captain.active_style,
        "combat_gear": _combat_gear_to_dict(captain.combat_gear),
        "injuries": [_injury_to_dict(i) for i in captain.injuries],
        "skills": captain.skills,
        "party": _party_to_dict(captain.party),
        "fleet": [_owned_ship_to_dict(o) for o in captain.fleet],
        "deferred_fees": captain.deferred_fees,
        "breach_records": captain.breach_records,
        "wanted_level": captain.wanted_level,
        "active_bounties": captain.active_bounties,
        "claimed_bounties": list(getattr(captain, "claimed_bounties", []) or []),
    }


def _party_to_dict(party_data) -> dict:
    """Serialize party state. Accepts either PartyState or raw dict."""
    from portlight.engine.companion_engine import PartyState
    if isinstance(party_data, PartyState):
        return {
            "companions": [
                {"companion_id": c.companion_id, "role_id": c.role_id,
                 "morale": c.morale, "joined_day": c.joined_day, "personality": c.personality}
                for c in party_data.companions
            ],
            "max_size": party_data.max_size,
            "departed": party_data.departed,
        }
    if isinstance(party_data, dict):
        return party_data  # already serialized
    return {"companions": [], "max_size": 2, "departed": []}


def _party_from_dict(d: dict):
    """Deserialize party state. Returns PartyState."""
    from portlight.engine.companion_engine import CompanionState, PartyState
    d = _require_dict(d, "party")
    companions = []
    for c in _require_list(d.get("companions", []), "party.companions"):
        c = _require_dict(c, "companion")
        companions.append(CompanionState(
            companion_id=_require_str(c["companion_id"], "companion_id"),
            role_id=_require_str(c["role_id"], "role_id"),
            morale=_require_int(c.get("morale", 70), "companion.morale"),
            joined_day=_require_int(c.get("joined_day", 0), "companion.joined_day"),
            personality=_require_str(c.get("personality", "pragmatic"), "companion.personality"),
        ))
    return PartyState(
        companions=companions,
        max_size=_require_int(d.get("max_size", 2), "party.max_size"),
        departed=_require_list(d.get("departed", []), "party.departed"),
    )


def _cargo_from_dict(c: dict) -> CargoItem:
    c = _require_dict(c, "cargo_item")
    return CargoItem(
        good_id=_require_str(c["good_id"], "cargo.good_id"),
        quantity=_require_int(c["quantity"], "cargo.quantity"),
        cost_basis=_require_int(c.get("cost_basis", 0), "cargo.cost_basis"),
        acquired_port=_require_str(c.get("acquired_port", ""), "cargo.acquired_port"),
        acquired_region=_require_str(c.get("acquired_region", ""), "cargo.acquired_region"),
        acquired_day=_require_int(c.get("acquired_day", 0), "cargo.acquired_day"),
    )


def _captain_from_dict(d: dict) -> Captain:
    d = _require_dict(d, "captain")
    standing = _reputation_from_dict(d["standing"]) if d.get("standing") is not None else ReputationState()
    gear = _combat_gear_from_dict(d["combat_gear"]) if d.get("combat_gear") is not None else CombatGear()
    injuries = [_injury_from_dict(i) for i in _require_list(d.get("injuries", []), "captain.injuries")]
    claimed = d.get("claimed_bounties")
    claimed_list = list(_require_list(claimed, "claimed_bounties")) if claimed is not None else []
    return Captain(
        name=_require_str(d["name"], "captain.name"),
        captain_type=_require_str(d.get("captain_type", "merchant"), "captain.captain_type"),
        silver=_require_int(d["silver"], "captain.silver"),
        reputation=_require_int(d.get("reputation", 0), "captain.reputation"),
        ship=_ship_from_dict(d["ship"]) if d.get("ship") is not None else None,
        cargo=[_cargo_from_dict(c) for c in _require_list(d.get("cargo", []), "captain.cargo")],
        provisions=_require_int(d["provisions"], "captain.provisions"),
        day=_require_int(d["day"], "captain.day"),
        standing=standing,
        learned_styles=_require_list(d.get("learned_styles", []), "captain.learned_styles"),
        active_style=d.get("active_style") if d.get("active_style") is None else _require_str(d["active_style"], "active_style"),
        combat_gear=gear,
        injuries=injuries,
        skills=_require_dict(d.get("skills", {}), "captain.skills"),
        party=_party_to_dict(_party_from_dict(d["party"])) if d.get("party") is not None else {"companions": [], "max_size": 2, "departed": []},
        fleet=[_owned_ship_from_dict(o) for o in _require_list(d.get("fleet", []), "captain.fleet")],
        deferred_fees=_require_list(d.get("deferred_fees", []), "captain.deferred_fees"),
        breach_records=_require_list(d.get("breach_records", []), "captain.breach_records"),
        wanted_level=_require_int(d.get("wanted_level", 0), "captain.wanted_level"),
        active_bounties=_require_list(d.get("active_bounties", []), "captain.active_bounties"),
        claimed_bounties=claimed_list,
    )


def _owned_ship_to_dict(owned: OwnedShip) -> dict:
    return {
        "ship": _ship_to_dict(owned.ship),
        "docked_port_id": owned.docked_port_id,
        "cargo": [{
            "good_id": c.good_id, "quantity": c.quantity, "cost_basis": c.cost_basis,
            "acquired_port": c.acquired_port, "acquired_region": c.acquired_region,
            "acquired_day": c.acquired_day,
        } for c in owned.cargo],
    }


def _owned_ship_from_dict(d: dict) -> OwnedShip:
    d = _require_dict(d, "owned_ship")
    return OwnedShip(
        ship=_ship_from_dict(d["ship"]),
        docked_port_id=_require_str(d["docked_port_id"], "docked_port_id"),
        cargo=[_cargo_from_dict(c) for c in _require_list(d.get("cargo", []), "owned_ship.cargo")],
    )


def _slot_to_dict(slot: MarketSlot) -> dict:
    return {
        "good_id": slot.good_id,
        "stock_current": slot.stock_current,
        "stock_target": slot.stock_target,
        "restock_rate": slot.restock_rate,
        "local_affinity": slot.local_affinity,
        "spread": slot.spread,
        "buy_price": slot.buy_price,
        "sell_price": slot.sell_price,
        "flood_penalty": slot.flood_penalty,
    }


def _slot_from_dict(d: dict) -> MarketSlot:
    return MarketSlot(**_require_dict(d, "market_slot"))


def _port_to_dict(port: Port) -> dict:
    return {
        "id": port.id,
        "name": port.name,
        "description": port.description,
        "region": port.region,
        "features": [f.value for f in port.features],
        "market": [_slot_to_dict(s) for s in port.market],
        "port_fee": port.port_fee,
        "provision_cost": port.provision_cost,
        "repair_cost": port.repair_cost,
        "crew_cost": port.crew_cost,
        "map_x": port.map_x,
        "map_y": port.map_y,
    }


def _port_from_dict(d: dict) -> Port:
    d = _require_dict(d, "port")
    return Port(
        id=_require_str(d["id"], "port.id"),
        name=_require_str(d["name"], "port.name"),
        description=_require_str(d["description"], "port.description"),
        region=_require_str(d["region"], "port.region"),
        features=[
            feat for feat in (
                _try_enum(PortFeature, f) for f in _require_list(d.get("features", []), "port.features")
            ) if feat is not None
        ],
        market=[_slot_from_dict(s) for s in _require_list(d.get("market", []), "port.market")],
        port_fee=_require_int(d.get("port_fee", 5), "port.port_fee"),
        provision_cost=_require_int(d.get("provision_cost", 2), "port.provision_cost"),
        repair_cost=_require_int(d.get("repair_cost", 3), "port.repair_cost"),
        crew_cost=_require_int(d.get("crew_cost", 5), "port.crew_cost"),
        map_x=_require_int(d.get("map_x", 0), "port.map_x"),
        map_y=_require_int(d.get("map_y", 0), "port.map_y"),
    )


def _voyage_to_dict(voyage: VoyageState) -> dict:
    return {
        "origin_id": voyage.origin_id,
        "destination_id": voyage.destination_id,
        "distance": voyage.distance,
        "progress": voyage.progress,
        "days_elapsed": voyage.days_elapsed,
        "status": voyage.status.value,
        "recent_events": voyage.recent_events,
    }


def _voyage_from_dict(d: dict) -> VoyageState:
    d = _require_dict(d, "voyage")
    return VoyageState(
        origin_id=_require_str(d["origin_id"], "voyage.origin_id"),
        destination_id=_require_str(d["destination_id"], "voyage.destination_id"),
        distance=_require_int(d["distance"], "voyage.distance"),
        progress=_require_int(d.get("progress", 0), "voyage.progress"),
        days_elapsed=_require_int(d.get("days_elapsed", 0), "voyage.days_elapsed"),
        status=_try_enum(VoyageStatus, d["status"], VoyageStatus.AT_SEA),
        recent_events=_require_list(d.get("recent_events", []), "voyage.recent_events"),
    )


def _receipt_to_dict(r: TradeReceipt) -> dict:
    return {
        "receipt_id": r.receipt_id,
        "captain_name": r.captain_name,
        "port_id": r.port_id,
        "good_id": r.good_id,
        "action": r.action.value,
        "quantity": r.quantity,
        "unit_price": r.unit_price,
        "total_price": r.total_price,
        "day": r.day,
        "timestamp": r.timestamp,
        "stock_before": r.stock_before,
        "stock_after": r.stock_after,
    }


def _receipt_from_dict(d: dict) -> TradeReceipt | None:
    d = _require_dict(d, "receipt")
    action = _try_enum(TradeAction, d.get("action"))
    if action is None:
        return None
    return TradeReceipt(
        receipt_id=_require_str(d["receipt_id"], "receipt.receipt_id"),
        captain_name=_require_str(d["captain_name"], "receipt.captain_name"),
        port_id=_require_str(d["port_id"], "receipt.port_id"),
        good_id=_require_str(d["good_id"], "receipt.good_id"),
        action=action,
        quantity=_require_int(d["quantity"], "receipt.quantity"),
        unit_price=_require_int(d["unit_price"], "receipt.unit_price"),
        total_price=_require_int(d["total_price"], "receipt.total_price"),
        day=_require_int(d["day"], "receipt.day"),
        timestamp=_require_str(d.get("timestamp", ""), "receipt.timestamp"),
        stock_before=_require_int(d.get("stock_before", 0), "receipt.stock_before"),
        stock_after=_require_int(d.get("stock_after", 0), "receipt.stock_after"),
    )


def _offer_to_dict(o: ContractOffer) -> dict:
    return {
        "id": o.id,
        "template_id": o.template_id,
        "family": o.family.value,
        "title": o.title,
        "description": o.description,
        "issuer_port_id": o.issuer_port_id,
        "destination_port_id": o.destination_port_id,
        "good_id": o.good_id,
        "quantity": o.quantity,
        "created_day": o.created_day,
        "deadline_day": o.deadline_day,
        "reward_silver": o.reward_silver,
        "bonus_reward": o.bonus_reward,
        "required_trust_tier": o.required_trust_tier,
        "required_standing": o.required_standing,
        "heat_ceiling": o.heat_ceiling,
        "inspection_modifier": o.inspection_modifier,
        "source_region": o.source_region,
        "source_port": o.source_port,
        "offer_reason": o.offer_reason,
        "tags": o.tags,
        "acceptance_window": o.acceptance_window,
    }


def _offer_from_dict(d: dict) -> ContractOffer | None:
    d = _require_dict(d, "contract_offer")
    family = _try_enum(ContractFamily, d.get("family"))
    if family is None:
        return None
    heat_ceiling = d.get("heat_ceiling")
    if heat_ceiling is not None:
        heat_ceiling = _require_int(heat_ceiling, "offer.heat_ceiling")
    source_region = d.get("source_region")
    if source_region is not None:
        source_region = _require_str(source_region, "offer.source_region")
    source_port = d.get("source_port")
    if source_port is not None:
        source_port = _require_str(source_port, "offer.source_port")
    return ContractOffer(
        id=_require_str(d["id"], "offer.id"),
        template_id=_require_str(d["template_id"], "offer.template_id"),
        family=family,
        title=_require_str(d["title"], "offer.title"),
        description=_require_str(d["description"], "offer.description"),
        issuer_port_id=_require_str(d["issuer_port_id"], "offer.issuer_port_id"),
        destination_port_id=_require_str(d["destination_port_id"], "offer.destination_port_id"),
        good_id=_require_str(d["good_id"], "offer.good_id"),
        quantity=_require_int(d["quantity"], "offer.quantity"),
        created_day=_require_int(d["created_day"], "offer.created_day"),
        deadline_day=_require_int(d["deadline_day"], "offer.deadline_day"),
        reward_silver=_require_int(d["reward_silver"], "offer.reward_silver"),
        bonus_reward=_require_int(d.get("bonus_reward", 0), "offer.bonus_reward"),
        required_trust_tier=_require_str(d.get("required_trust_tier", "unproven"), "offer.required_trust_tier"),
        required_standing=_require_int(d.get("required_standing", 0), "offer.required_standing"),
        heat_ceiling=heat_ceiling,
        inspection_modifier=float(_require_num(d.get("inspection_modifier", 0.0), "offer.inspection_modifier")),
        source_region=source_region,
        source_port=source_port,
        offer_reason=_require_str(d.get("offer_reason", ""), "offer.offer_reason"),
        tags=_require_list(d.get("tags", []), "offer.tags"),
        acceptance_window=_require_int(d.get("acceptance_window", 10), "offer.acceptance_window"),
    )


def _active_contract_to_dict(c: ActiveContract) -> dict:
    return {
        "offer_id": c.offer_id,
        "template_id": c.template_id,
        "family": c.family.value,
        "title": c.title,
        "accepted_day": c.accepted_day,
        "deadline_day": c.deadline_day,
        "destination_port_id": c.destination_port_id,
        "good_id": c.good_id,
        "required_quantity": c.required_quantity,
        "delivered_quantity": c.delivered_quantity,
        "reward_silver": c.reward_silver,
        "bonus_reward": c.bonus_reward,
        "source_region": c.source_region,
        "source_port": c.source_port,
        "inspection_modifier": c.inspection_modifier,
        "status": c.status.value,
    }


def _active_contract_from_dict(d: dict) -> ActiveContract | None:
    d = _require_dict(d, "active_contract")
    family = _try_enum(ContractFamily, d.get("family"), ContractFamily.PROCUREMENT)
    if family is None:
        return None
    source_region = d.get("source_region")
    if source_region is not None:
        source_region = _require_str(source_region, "active_contract.source_region")
    source_port = d.get("source_port")
    if source_port is not None:
        source_port = _require_str(source_port, "active_contract.source_port")
    return ActiveContract(
        offer_id=_require_str(d["offer_id"], "active_contract.offer_id"),
        template_id=_require_str(d["template_id"], "active_contract.template_id"),
        family=family,
        title=_require_str(d["title"], "active_contract.title"),
        accepted_day=_require_int(d["accepted_day"], "active_contract.accepted_day"),
        deadline_day=_require_int(d["deadline_day"], "active_contract.deadline_day"),
        destination_port_id=_require_str(d["destination_port_id"], "active_contract.destination_port_id"),
        good_id=_require_str(d["good_id"], "active_contract.good_id"),
        required_quantity=_require_int(d["required_quantity"], "active_contract.required_quantity"),
        delivered_quantity=_require_int(d.get("delivered_quantity", 0), "active_contract.delivered_quantity"),
        reward_silver=_require_int(d.get("reward_silver", 0), "active_contract.reward_silver"),
        bonus_reward=_require_int(d.get("bonus_reward", 0), "active_contract.bonus_reward"),
        source_region=source_region,
        source_port=source_port,
        inspection_modifier=float(_require_num(d.get("inspection_modifier", 0.0), "active_contract.inspection_modifier")),
        status=_try_enum(ContractStatus, d.get("status", "accepted"), ContractStatus.ACCEPTED),
    )


def _outcome_to_dict(o: ContractOutcome) -> dict:
    result = {
        "contract_id": o.contract_id,
        "outcome_type": o.outcome_type,
        "silver_delta": o.silver_delta,
        "trust_delta": o.trust_delta,
        "standing_delta": o.standing_delta,
        "heat_delta": o.heat_delta,
        "completion_day": o.completion_day,
        "summary": o.summary,
    }
    if o.family is not None:
        result["family"] = o.family.value
    return result


def _outcome_from_dict(d: dict) -> ContractOutcome:
    d = dict(_require_dict(d, "contract_outcome"))  # don't mutate caller's dict
    raw_family = d.pop("family", None)
    family = _try_enum(ContractFamily, raw_family) if raw_family else None
    return ContractOutcome(**d, family=family)


def _board_to_dict(board: ContractBoard) -> dict:
    return {
        "offers": [_offer_to_dict(o) for o in board.offers],
        "active": [_active_contract_to_dict(c) for c in board.active],
        "completed": [_outcome_to_dict(o) for o in board.completed],
        "last_refresh_day": board.last_refresh_day,
        "max_offers": board.max_offers,
    }


def _board_from_dict(d: dict) -> ContractBoard:
    d = _require_dict(d, "contract_board")
    return ContractBoard(
        offers=[o for o in (_offer_from_dict(x) for x in _require_list(d.get("offers", []), "contract_board.offers")) if o is not None],
        active=[c for c in (_active_contract_from_dict(x) for x in _require_list(d.get("active", []), "contract_board.active")) if c is not None],
        completed=[_outcome_from_dict(o) for o in _require_list(d.get("completed", []), "contract_board.completed")],
        last_refresh_day=_require_int(d.get("last_refresh_day", 0), "contract_board.last_refresh_day"),
        max_offers=_require_int(d.get("max_offers", 5), "contract_board.max_offers"),
    )


def _stored_lot_to_dict(lot: StoredLot) -> dict:
    return {
        "good_id": lot.good_id,
        "quantity": lot.quantity,
        "acquired_port": lot.acquired_port,
        "acquired_region": lot.acquired_region,
        "acquired_day": lot.acquired_day,
        "deposited_day": lot.deposited_day,
    }


def _stored_lot_from_dict(d: dict) -> StoredLot:
    return StoredLot(**_require_dict(d, "stored_lot"))


def _warehouse_to_dict(w: WarehouseLease) -> dict:
    return {
        "id": w.id,
        "port_id": w.port_id,
        "tier": w.tier.value,
        "capacity": w.capacity,
        "lease_cost": w.lease_cost,
        "upkeep_per_day": w.upkeep_per_day,
        "inventory": [_stored_lot_to_dict(lot) for lot in w.inventory],
        "opened_day": w.opened_day,
        "upkeep_paid_through": w.upkeep_paid_through,
        "active": w.active,
    }


def _warehouse_from_dict(d: dict) -> WarehouseLease:
    d = _require_dict(d, "warehouse")
    return WarehouseLease(
        id=_require_str(d["id"], "warehouse.id"),
        port_id=_require_str(d["port_id"], "warehouse.port_id"),
        tier=_try_enum(WarehouseTier, d.get("tier"), WarehouseTier.DEPOT),
        capacity=_require_int(d["capacity"], "warehouse.capacity"),
        lease_cost=_require_int(d.get("lease_cost", 0), "warehouse.lease_cost"),
        upkeep_per_day=_require_int(d.get("upkeep_per_day", 1), "warehouse.upkeep_per_day"),
        inventory=[_stored_lot_from_dict(lot) for lot in _require_list(d.get("inventory", []), "warehouse.inventory")],
        opened_day=_require_int(d.get("opened_day", 0), "warehouse.opened_day"),
        upkeep_paid_through=_require_int(d.get("upkeep_paid_through", 0), "warehouse.upkeep_paid_through"),
        active=bool(d.get("active", True)),
    )


def _broker_to_dict(b: BrokerOffice) -> dict:
    return {
        "region": b.region,
        "tier": b.tier.value,
        "opened_day": b.opened_day,
        "upkeep_paid_through": b.upkeep_paid_through,
        "active": b.active,
    }


def _broker_from_dict(d: dict) -> BrokerOffice:
    d = _require_dict(d, "broker")
    return BrokerOffice(
        region=_require_str(d["region"], "broker.region"),
        tier=_try_enum(BrokerTier, d.get("tier", "none"), BrokerTier.NONE),
        opened_day=_require_int(d.get("opened_day", 0), "broker.opened_day"),
        upkeep_paid_through=_require_int(d.get("upkeep_paid_through", 0), "broker.upkeep_paid_through"),
        active=bool(d.get("active", True)),
    )


def _license_to_dict(lic: OwnedLicense) -> dict:
    return {
        "license_id": lic.license_id,
        "purchased_day": lic.purchased_day,
        "upkeep_paid_through": lic.upkeep_paid_through,
        "active": lic.active,
    }


def _license_from_dict(d: dict) -> OwnedLicense:
    d = _require_dict(d, "license")
    return OwnedLicense(
        license_id=_require_str(d["license_id"], "license.license_id"),
        purchased_day=_require_int(d.get("purchased_day", 0), "license.purchased_day"),
        upkeep_paid_through=_require_int(d.get("upkeep_paid_through", 0), "license.upkeep_paid_through"),
        active=bool(d.get("active", True)),
    )


def _policy_to_dict(p: ActivePolicy) -> dict:
    return {
        "id": p.id,
        "spec_id": p.spec_id,
        "family": p.family.value,
        "scope": p.scope.value,
        "purchased_day": p.purchased_day,
        "coverage_pct": p.coverage_pct,
        "coverage_cap": p.coverage_cap,
        "premium_paid": p.premium_paid,
        "target_id": p.target_id,
        "claims_made": p.claims_made,
        "total_paid_out": p.total_paid_out,
        "active": p.active,
        "voyage_origin": p.voyage_origin,
        "voyage_destination": p.voyage_destination,
    }


def _policy_from_dict(d: dict) -> ActivePolicy | None:
    d = _require_dict(d, "policy")
    family = _try_enum(PolicyFamily, d.get("family"))
    scope = _try_enum(PolicyScope, d.get("scope"))
    if family is None or scope is None:
        return None
    return ActivePolicy(
        id=_require_str(d["id"], "policy.id"),
        spec_id=_require_str(d["spec_id"], "policy.spec_id"),
        family=family,
        scope=scope,
        purchased_day=_require_int(d.get("purchased_day", 0), "policy.purchased_day"),
        coverage_pct=float(_require_num(d.get("coverage_pct", 0.5), "policy.coverage_pct")),
        coverage_cap=_require_int(d.get("coverage_cap", 100), "policy.coverage_cap"),
        premium_paid=_require_int(d.get("premium_paid", 0), "policy.premium_paid"),
        target_id=_require_str(d.get("target_id", ""), "policy.target_id"),
        claims_made=_require_int(d.get("claims_made", 0), "policy.claims_made"),
        total_paid_out=_require_int(d.get("total_paid_out", 0), "policy.total_paid_out"),
        active=bool(d.get("active", True)),
        voyage_origin=_require_str(d.get("voyage_origin", ""), "policy.voyage_origin"),
        voyage_destination=_require_str(d.get("voyage_destination", ""), "policy.voyage_destination"),
    )


def _claim_to_dict(c: InsuranceClaim) -> dict:
    return {
        "policy_id": c.policy_id,
        "day": c.day,
        "incident_type": c.incident_type,
        "loss_value": c.loss_value,
        "payout": c.payout,
        "denied": c.denied,
        "denial_reason": c.denial_reason,
    }


def _claim_from_dict(d: dict) -> InsuranceClaim:
    return InsuranceClaim(**_require_dict(d, "claim"))


def _credit_to_dict(c: CreditState) -> dict:
    return {
        "tier": c.tier.value,
        "credit_limit": c.credit_limit,
        "outstanding": c.outstanding,
        "interest_accrued": c.interest_accrued,
        "last_interest_day": c.last_interest_day,
        "next_due_day": c.next_due_day,
        "defaults": c.defaults,
        "total_borrowed": c.total_borrowed,
        "total_repaid": c.total_repaid,
        "active": c.active,
    }


def _credit_from_dict(d: dict) -> CreditState:
    d = _require_dict(d, "credit")
    return CreditState(
        tier=_try_enum(CreditTier, d.get("tier", "none"), CreditTier.NONE),
        credit_limit=_require_int(d.get("credit_limit", 0), "credit.credit_limit"),
        outstanding=_require_int(d.get("outstanding", 0), "credit.outstanding"),
        interest_accrued=_require_int(d.get("interest_accrued", 0), "credit.interest_accrued"),
        last_interest_day=_require_int(d.get("last_interest_day", 0), "credit.last_interest_day"),
        next_due_day=_require_int(d.get("next_due_day", 0), "credit.next_due_day"),
        defaults=_require_int(d.get("defaults", 0), "credit.defaults"),
        total_borrowed=_require_int(d.get("total_borrowed", 0), "credit.total_borrowed"),
        total_repaid=_require_int(d.get("total_repaid", 0), "credit.total_repaid"),
        active=bool(d.get("active", False)),
    )


def _infra_to_dict(state: InfrastructureState) -> dict:
    d = {
        "warehouses": [_warehouse_to_dict(w) for w in state.warehouses],
        "brokers": [_broker_to_dict(b) for b in state.brokers],
        "licenses": [_license_to_dict(lic) for lic in state.licenses],
        "policies": [_policy_to_dict(p) for p in state.policies],
        "claims": [_claim_to_dict(c) for c in state.claims],
    }
    if state.credit is not None:
        d["credit"] = _credit_to_dict(state.credit)
    return d


def _infra_from_dict(d: dict) -> InfrastructureState:
    d = _require_dict(d, "infrastructure")
    credit = _credit_from_dict(d["credit"]) if d.get("credit") is not None else None
    return InfrastructureState(
        warehouses=[_warehouse_from_dict(w) for w in _require_list(d.get("warehouses", []), "infra.warehouses")],
        brokers=[_broker_from_dict(b) for b in _require_list(d.get("brokers", []), "infra.brokers")],
        licenses=[_license_from_dict(lic) for lic in _require_list(d.get("licenses", []), "infra.licenses")],
        policies=[p for p in (_policy_from_dict(x) for x in _require_list(d.get("policies", []), "infra.policies")) if p is not None],
        claims=[_claim_from_dict(c) for c in _require_list(d.get("claims", []), "infra.claims")],
        credit=credit,
    )


def _milestone_to_dict(m: MilestoneCompletion) -> dict:
    return {
        "milestone_id": m.milestone_id,
        "completed_day": m.completed_day,
        "evidence": m.evidence,
    }


def _milestone_from_dict(d: dict) -> MilestoneCompletion:
    d = _require_dict(d, "milestone")
    return MilestoneCompletion(
        milestone_id=_require_str(d["milestone_id"], "milestone_id"),
        completed_day=_require_int(d.get("completed_day", 0), "completed_day"),
        evidence=_require_str(d.get("evidence", ""), "evidence"),
    )


def _victory_completion_to_dict(vc: "VictoryCompletion") -> dict:  # noqa: F821
    return {
        "path_id": vc.path_id,
        "completion_day": vc.completion_day,
        "summary": vc.summary,
        "is_first": vc.is_first,
    }


def _victory_completion_from_dict(d: dict) -> "VictoryCompletion":  # noqa: F821
    from portlight.engine.campaign import VictoryCompletion
    d = _require_dict(d, "victory_completion")
    return VictoryCompletion(
        path_id=_require_str(d["path_id"], "path_id"),
        completion_day=_require_int(d.get("completion_day", 0), "completion_day"),
        summary=_require_str(d.get("summary", ""), "summary"),
        is_first=bool(d.get("is_first", False)),
    )


def _campaign_to_dict(state: CampaignState) -> dict:
    return {
        "completed": [_milestone_to_dict(m) for m in state.completed],
        "completed_paths": [_victory_completion_to_dict(vc) for vc in state.completed_paths],
    }


def _campaign_from_dict(d: dict) -> CampaignState:
    d = _require_dict(d, "campaign")
    return CampaignState(
        completed=[_milestone_from_dict(m) for m in _require_list(d.get("completed", []), "campaign.completed")],
        completed_paths=[_victory_completion_from_dict(vc) for vc in _require_list(d.get("completed_paths", []), "campaign.completed_paths")],
    )


def _narrative_to_dict(state: NarrativeState) -> dict:
    return {
        "fired": list(state.fired),
        "journal": [
            {"beat_id": j.beat_id, "day": j.day, "port_id": j.port_id, "region": j.region}
            for j in state.journal
        ],
    }


def _narrative_from_dict(d: dict) -> NarrativeState:
    d = _require_dict(d, "narrative")
    journal = []
    for j in _require_list(d.get("journal", []), "narrative.journal"):
        j = _require_dict(j, "journal_entry")
        journal.append(JournalEntry(
            beat_id=_require_str(j["beat_id"], "beat_id"),
            day=_require_int(j.get("day", 0), "day"),
            port_id=_require_str(j.get("port_id", ""), "port_id"),
            region=_require_str(j.get("region", ""), "region"),
        ))
    return NarrativeState(
        fired=_require_list(d.get("fired", []), "narrative.fired"),
        journal=journal,
    )


def _pirate_state_to_dict(state: PirateState) -> dict:
    result = {
        "encounters": [
            {"captain_id": e.captain_id, "faction_id": e.faction_id,
             "day": e.day, "outcome": e.outcome, "region": e.region}
            for e in state.encounters
        ],
        "nemesis_id": state.nemesis_id,
        "duels_won": state.duels_won,
        "duels_lost": state.duels_lost,
        "naval_victories": state.naval_victories,
        "naval_defeats": state.naval_defeats,
        "encounter_phase": state.encounter_phase,
        "encounter_state": state.encounter_state,
        "bounty_board": list(state.bounty_board),
    }
    if state.pending_duel is not None:
        pd = state.pending_duel
        result["pending_duel"] = {
            "captain_id": pd.captain_id, "captain_name": pd.captain_name,
            "faction_id": pd.faction_id, "personality": pd.personality,
            "strength": pd.strength, "region": pd.region,
        }
    # Captain memories — serialize the CaptainMemory objects
    if state.captain_memories:
        from portlight.engine.captain_memory import CaptainMemory
        memories_dict = {}
        for cid, mem in state.captain_memories.items():
            if isinstance(mem, CaptainMemory):
                memories_dict[cid] = {
                    "captain_id": mem.captain_id,
                    "relationship": {
                        "respect": mem.relationship.respect,
                        "fear": mem.relationship.fear,
                        "grudge": mem.relationship.grudge,
                        "familiarity": mem.relationship.familiarity,
                    },
                    "encounters": [{
                        "day": e.day, "region": e.region, "outcome": e.outcome,
                        "player_spared": e.player_spared, "player_used_firearm": e.player_used_firearm,
                        "crew_killed": e.crew_killed, "respect_delta": e.respect_delta,
                        "fear_delta": e.fear_delta, "grudge_delta": e.grudge_delta,
                        "familiarity_delta": e.familiarity_delta,
                    } for e in mem.encounters],
                    "last_seen_day": mem.last_seen_day,
                    "last_seen_region": mem.last_seen_region,
                    "times_spared": mem.times_spared,
                    "times_defeated_by_player": mem.times_defeated_by_player,
                    "times_defeated_player": mem.times_defeated_player,
                    "player_sank_their_ship": mem.player_sank_their_ship,
                }
            else:
                memories_dict[cid] = mem  # already dict (raw load)
        result["captain_memories"] = memories_dict
    return result


def _pirate_state_from_dict(d: dict) -> PirateState:
    d = _require_dict(d, "pirate_state")
    pd_data = d.get("pending_duel")
    pending = PendingDuel(**_require_dict(pd_data, "pending_duel")) if pd_data is not None else None
    # Deserialize captain memories
    from portlight.engine.captain_memory import CaptainMemory, CaptainRelationship, EncounterMemory
    raw_memories = _require_dict(d.get("captain_memories", {}), "captain_memories")
    captain_memories = {}
    for cid, md in raw_memories.items():
        md = _require_dict(md, "captain_memory")
        rel_d = _require_dict(md.get("relationship", {}), "captain_relationship")
        captain_memories[cid] = CaptainMemory(
            captain_id=_require_str(md.get("captain_id", cid), "captain_memory.captain_id"),
            relationship=CaptainRelationship(
                respect=_require_int(rel_d.get("respect", 0), "respect"),
                fear=_require_int(rel_d.get("fear", 0), "fear"),
                grudge=_require_int(rel_d.get("grudge", 0), "grudge"),
                familiarity=_require_int(rel_d.get("familiarity", 0), "familiarity"),
            ),
            encounters=[EncounterMemory(**_require_dict(e, "encounter_memory")) for e in _require_list(md.get("encounters", []), "encounters")],
            last_seen_day=_require_int(md.get("last_seen_day", 0), "last_seen_day"),
            last_seen_region=_require_str(md.get("last_seen_region", ""), "last_seen_region"),
            times_spared=_require_int(md.get("times_spared", 0), "times_spared"),
            times_defeated_by_player=_require_int(md.get("times_defeated_by_player", 0), "times_defeated_by_player"),
            times_defeated_player=_require_int(md.get("times_defeated_player", 0), "times_defeated_player"),
            player_sank_their_ship=bool(md.get("player_sank_their_ship", False)),
        )
    encounters = []
    for e in _require_list(d.get("encounters", []), "pirate_state.encounters"):
        e = _require_dict(e, "pirate_encounter")
        encounters.append(PirateEncounterRecord(
            captain_id=_require_str(e["captain_id"], "captain_id"),
            faction_id=_require_str(e["faction_id"], "faction_id"),
            day=_require_int(e["day"], "day"),
            outcome=_require_str(e["outcome"], "outcome"),
            region=_require_str(e.get("region", ""), "region"),
        ))
    nemesis = d.get("nemesis_id")
    if nemesis is not None:
        nemesis = _require_str(nemesis, "nemesis_id")
    return PirateState(
        encounters=encounters,
        nemesis_id=nemesis,
        duels_won=_require_int(d.get("duels_won", 0), "duels_won"),
        duels_lost=_require_int(d.get("duels_lost", 0), "duels_lost"),
        naval_victories=_require_int(d.get("naval_victories", 0), "naval_victories"),
        naval_defeats=_require_int(d.get("naval_defeats", 0), "naval_defeats"),
        pending_duel=pending,
        captain_memories=captain_memories,
        encounter_phase=_require_str(d.get("encounter_phase", ""), "encounter_phase"),
        encounter_state=_require_dict(d.get("encounter_state", {}), "encounter_state"),
        bounty_board=[
            item for item in _require_list(d.get("bounty_board", []), "bounty_board") if isinstance(item, dict)
        ],
    )


def _cultural_state_to_dict(state: CulturalState) -> dict:
    return {
        "active_festivals": [
            {"festival_id": af.festival_id, "port_id": af.port_id,
             "start_day": af.start_day, "end_day": af.end_day}
            for af in state.active_festivals
        ],
        "regions_entered": list(state.regions_entered),
        "cultural_encounters": state.cultural_encounters,
        "port_visits": dict(state.port_visits),
        "festivals_visited": state.festivals_visited,
    }


def _cultural_state_from_dict(d: dict) -> CulturalState:
    d = _require_dict(d, "cultural_state")
    festivals = []
    for af in _require_list(d.get("active_festivals", []), "active_festivals"):
        af = _require_dict(af, "active_festival")
        festivals.append(ActiveFestival(
            festival_id=_require_str(af["festival_id"], "festival_id"),
            port_id=_require_str(af["port_id"], "port_id"),
            start_day=_require_int(af["start_day"], "start_day"),
            end_day=_require_int(af["end_day"], "end_day"),
        ))
    return CulturalState(
        active_festivals=festivals,
        regions_entered=_require_list(d.get("regions_entered", []), "regions_entered"),
        cultural_encounters=_require_int(d.get("cultural_encounters", 0), "cultural_encounters"),
        port_visits=_require_dict(d.get("port_visits", {}), "port_visits"),
        festivals_visited=_require_int(d.get("festivals_visited", 0), "festivals_visited"),
    )


def _ledger_to_dict(ledger: ReceiptLedger) -> dict:
    return {
        "run_id": ledger.run_id,
        "receipts": [_receipt_to_dict(r) for r in ledger.receipts],
        "total_buys": ledger.total_buys,
        "total_sells": ledger.total_sells,
        "net_profit": ledger.net_profit,
    }


def _ledger_from_dict(d: dict) -> ReceiptLedger:
    d = _require_dict(d, "ledger")
    ledger = ReceiptLedger(
        run_id=_require_str(d.get("run_id", ""), "ledger.run_id"),
        total_buys=_require_int(d.get("total_buys", 0), "ledger.total_buys"),
        total_sells=_require_int(d.get("total_sells", 0), "ledger.total_sells"),
        net_profit=_require_int(d.get("net_profit", 0), "ledger.net_profit"),
    )
    ledger.receipts = [r for r in (_receipt_from_dict(x) for x in _require_list(d.get("receipts", []), "ledger.receipts")) if r is not None]
    return ledger


def world_to_dict(
    world: WorldState,
    ledger: ReceiptLedger | None = None,
    board: ContractBoard | None = None,
    infra: InfrastructureState | None = None,
    campaign: CampaignState | None = None,
    narrative: NarrativeState | None = None,
) -> dict:
    """Serialize full game state to a JSON-safe dict."""
    d = {
        "version": CURRENT_SAVE_VERSION,
        "captain": _captain_to_dict(world.captain),
        "ports": {pid: _port_to_dict(p) for pid, p in world.ports.items()},
        "routes": [
            {
                "port_a": r.port_a,
                "port_b": r.port_b,
                "distance": r.distance,
                "danger": r.danger,
                "min_ship_class": r.min_ship_class,
                "lore_name": r.lore_name,
                "lore": r.lore,
            }
            for r in world.routes
        ],
        "voyage": _voyage_to_dict(world.voyage) if world.voyage else None,
        "day": world.day,
        "seed": world.seed,
        "cultural_state": _cultural_state_to_dict(world.culture),
        "pirate_state": _pirate_state_to_dict(world.pirates),
        "ledger": _ledger_to_dict(ledger) if ledger else None,
        "contract_board": _board_to_dict(board) if board else None,
        "infrastructure": _infra_to_dict(infra) if infra else None,
    }
    if world.rng_state is not None:
        d["rng_state"] = world.rng_state
    if campaign is not None:
        d["campaign"] = _campaign_to_dict(campaign)
    if narrative is not None:
        d["narrative"] = _narrative_to_dict(narrative)
    return d


def _route_from_dict(d: dict) -> Route:
    d = _require_dict(d, "route")
    return Route(
        port_a=_require_str(d["port_a"], "route.port_a"),
        port_b=_require_str(d["port_b"], "route.port_b"),
        distance=_require_int(d["distance"], "route.distance"),
        danger=float(_require_num(d.get("danger", 0.1), "route.danger")),
        min_ship_class=_require_str(d.get("min_ship_class", "sloop"), "route.min_ship_class"),
        lore_name=_require_str(d.get("lore_name", ""), "route.lore_name"),
        lore=_require_str(d.get("lore", ""), "route.lore"),
    )


def _rng_state_from_dict(raw) -> list | None:
    if raw is None:
        return None
    items = _require_list(raw, "rng_state")
    if len(items) != 3:
        raise ValueError("rng_state must be a 3-element list")
    version = _require_int(items[0], "rng_state[0]")
    internal = [_require_int(v, "rng_state[1][]") for v in _require_list(items[1], "rng_state[1]")]
    gauss_next = None if items[2] is None else float(_require_num(items[2], "rng_state[2]"))
    return [version, internal, gauss_next]


def world_from_dict(d: dict) -> tuple[WorldState, ReceiptLedger, ContractBoard, InfrastructureState, CampaignState, NarrativeState]:
    """Deserialize game state from dict. Returns (world, ledger, board, infra, campaign, narrative)."""
    d = _require_dict(d, "world")
    culture = _cultural_state_from_dict(d["cultural_state"]) if d.get("cultural_state") is not None else CulturalState()
    pirates = _pirate_state_from_dict(d["pirate_state"]) if d.get("pirate_state") is not None else PirateState()
    ports_raw = _require_dict(d["ports"], "ports")
    routes_raw = _require_list(d["routes"], "routes")
    world = WorldState(
        captain=_captain_from_dict(d["captain"]),
        ports={_require_str(pid, "port_key"): _port_from_dict(p) for pid, p in ports_raw.items()},
        routes=[_route_from_dict(r) for r in routes_raw],
        voyage=_voyage_from_dict(d["voyage"]) if d.get("voyage") is not None else None,
        day=_require_int(d["day"], "world.day"),
        seed=_require_int(d.get("seed", 0), "world.seed"),
        culture=culture,
        pirates=pirates,
        rng_state=_rng_state_from_dict(d.get("rng_state")),
    )
    ledger = _ledger_from_dict(d["ledger"]) if d.get("ledger") is not None else ReceiptLedger()
    board = _board_from_dict(d["contract_board"]) if d.get("contract_board") is not None else ContractBoard()
    infra = _infra_from_dict(d["infrastructure"]) if d.get("infrastructure") is not None else InfrastructureState()
    campaign = _campaign_from_dict(d["campaign"]) if d.get("campaign") is not None else CampaignState()
    narrative = _narrative_from_dict(d["narrative"]) if d.get("narrative") is not None else NarrativeState()
    return world, ledger, board, infra, campaign, narrative


def save_game(
    world: WorldState,
    ledger: ReceiptLedger | None = None,
    board: ContractBoard | None = None,
    infra: InfrastructureState | None = None,
    campaign: CampaignState | None = None,
    narrative: NarrativeState | None = None,
    base_path: Path | None = None,
    slot: str = DEFAULT_SLOT,
) -> Path:
    """Save game state to JSON file. Returns path written."""
    base = base_path or Path(".")
    save_dir = base / SAVE_DIR
    save_dir.mkdir(parents=True, exist_ok=True)
    save_path = save_dir / save_filename(slot)
    data = world_to_dict(world, ledger, board, infra, campaign, narrative)
    save_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return save_path


def load_game(
    base_path: Path | None = None,
    slot: str = DEFAULT_SLOT,
) -> tuple[WorldState, ReceiptLedger, ContractBoard, InfrastructureState, CampaignState, NarrativeState] | None:
    """Load game state from JSON file. Returns None if no save exists or data is corrupt."""
    base = base_path or Path(".")
    save_dir = base / SAVE_DIR
    save_path = save_dir / save_filename(slot)

    # Auto-migrate legacy single-file save to default slot
    if not save_path.exists() and slot == DEFAULT_SLOT:
        legacy_path = save_dir / SAVE_FILE
        if legacy_path.exists():
            legacy_path.rename(save_path)

    if not save_path.is_file():
        return None
    try:
        data = json.loads(save_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return None
    try:
        data = migrate_save(data)
        return world_from_dict(data)
    except SaveVersionError:
        raise  # let version errors surface with their descriptive message
    except (KeyError, TypeError, ValueError):
        return None
