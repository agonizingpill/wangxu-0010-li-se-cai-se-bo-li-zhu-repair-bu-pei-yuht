"""Rank beads by whole-panel held-out color miss and run the supplemental calibration panel."""
import numpy as np
from fastapi import APIRouter, Depends
from psycopg.types.json import Jsonb

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain.contracts import Medium, ReadingIn, SupplementIn
from domain.coupons import samples
from domain.estimator import NEIGHBORS, feature, holdout_residuals
from domain.stock import inventory

router = APIRouter(prefix="/adhesive-coupons", tags=["Supplemental calibration"])
PANEL_SIZE = 5


def calibrated(conn, medium):
    return {row["bead_code"] for row in conn.execute("""
        SELECT DISTINCT r.bead_code FROM calibration_readings r
        JOIN calibration_followups f ON f.id=r.followup_id WHERE f.medium=%s
        """, (medium,)).fetchall()}


def rank_uncalibrated(rows, beads, calibrated_codes):
    """Score uncalibrated beads by the held-out miss of their nearest dry-color coupons."""
    selected, residuals = holdout_residuals(rows)
    if len(selected) <= NEIGHBORS:
        raise DomainError(409, "Too few mock observations to estimate spare-bead risk")
    vectors = np.array([feature(row) for row in selected], dtype=float)
    residuals = np.array(residuals, dtype=float)
    ranking = []
    for bead in beads:
        if bead["code"] in calibrated_codes:
            continue
        query = np.array(feature(bead), dtype=float)
        distance = np.linalg.norm(vectors - query, axis=1)
        nearest = np.argsort(distance, kind="stable")[:NEIGHBORS]
        weights = 1 / np.maximum(distance[nearest], 1e-9)
        estimate = float(weights @ residuals[nearest] / weights.sum())
        ranking.append({
            "bead_code": bead["code"],
            "estimated_color_error_d76": round(estimate, 4),
            "nearest_coupon": selected[int(nearest[0])]["code"],
        })
    ranking.sort(key=lambda row: (-row["estimated_color_error_d76"], row["bead_code"]))
    return ranking


def risk_ranking(conn, medium):
    rows = samples(conn, medium)
    if not rows:
        raise DomainError(409, "No mock observations recorded for this medium")
    return rank_uncalibrated(rows, inventory(conn, 500), calibrated(conn, medium))


def choose_beads(conn, medium, requested):
    ranking = risk_ranking(conn, medium)
    if requested is None:
        if len(ranking) < PANEL_SIZE:
            raise DomainError(409, "Fewer than five uncalibrated spare beads are available")
        return ranking, [row["bead_code"] for row in ranking[:PANEL_SIZE]]
    allowed = {row["bead_code"] for row in ranking}
    if len(set(requested)) != PANEL_SIZE or any(code not in allowed for code in requested):
        raise DomainError(409, "Selected spare beads must be five uncalibrated beads with a risk estimate")
    return ranking, requested


def open_followup(conn, medium=None, *, lock=False):
    query = "SELECT * FROM calibration_followups WHERE status='open'"
    params = ()
    if medium is not None:
        query += " AND medium=%s"
        params = (medium.value,)
    query += " ORDER BY id LIMIT 1"
    return conn.execute(query + (" FOR UPDATE" if lock else ""), params).fetchone()


def missing_codes(conn, followup):
    done = {row["bead_code"] for row in conn.execute(
        "SELECT bead_code FROM calibration_readings WHERE followup_id=%s", (followup["id"],)).fetchall()}
    return [code for code in followup["required_bead_codes"] if code not in done]


def readings(conn, followup_id):
    return conn.execute("""
        SELECT bead_code,cured_r,cured_g,cured_b FROM calibration_readings
        WHERE followup_id=%s ORDER BY bead_code
        """, (followup_id,)).fetchall()


def detail(conn, followup):
    return {
        "followup_id": followup["id"],
        "medium": followup["medium"],
        "status": followup["status"],
        "panel": f"SUPP-{followup['id']}",
        "required_bead_codes": list(followup["required_bead_codes"]),
        "selection_evidence": followup["selection_evidence"],
        "collected": followup["reading_count"],
        "missing": missing_codes(conn, followup),
        "readings": readings(conn, followup["id"]),
        "created_at": followup["created_at"],
        "completed_at": followup["completed_at"],
    }


def claim(conn, body, actor):
    """One bench: an open panel is resumed as-is, and a duplicate submit returns the same panel."""
    empties = conn.execute("""
        SELECT id FROM calibration_followups WHERE status='open'
        """).fetchall()
    if empties:
        panel = conn.execute("SELECT * FROM calibration_followups WHERE id=%s",
                             (empties[0]["id"],)).fetchone()
        if panel["medium"] != body.medium.value:
            raise DomainError(409, f"Bench holds an open {panel['medium']} panel")
        return detail(conn, panel)
    ranking, codes = choose_beads(conn, body.medium, body.bead_codes)
    evidence = [row for row in ranking if row["bead_code"] in set(codes)]
    panel = conn.execute("""
        INSERT INTO calibration_followups(medium,panels,panel_prefix,required_bead_codes,
                                          selection_evidence,created_by)
        VALUES (%s,1,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING *
        """, (body.medium.value, "SUPP", codes, Jsonb(evidence), actor["id"])).fetchone()
    if panel is None:
        panel = conn.execute("SELECT * FROM calibration_followups WHERE status='open' ORDER BY id LIMIT 1").fetchone()
        if panel is None or panel["medium"] != body.medium.value:
            raise DomainError(409, "Bench is occupied by another calibration panel")
    return detail(conn, panel)


def complete(conn, followup):
    """The whole panel joins training only once all five cured readings are present."""
    panel = f"SUPP-{followup['id']}"
    conn.execute("""
        INSERT INTO adhesive_samples(followup_id,code,panel,medium,dry_r,dry_g,dry_b,
                                     set_r,set_g,set_b,reflection_pct)
        SELECT %s, b.code || '-' || %s, %s, %s, b.dry_r,b.dry_g,b.dry_b,
               r.cured_r,r.cured_g,r.cured_b, b.reflection_pct
        FROM calibration_readings r JOIN bead_inventory b ON b.code=r.bead_code
        WHERE r.followup_id=%s
        ON CONFLICT DO NOTHING
        """, (followup["id"], followup["id"], panel, followup["medium"], followup["id"]))
    conn.execute("""
        UPDATE calibration_followups SET status='completed',completed_at=now()
        WHERE id=%s AND status='open'
        """, (followup["id"],))


@router.post("/supplements")
def start_supplement(body: SupplementIn, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return claim(conn, body, actor)


@router.get("/supplements/risk")
def risk(medium: Medium, limit: int | None = None, _actor=Depends(allow())):
    with transaction() as conn:
        ranking = risk_ranking(conn, medium)
    return {"medium": medium.value, "beads": ranking[:limit] if limit is not None else ranking}


@router.get("/supplements")
def current(medium: Medium | None = None, _actor=Depends(allow())):
    with transaction() as conn:
        panel = open_followup(conn, medium)
        return {"supplement": None if panel is None else detail(conn, panel)}


@router.get("/supplements/{followup_id}")
def followup(followup_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        row = conn.execute("SELECT * FROM calibration_followups WHERE id=%s", (followup_id,)).fetchone()
        if row is None:
            raise DomainError(404, "Supplemental calibration panel not found")
        return detail(conn, row)


@router.post("/supplements/{followup_id}/readings")
def submit_reading(followup_id: int, body: ReadingIn, _actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        row = conn.execute("SELECT * FROM calibration_followups WHERE id=%s FOR UPDATE",
                           (followup_id,)).fetchone()
        if row is None:
            raise DomainError(404, "Supplemental calibration panel not found")
        if body.bead_code not in row["required_bead_codes"]:
            raise DomainError(409, "Spare bead is not on this supplemental panel")
        existing = conn.execute("""
            SELECT bead_code,cured_r,cured_g,cured_b FROM calibration_readings
            WHERE followup_id=%s AND bead_code=%s
            """, (followup_id, body.bead_code)).fetchone()
        accepted = False
        if existing is None:
            if row["status"] != "open":
                raise DomainError(409, "Supplemental panel is already complete")
            # The primary key makes a retry after a dropped response a no-op.
            existing = conn.execute("""
                INSERT INTO calibration_readings(followup_id,bead_code,cured_r,cured_g,cured_b)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
                RETURNING bead_code,cured_r,cured_g,cured_b
                """, (followup_id, body.bead_code, *body.cured_rgb)).fetchone()
            if existing is not None:
                accepted = True
                row = conn.execute("""
                    UPDATE calibration_followups SET reading_count=(
                        SELECT count(*) FROM calibration_readings WHERE followup_id=%s
                    ) WHERE id=%s RETURNING *
                    """, (followup_id, followup_id)).fetchone()
                if row["reading_count"] >= PANEL_SIZE:
                    complete(conn, row)
                    row = conn.execute("SELECT * FROM calibration_followups WHERE id=%s",
                                       (followup_id,)).fetchone()
        return {
            "followup_id": followup_id,
            "accepted": accepted,
            "reading": existing,
            "status": row["status"],
            "collected": row["reading_count"],
            "missing": missing_codes(conn, row),
            "panel_in_training": row["status"] == "completed",
        }
