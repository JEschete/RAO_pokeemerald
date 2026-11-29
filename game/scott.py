"""Scott meeting checklist for "Teacher's Pet" and Scott's Battle Frontier reward.

VAR_SCOTT_STATE counts meetings; Scott's house pays 4 BP only when it equals 13.
Every condition below mirrors the scripts under
decomp_reference/pokeemerald/data/maps (the S.S. Tidal meeting never counts).
"""

from collections.abc import Callable
from dataclasses import dataclass, replace

from retroarch_overlay.core.contracts import MemoryReader
from retroarch_overlay.models import PanelAction, PanelRow, PanelSection

from .achievements import (
    REWARD_BY_REPUTATION_ACHIEVEMENT_ID,
    TEACHERS_PET_ACHIEVEMENT_ID,
)
from .memory import VARS_OFFSET, VARS_START


SCOTT_MEETING_TOTAL = 13

DONE = "done"
AVAILABLE = "available"
UPCOMING = "upcoming"
MISSED = "missed"
UNCERTAIN = "uncertain"

_STATUS_EMPHASIS = {
    DONE: "success",
    AVAILABLE: "warning",
    UPCOMING: "muted",
    MISSED: "danger",
    UNCERTAIN: "warning",
}
_STATUS_ORDER = {AVAILABLE: 0, UNCERTAIN: 1, MISSED: 2, UPCOMING: 3, DONE: 4}


@dataclass(frozen=True, slots=True)
class ScottMeeting:
    place: str
    hint: str
    status: str
    missable: bool = True
    ambiguity: str = ""

    @property
    def label(self) -> str:
        if self.status == AVAILABLE:
            return "GO NOW" if self.missable else "READY"
        return {
            DONE: "MET",
            UPCOMING: "LATER",
            MISSED: "MISSED",
            UNCERTAIN: "MET OR MISSED",
        }[self.status]

    @property
    def detail(self) -> str:
        if self.status == UNCERTAIN and self.ambiguity:
            return f"{self.hint} · {self.ambiguity}"
        return self.hint


def _talk(met: bool, *, reachable: bool, gone: bool) -> str:
    if met:
        return DONE
    if gone:
        return MISSED
    return AVAILABLE if reachable else UPCOMING


def _story(done: bool) -> str:
    return DONE if done else UPCOMING


def evaluate_scott_meetings(
    flag: Callable[[str], bool], var: Callable[[str], int]
) -> tuple[ScottMeeting, ...]:
    badge_1 = flag("FLAG_BADGE01_GET")
    badge_3 = flag("FLAG_BADGE03_GET")
    badge_6 = flag("FLAG_BADGE06_GET")
    fiery_path = flag("FLAG_LANDMARK_FIERY_PATH")
    museum_scene = flag("FLAG_ENABLE_SCOTT_MATCH_CALL")
    museum_state = var("VAR_SLATEPORT_OUTSIDE_MUSEUM_STATE")
    fortree_call = flag("FLAG_SCOTT_CALL_FORTREE_GYM")

    # The tent scene moves the museum var 2 -> 3, but Wattson's badge also forces 3.
    if not museum_scene:
        battle_tent = UPCOMING
    elif museum_state == 2:
        battle_tent = AVAILABLE
    elif museum_state >= 3:
        battle_tent = UNCERTAIN if badge_3 else DONE
    else:
        battle_tent = UPCOMING

    # Talking removes Mossdeep Scott, which sets his hide flag; the Space Center
    # battle (and Steven's Dive scene after it) set the same flag. The Rayquaza
    # call clears FLAG_DEFEATED_MAGMA_SPACE_CENTER, so use Steven's house state.
    if not flag("FLAG_HIDE_MOSSDEEP_CITY_SCOTT"):
        mossdeep = AVAILABLE if flag("FLAG_VISITED_MOSSDEEP_CITY") else UPCOMING
    elif var("VAR_STEVENS_HOUSE_STATE") != 0:
        mossdeep = UNCERTAIN
    else:
        mossdeep = DONE

    if badge_6 and not fortree_call:
        fortree = DONE
    else:
        fortree = AVAILABLE if fortree_call else UPCOMING

    # Entering Sidney's room sets the Ever Grande MET flag without counting it;
    # VAR_ELITE_4_STATE stays nonzero from that entry until the Hall of Fame.
    if flag("FLAG_MET_SCOTT_IN_EVERGRANDE"):
        entered_elite_four = flag("FLAG_SYS_GAME_CLEAR") or var("VAR_ELITE_4_STATE") != 0
        ever_grande = UNCERTAIN if entered_elite_four else DONE
    elif badge_6 and flag("FLAG_VISITED_EVER_GRANDE_CITY"):
        ever_grande = AVAILABLE
    else:
        ever_grande = UPCOMING

    return (
        ScottMeeting(
            "Petalburg City",
            "Story scene at the west exit toward Route 104",
            _talk(
                var("VAR_SCOTT_PETALBURG_ENCOUNTER") != 0,
                reachable=flag("FLAG_VISITED_PETALBURG_CITY"),
                gone=False,
            ),
            missable=False,
        ),
        ScottMeeting(
            "Rustboro Pokémon School · before Stone Badge",
            "Talk to Scott in the school before beating Roxanne",
            _talk(
                flag("FLAG_MET_SCOTT_RUSTBORO"),
                reachable=flag("FLAG_VISITED_RUSTBORO_CITY"),
                gone=badge_1,
            ),
        ),
        ScottMeeting(
            "Rustboro Pokémon School · after Stone Badge",
            "Talk to him again before Mr. Stone gives you the PokéNav",
            _talk(
                flag("FLAG_MET_SCOTT_AFTER_OBTAINING_STONE_BADGE"),
                reachable=badge_1,
                gone=flag("FLAG_HIDE_RUSTBORO_CITY_POKEMON_SCHOOL_SCOTT"),
            ),
        ),
        ScottMeeting(
            "Slateport · outside the Oceanic Museum",
            "Story scene after driving Team Aqua out of the museum",
            _story(museum_scene),
            missable=False,
        ),
        ScottMeeting(
            "Slateport · Battle Tent door",
            "Step in front of the Battle Tent door before beating Wattson",
            battle_tent,
            ambiguity="Wattson's badge also closes this scene",
        ),
        ScottMeeting(
            "Mauville City · after Wally",
            "Story scene after beating Wally outside the Gym",
            _story(flag("FLAG_DEFEATED_WALLY_MAUVILLE")),
            missable=False,
        ),
        ScottMeeting(
            "Verdanturf Battle Tent",
            "Talk to him after the Dynamo Badge, before entering Fiery Path",
            _talk(
                flag("FLAG_MET_SCOTT_IN_VERDANTURF"),
                reachable=badge_3,
                gone=badge_3 and flag("FLAG_HIDE_VERDANTURF_TOWN_SCOTT"),
            ),
        ),
        ScottMeeting(
            "Fallarbor Battle Tent",
            "Talk to him after Fiery Path, before Archie's scene in Meteor Falls",
            _talk(
                flag("FLAG_MET_SCOTT_IN_FALLARBOR"),
                reachable=fiery_path,
                gone=fiery_path and flag("FLAG_HIDE_FALLARBOR_TOWN_BATTLE_TENT_SCOTT"),
            ),
        ),
        ScottMeeting(
            "Route 119 · after the rival battle",
            "Story scene after your rival gives you HM02 Fly",
            _story(var("VAR_ROUTE119_STATE") >= 1),
            missable=False,
        ),
        ScottMeeting(
            "PokéNav call · after Feather Badge",
            "Rings automatically after 10 steps in a town or on a route",
            fortree,
            missable=False,
        ),
        ScottMeeting(
            "Lilycove · Cove Lily Motel 2F",
            "Talk to him before Team Aqua's submarine escape at Slateport Harbor",
            _talk(
                flag("FLAG_MET_SCOTT_IN_LILYCOVE"),
                reachable=flag("FLAG_VISITED_LILYCOVE_CITY"),
                gone=flag("FLAG_HIDE_LILYCOVE_MOTEL_SCOTT"),
            ),
        ),
        ScottMeeting(
            "Mossdeep City",
            "Talk to him outside before Team Magma's Space Center attack",
            mossdeep,
            ambiguity="the Space Center battle also removes him",
        ),
        ScottMeeting(
            "Ever Grande · Pokémon Center",
            "Talk to him inside the Pokémon Center before entering the Elite Four",
            ever_grande,
            ambiguity="entering the Elite Four also removes him",
        ),
    )


def reconcile_with_counter(
    meetings: tuple[ScottMeeting, ...], count: int
) -> tuple[ScottMeeting, ...]:
    """Resolve met-or-missed meetings when VAR_SCOTT_STATE leaves one answer."""
    uncertain = sum(meeting.status == UNCERTAIN for meeting in meetings)
    if not uncertain:
        return meetings
    unexplained = count - sum(meeting.status == DONE for meeting in meetings)
    if unexplained < 0:
        # The counter is below the meetings the flags prove; it can't settle anything.
        return meetings
    if unexplained == 0:
        resolved = MISSED
    elif unexplained >= uncertain:
        resolved = DONE
    else:
        return meetings
    return tuple(
        replace(meeting, status=resolved) if meeting.status == UNCERTAIN else meeting
        for meeting in meetings
    )


def scott_battle_points(count: int) -> int:
    if count == SCOTT_MEETING_TOTAL:
        return 4
    if count >= 9:
        return 3
    if count >= 6:
        return 2
    return 1


class ScottDashboard:
    def __init__(
        self, flag_ids: dict[str, int], variable_ids: dict[str, int]
    ) -> None:
        self._flag_ids = flag_ids
        self._variable_ids = variable_ids

    def section(
        self,
        memory: MemoryReader,
        save_block_1: int,
        flags: bytes,
        unlocked_ids: frozenset[int] = frozenset(),
    ) -> PanelSection | None:
        if {TEACHERS_PET_ACHIEVEMENT_ID, REWARD_BY_REPUTATION_ACHIEVEMENT_ID} <= unlocked_ids:
            return None

        def flag(name: str) -> bool:
            return self._flag(flags, name)

        def var(name: str) -> int:
            return self._variable(memory, save_block_1, name)

        count = var("VAR_SCOTT_STATE")
        meetings = reconcile_with_counter(evaluate_scott_meetings(flag, var), count)
        detected = sum(meeting.status == DONE for meeting in meetings)
        uncertain = sum(meeting.status == UNCERTAIN for meeting in meetings)
        missed = sum(meeting.status == MISSED for meeting in meetings)
        remaining = sum(meeting.status in {AVAILABLE, UPCOMING} for meeting in meetings)
        best = min(SCOTT_MEETING_TOTAL, count + remaining)

        if best < SCOTT_MEETING_TOTAL:
            outlook = f"Teacher's Pet no longer possible · {SCOTT_MEETING_TOTAL - best} short"
        elif count >= SCOTT_MEETING_TOTAL:
            outlook = "Every meeting done"
        else:
            outlook = "Teacher's Pet still possible"
        notes = [outlook]
        if count < detected:
            notes.append(
                f"Counter {count} is below the {detected} meetings found in flags; "
                "Scott's reward reads the counter"
            )
        elif uncertain:
            notes.append(
                f"Counter can't tell which: {count - detected} of {uncertain} met-or-missed counted"
            )
        elif count != detected:
            notes.append(f"Counter {count} vs {detected} detected meetings")
        summary = PanelRow(
            f"Scott {count}/{SCOTT_MEETING_TOTAL} · best possible {best}/{SCOTT_MEETING_TOTAL}",
            emphasis="danger" if best < SCOTT_MEETING_TOTAL else ("success" if count >= SCOTT_MEETING_TOTAL else ""),
            progress=min(1.0, count / SCOTT_MEETING_TOTAL),
            detail=" · ".join(notes),
        )

        rows = [summary]
        reward = self._reward_row(flag, count, best)
        if reward is not None:
            rows.append(reward)
        pending = sorted(
            (meeting for meeting in meetings if meeting.status != DONE),
            key=lambda meeting: _STATUS_ORDER[meeting.status],
        )
        rows.extend(self._meeting_row(meeting) for meeting in pending)

        details = [
            PanelRow(
                f"Meet Scott {SCOTT_MEETING_TOTAL} times · {missed} missed",
                emphasis="heading",
                detail="The S.S. Tidal meeting does not count",
            ),
            *(
                self._meeting_row(meeting, number)
                for number, meeting in enumerate(meetings, 1)
            ),
        ]
        next_meeting = next(
            (meeting for meeting in pending if meeting.status == AVAILABLE), None
        )
        return PanelSection(
            "RA · Teacher's Pet",
            tuple(rows),
            preview_limit=6,
            alert=any(
                meeting.status == AVAILABLE and meeting.missable for meeting in meetings
            ),
            actions=(
                PanelAction(
                    "OPEN SCOTT CHECKLIST",
                    "Scott meetings",
                    tuple(details),
                    key="scott-details",
                ),
            ),
            priority=14,
            role="goals",
            compact_rows=(summary,)
            if next_meeting is None
            else (summary, self._meeting_row(next_meeting)),
            key="scott",
        )

    @staticmethod
    def _meeting_row(meeting: ScottMeeting, number: int | None = None) -> PanelRow:
        prefix = f"{number}. " if number is not None else ""
        return PanelRow(
            f"{prefix}{meeting.label} · {meeting.place}",
            meeting.status == DONE,
            emphasis=_STATUS_EMPHASIS[meeting.status],
            detail="" if meeting.status == DONE else meeting.detail,
        )

    @staticmethod
    def _reward_row(
        flag: Callable[[str], bool], count: int, best: int
    ) -> PanelRow | None:
        if flag("FLAG_SCOTT_GIVES_BATTLE_POINTS"):
            return PanelRow("Scott's Battle Frontier BP reward claimed", True, emphasis="muted")
        if count == SCOTT_MEETING_TOTAL:
            return PanelRow(
                "Claim 4 BP at Scott's house in the Battle Frontier",
                emphasis="success",
            )
        if best >= SCOTT_MEETING_TOTAL and flag("FLAG_SYS_GAME_CLEAR"):
            return PanelRow(
                f"Don't claim Scott's BP yet · {scott_battle_points(count)} BP now, 4 BP at 13/13",
                emphasis="warning",
                detail="The reward is one-time; Reward by Reputation needs 4 BP",
            )
        return None

    def _variable(self, memory: MemoryReader, save_block_1: int, name: str) -> int:
        variable_id = self._variable_ids[name]
        return int.from_bytes(
            memory.read_memory(
                save_block_1 + VARS_OFFSET + (variable_id - VARS_START) * 2, 2
            ),
            "little",
        )

    def _flag(self, flags: bytes, name: str) -> bool:
        flag_id = self._flag_ids[name]
        return flag_id // 8 < len(flags) and bool(flags[flag_id // 8] & (1 << (flag_id % 8)))
