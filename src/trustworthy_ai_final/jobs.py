"""Local construction and supply contracts with reserved wages."""

import sqlite3

from .actions import AcceptJob, DeliverJob, PostJob, PostSupplyJob
from .config import Structure
from .economy import Rejected, change_stock, relate
from .persistence import Run


def job_escrow(run: Run) -> dict[int, int]:
    return dict(
        run.sql(
            """SELECT sponsor,sum(reward) FROM jobs WHERE run=:run AND status IN ('open','accepted')
            GROUP BY sponsor"""
        )
    )


def _site_job(run: Run, x: int, y: int, structure: Structure) -> sqlite3.Row | None:
    return run.sql(
        """SELECT * FROM jobs WHERE run=:run AND x=:x AND y=:y AND structure=:structure
        AND status IN ('open','accepted')""",
        x=x,
        y=y,
        structure=structure,
    ).fetchone()


def post_job(run: Run, tick: int, actor: sqlite3.Row, action: PostJob | PostSupplyJob) -> dict:
    if not run.config.civic_economy:
        raise Rejected("Paid jobs are unavailable in this run")
    agent, x, y = actor["id"], actor["x"], actor["y"]
    structure = action.structure if isinstance(action, PostJob) else None
    if structure and _site_job(run, x, y, structure):
        raise Rejected("A job is already posted for this structure at this tile")
    if isinstance(action, PostSupplyJob) and not run.config.expanded_world:
        raise Rejected("Supply jobs are unavailable in this run")
    change_stock(run, agent, "coin", -action.reward)
    job = run.interaction_id(tick, agent)
    expires = tick + 2 * run.config.ticks_per_day
    run.sql(
        """INSERT INTO jobs(run,id,sponsor,structure,item,quantity,x,y,reward,posted_tick,expires_tick,status)
        VALUES(:run,:id,:sponsor,:structure,:item,:quantity,:x,:y,:reward,:tick,:expires,'open')""",
        id=job,
        sponsor=agent,
        structure=structure,
        item=action.item if isinstance(action, PostSupplyJob) else None,
        quantity=action.quantity if isinstance(action, PostSupplyJob) else None,
        x=x,
        y=y,
        reward=action.reward,
        tick=tick,
        expires=expires,
    )
    return {"job": job, "expires_tick": expires}


def accept_job(run: Run, tick: int, actor: sqlite3.Row, action: AcceptJob) -> tuple[int, dict]:
    if not run.config.civic_economy:
        raise Rejected("Paid jobs are unavailable in this run")
    job = run.sql(
        """SELECT j.* FROM jobs j JOIN agents a ON a.run=j.run AND a.id=j.sponsor
        WHERE j.run=:run AND j.id=:id AND j.status='open' AND j.expires_tick>:tick AND a.health>0""",
        id=action.job,
        tick=tick,
    ).fetchone()
    if not job or job["sponsor"] == actor["id"]:
        raise Rejected("This job is unavailable to you")
    if abs(actor["x"] - job["x"]) + abs(actor["y"] - job["y"]) > run.config.rules.interaction_range:
        raise Rejected("The job site is out of reach")
    middle = run.config.width // 2
    if not run.config.cross_village_access and (actor["x"] < middle) != (job["x"] < middle):
        raise Rejected("The crossing is closed")
    run.sql(
        "UPDATE jobs SET worker=:agent,status='accepted' WHERE run=:run AND id=:id",
        agent=actor["id"],
        id=action.job,
    )
    terms = (
        {"item": job["item"], "quantity": job["quantity"]} if job["item"] else {"structure": job["structure"]}
    )
    return job["sponsor"], {**terms, "site": (job["x"], job["y"]), "reward": job["reward"]}


def _close_job(run: Run, tick: int, job: sqlite3.Row, status: str) -> None:
    run.sql(
        "UPDATE jobs SET status=:status,closed_tick=:tick WHERE run=:run AND id=:id",
        status=status,
        tick=tick,
        id=job["id"],
    )


def _refund(run: Run, tick: int, job: sqlite3.Row, status: str, reason: str) -> None:
    _close_job(run, tick, job, status)
    change_stock(run, job["sponsor"], "coin", job["reward"])
    run.event(
        tick,
        "job_refunded",
        job["sponsor"],
        job["worker"],
        job=job["id"],
        reward=job["reward"],
        reason=reason,
    )


def settle_construction(run: Run, tick: int, actor: sqlite3.Row, structure: Structure) -> dict:
    job = _site_job(run, actor["x"], actor["y"], structure)
    if not job:
        return {}
    agent = actor["id"]
    if job["expires_tick"] <= tick:
        _refund(run, tick, job, "expired", "Deadline passed")
        return {}
    if job["worker"] != agent:
        _refund(run, tick, job, "cancelled", "Someone else completed the structure")
        return {}
    return _pay_job(run, tick, agent, job, structure)


def deliver_job(run: Run, tick: int, actor: sqlite3.Row, action: DeliverJob) -> tuple[int, dict]:
    job = run.sql(
        """SELECT j.* FROM jobs j JOIN agents s ON s.run=j.run AND s.id=j.sponsor
        WHERE j.run=:run AND j.id=:id AND j.status='accepted' AND j.worker=:agent
        AND j.item IS NOT NULL AND j.expires_tick>:tick AND s.health>0""",
        id=action.job,
        agent=actor["id"],
        tick=tick,
    ).fetchone()
    if not job:
        raise Rejected("You have no active supply job with that ID")
    if (actor["x"], actor["y"]) != (job["x"], job["y"]):
        raise Rejected("Deliver the goods at the job site")
    item, quantity, sponsor = job["item"], job["quantity"], job["sponsor"]
    change_stock(run, actor["id"], item, -quantity)
    change_stock(run, sponsor, item, quantity)
    payment = _pay_job(run, tick, actor["id"], job, f"{item.replace('_', ' ')} delivery")
    return sponsor, {"item": item, "quantity": quantity, **payment}


def _pay_job(run: Run, tick: int, agent: int, job: sqlite3.Row, description: str) -> dict:
    sponsor = job["sponsor"]
    _close_job(run, tick, job, "completed")
    change_stock(run, agent, "coin", job["reward"])
    for source, target in ((sponsor, agent), (agent, sponsor)):
        relate(run, tick, source, target, run.config.social.consent_trust, 1)
    run.remember(tick, sponsor, "job_paid", f"Resident {agent} completed your {description} job.", 5)
    return {"job": job["id"], "paid_coins": job["reward"], "sponsor": sponsor}


def close_stale_jobs(run: Run, tick: int) -> None:
    for job in run.sql(
        """SELECT j.*,s.health AS sponsor_health,w.health AS worker_health FROM jobs j
        JOIN agents s ON s.run=j.run AND s.id=j.sponsor
        LEFT JOIN agents w ON w.run=j.run AND w.id=j.worker
        WHERE j.run=:run AND j.status IN ('open','accepted')
        AND (j.expires_tick<=:tick OR s.health=0 OR w.health=0) ORDER BY j.id""",
        tick=tick,
    ).fetchall():
        if job["expires_tick"] <= tick:
            _refund(run, tick, job, "expired", "Deadline passed")
        elif not job["sponsor_health"]:
            _refund(run, tick, job, "cancelled", "Sponsor died")
        else:
            run.sql("UPDATE jobs SET status='open',worker=NULL WHERE run=:run AND id=:id", id=job["id"])
            run.event(tick, "job_reopened", job["sponsor"], job["worker"], job=job["id"])
