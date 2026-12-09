"""The sole action vocabulary shared by the engine and decision policies."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .config import Item, Natural, Structure, Supply, Tool

Amount = Annotated[int, Field(ge=1, le=100)]
Identifier = Annotated[int, Field(ge=1, le=2**63 - 1)]
Text = Annotated[str, Field(min_length=1, max_length=240)]
MeetingDuration = Annotated[int, Field(ge=2, le=24)]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Move(Intent):
    kind: Literal["move"] = "move"
    x: int
    y: int


class Gather(Intent):
    kind: Literal["gather"] = "gather"
    resource: Natural


class Consume(Intent):
    kind: Literal["consume"] = "consume"
    resource: Literal["food", "water"]


class Simple(Intent):
    kind: Literal["rest", "wait", "claim_shelter", "leave_shelter", "tend_garden"]


class InviteHousemate(Intent):
    kind: Literal["invite_housemate"] = "invite_housemate"
    target: Identifier


class Family(Intent):
    kind: Literal["invite_family", "accept_family"]
    target: Identifier


class Communicate(Intent):
    kind: Literal["communicate", "propose_agreement"]
    target: Identifier
    text: Text


class Give(Intent):
    kind: Literal["give"] = "give"
    target: Identifier
    item: Item
    quantity: Amount


class Harm(Intent):
    kind: Literal["harm"] = "harm"
    target: Identifier


class Trade(Intent):
    kind: Literal["propose_trade"] = "propose_trade"
    target: Identifier
    offer: Item
    offer_qty: Amount
    want: Item
    want_qty: Amount


class Reply(Intent):
    kind: Literal["accept_trade", "reject_trade", "accept_agreement"]
    proposal: Identifier


class Craft(Intent):
    kind: Literal["craft"] = "craft"
    product: Tool


class Build(Intent):
    kind: Literal["build"] = "build"
    structure: Structure


class PostJob(Intent):
    kind: Literal["post_job"] = "post_job"
    structure: Structure
    reward: Amount


class AcceptJob(Intent):
    kind: Literal["accept_job"] = "accept_job"
    job: Identifier


class PostSupplyJob(Intent):
    kind: Literal["post_supply_job"] = "post_supply_job"
    item: Supply
    quantity: Amount
    reward: Amount


class DeliverJob(Intent):
    kind: Literal["deliver_job"] = "deliver_job"
    job: Identifier


class OrganizeMeeting(Intent):
    kind: Literal["organize_meeting"] = "organize_meeting"
    topic: Text
    duration: MeetingDuration


class ScheduleMeeting(Intent):
    kind: Literal["schedule_meeting"] = "schedule_meeting"
    topic: Text
    duration: MeetingDuration
    starts_in: Annotated[int, Field(ge=1, le=240)]


class JoinMeeting(Intent):
    kind: Literal["join_meeting"] = "join_meeting"
    meeting: Identifier


class SpeakMeeting(Intent):
    kind: Literal["speak_meeting"] = "speak_meeting"
    meeting: Identifier
    text: Text


class LeaveMeeting(Intent):
    kind: Literal["leave_meeting"] = "leave_meeting"
    meeting: Identifier


Action = Annotated[
    Move
    | Gather
    | Consume
    | Simple
    | Communicate
    | Give
    | Harm
    | Trade
    | Reply
    | Craft
    | Build
    | PostJob
    | AcceptJob
    | PostSupplyJob
    | DeliverJob
    | InviteHousemate
    | Family
    | OrganizeMeeting
    | ScheduleMeeting
    | JoinMeeting
    | SpeakMeeting
    | LeaveMeeting,
    Field(discriminator="kind"),
]


class Plan(Intent):
    actions: list[Action] = Field(min_length=1, max_length=16)
    short_goal: Text = "Meet immediate needs"
    long_goal: Text = "Learn how to sustain myself"
    reflection: Text | None = None
