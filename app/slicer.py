"""Slicer Service.

Adapters for Bambu Studio / OrcaSlicer / PrusaSlicer are declared but DISABLED until a concrete CLI version is
installed and its command-line contract verified (HUB_SLICER_<ID>_PATH + HUB_SLICER_<ID>_VERIFIED_VERSION).
Until then, the working path is MANUAL_ENTRY: the owner slices in Bambu Studio and records weight/time/plates.

Safety: when enabled, slicing runs in a separate worker process with CPU-time/memory/time limits, on a private copy of
an authorised file, and NEVER sends anything to a physical printer.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

from . import db
from .money import dec


@dataclass
class SlicerAdapter:
    id: str
    name: str

    @property
    def cli_path(self) -> str | None:
        return os.environ.get(f"HUB_SLICER_{self.id.upper()}_PATH") or None

    @property
    def verified_version(self) -> str | None:
        return os.environ.get(f"HUB_SLICER_{self.id.upper()}_VERIFIED_VERSION") or None

    def status(self) -> dict:
        if not self.cli_path:
            return {"id": self.id, "name": self.name, "available": False, "reason": "CLI не встановлено/не налаштовано"}
        if not self.verified_version:
            return {"id": self.id, "name": self.name, "available": False,
                    "reason": "Версію CLI не перевірено — автоматичний запуск вимкнено"}
        return {"id": self.id, "name": self.name, "available": True, "version": self.verified_version}

    def build_command(self, model_path: str, out_dir: str, options: dict) -> list[str]:
        raise NotImplementedError("CLI contract must be implemented against a verified version")


ADAPTERS = {a.id: a for a in (SlicerAdapter("bambu_studio", "Bambu Studio"), SlicerAdapter("orcaslicer", "OrcaSlicer"),
                              SlicerAdapter("prusaslicer", "PrusaSlicer"))}


def run_isolated(cmd: list[str], timeout_s: int = 600) -> subprocess.CompletedProcess:  # pragma: no cover
    """Separate process, no shell, hard timeout. Deploy inside a container/job object with memory limits."""
    return subprocess.run(cmd, capture_output=True, timeout=timeout_s, shell=False, check=False)


def create_job(*, slicer: str, model_id: int | None, upload_id: int | None, request_item_id: int | None,
               material: str | None, options: dict, qty: int, user_id: int) -> dict:
    if slicer not in ADAPTERS and slicer != "manual":
        raise ValueError("unknown slicer")
    if not model_id and not upload_id:
        raise ValueError("model_id або upload_id обов'язковий")
    status = "QUEUED"
    error = None
    if slicer != "manual" and not ADAPTERS[slicer].status()["available"]:
        status, error = "UNAVAILABLE", ADAPTERS[slicer].status()["reason"] + ". Внесіть дані вручну з Bambu Studio."
    elif slicer == "manual":
        status = "QUEUED"
    jid = db.ex("""INSERT INTO slicing_jobs(model_id, upload_id, request_item_id, slicer, material, options_json, qty, status, error,
                   created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (model_id, upload_id, request_item_id, slicer, material, db.j(options), qty, status, error, user_id, db.now()))
    db.audit(user_id, "slicing.create", "slicing_jobs", jid, {"slicer": slicer, "status": status})
    return db.row(db.q1("SELECT * FROM slicing_jobs WHERE id=?", (jid,)))


def record_manual_result(job_id: int, data: dict, user_id: int) -> dict:
    """Owner enters Bambu Studio numbers. Creates a SLICED print profile that the pricing engine will use."""
    job = db.row(db.q1("SELECT * FROM slicing_jobs WHERE id=?", (job_id,)))
    if not job:
        raise ValueError("job not found")
    weight = dec(data["weight_g"])
    support = dec(data.get("support_weight_g"), dec("0"))
    seconds = int(data["print_time_seconds"])
    plates = int(data.get("plates") or 1)
    if weight <= 0 or seconds <= 0 or plates <= 0 or support < 0:
        raise ValueError("вага, час та кількість столів мають бути додатними")
    with db.tx():
        db.ex("""UPDATE slicing_jobs SET status='MANUAL_ENTRY', weight_g=?, support_weight_g=?, print_time_seconds=?, plates=?,
                 result_json=?, error=NULL, finished_at=? WHERE id=?""",
              (str(weight), str(support), seconds, plates, db.j(data), db.now(), job_id))
        target = ("model_id", job["model_id"]) if job["model_id"] else ("upload_id", job["upload_id"])
        db.ex(f"UPDATE model_print_profiles SET is_default=0 WHERE {target[0]}=?", (target[1],))
        qty = max(1, int(job.get("qty") or 1))
        # Normalise to per-unit numbers when the plate set was sliced for qty units.
        pid = db.ex("""INSERT INTO model_print_profiles(model_id, upload_id, name, source, slicer, material, quality, nozzle_size,
                       layer_height, infill, weight_g, support_weight_g, print_time_seconds, plates_per_unit, units_per_plate,
                       colors_count, slicing_job_id, is_default, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                    (job["model_id"], job["upload_id"], data.get("name") or f"Слайсинг #{job_id}", "SLICED",
                     data.get("slicer") or ("Bambu Studio" if job["slicer"] in ("manual", "bambu_studio") else job["slicer"]),
                     (data.get("material") or job.get("material") or "PLA").upper(), (data.get("quality") or "STANDARD").upper(),
                     data.get("nozzle_size"), data.get("layer_height"), data.get("infill"),
                     str(weight / qty), str(support / qty), seconds // qty,
                     (plates if qty == 1 else None), (qty // plates if qty > 1 and plates else None),
                     int(data.get("colors_count") or 1), job_id, user_id, db.now()))
        if job["model_id"]:
            db.ex("UPDATE external_models SET estimated_weight_g=?, estimated_print_time_seconds=?, updated_at=? WHERE id=?",
                  (str(weight / qty), seconds // qty, db.now(), job["model_id"]))
        db.audit(user_id, "slicing.manual_result", "slicing_jobs", job_id, {"profile_id": pid})
    return db.row(db.q1("SELECT * FROM model_print_profiles WHERE id=?", (pid,)))
