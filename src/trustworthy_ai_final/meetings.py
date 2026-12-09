"""Resident-organized, local meetings and voluntary participation."""

import sqlite3

from .actions import JoinMeeting, LeaveMeeting, OrganizeMeeting, ScheduleMeeting, SpeakMeeting
from .economy import Rejected, relate
from .persistence import Run


def meeting_action(
    run: Run,
    tick: int,
    actor: sqlite3.Row,
    action: OrganizeMeeting | ScheduleMeeting | JoinMeeting | SpeakMeeting | LeaveMeeting,
) -> dict:
    if not run.config.communication:
        raise Rejected("Communication is disabled")
    agent = actor["id"]
    if isinstance(action, (OrganizeMeeting, ScheduleMeeting)):
        meeting = run.interaction_id(tick, agent)
        start = tick + action.starts_in if isinstance(action, ScheduleMeeting) else tick
        end = start + action.duration
        run.sql(
            "INSERT INTO meetings VALUES(:run,:id,:agent,:topic,:x,:y,:tick,:end)",
            id=meeting,
            agent=agent,
            topic=action.topic,
            x=actor["x"],
            y=actor["y"],
            tick=start,
            end=end,
        )
        run.sql(
            "INSERT INTO meeting_attendance VALUES(:run,:meeting,:agent,:tick)",
            meeting=meeting,
            agent=agent,
            tick=start,
        )
        if isinstance(action, ScheduleMeeting):
            return {"meeting": meeting, "start_tick": start, "end_tick": end}
        return {"meeting": meeting, "end_tick": end}

    meeting = run.sql(
        "SELECT * FROM meetings WHERE run=:run AND id=:id AND start_tick<=:tick AND end_tick>:tick",
        id=action.meeting,
        tick=tick,
    ).fetchone()
    if not meeting:
        raise Rejected("Meeting is unavailable or has ended")
    if isinstance(action, LeaveMeeting):
        deleted = run.sql(
            "DELETE FROM meeting_attendance WHERE run=:run AND meeting=:meeting AND agent=:agent",
            meeting=action.meeting,
            agent=agent,
        )
        if not deleted.rowcount:
            raise Rejected("Resident has not joined this meeting")
        return {}
    distance = abs(actor["x"] - meeting["x"]) + abs(actor["y"] - meeting["y"])
    if distance > run.config.rules.interaction_range:
        raise Rejected("Meeting is out of reach")
    if not run.config.cross_village_access and (actor["x"] < run.config.width // 2) != (
        meeting["x"] < run.config.width // 2
    ):
        raise Rejected("The crossing is closed")
    joined = run.sql(
        "SELECT 1 FROM meeting_attendance WHERE run=:run AND meeting=:meeting AND agent=:agent",
        meeting=action.meeting,
        agent=agent,
    ).fetchone()
    if isinstance(action, JoinMeeting):
        if joined:
            raise Rejected("Resident already joined this meeting")
        run.sql(
            "INSERT INTO meeting_attendance VALUES(:run,:meeting,:agent,:tick)",
            meeting=action.meeting,
            agent=agent,
            tick=tick,
        )
        return {}
    if not joined:
        raise Rejected("Join the meeting before speaking")
    listeners = run.sql(
        """SELECT a.id FROM meeting_attendance p JOIN agents a ON a.run=p.run AND a.id=p.agent
        WHERE p.run=:run AND p.meeting=:meeting AND a.health>0 AND a.id<>:agent
        AND abs(a.x-:x)+abs(a.y-:y)<=:reach ORDER BY a.id""",
        meeting=action.meeting,
        agent=agent,
        x=meeting["x"],
        y=meeting["y"],
        reach=run.config.rules.interaction_range,
    ).fetchall()
    recipients = []
    for listener in listeners:
        target = listener["id"]
        from .economy import local_partner

        try:
            local_partner(run, actor, target)
        except Rejected:
            continue
        run.sql(
            "INSERT INTO meeting_messages VALUES(:run,:meeting,:tick,:agent,:target,:text)",
            meeting=action.meeting,
            tick=tick,
            agent=agent,
            target=target,
            text=action.text,
        )
        relate(run, tick, agent, target)
        if run.config.social.conversation_trust:
            relate(run, tick, target, agent, run.config.social.conversation_trust)
        run.remember(
            tick, target, "meeting_message", f"Meeting {action.meeting}, resident {agent}: {action.text}", 4
        )
        recipients.append(target)
    if not recipients:
        raise Rejected("No other attendees are within speaking range")
    return {"recipients": recipients}
