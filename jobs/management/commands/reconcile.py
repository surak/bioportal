"""Poll the Blablador shim and bring local job rows up to date.

    manage.py reconcile --loop

Runs 24/7 under systemd. Responsibilities, in order:

1. Retry submissions that failed ambiguously, reusing the same request_id.
2. Poll active jobs when their own poll_after has come round.
3. Download artifacts of completed jobs, well before retention expires.
4. Send one completion email per job.

A failed HTTP request is never treated as a failed computation.
"""

from __future__ import annotations

import datetime as dt
import logging
import random
import signal
import time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from jobs import blablador, notify, structure
from jobs.models import (
    Actor,
    ApiCredential,
    ArtifactState,
    Job,
    JobEvent,
    Status,
    key_for,
)

log = logging.getLogger(__name__)

# The shim suggests 10s; never poll faster than this regardless.
MIN_POLL_SECONDS = 10
MAX_BACKOFF_SECONDS = 900


class Command(BaseCommand):
    help = "Sync jobs with the Blablador molecular shim."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")
        parser.add_argument("--interval", type=int, default=5,
                            help="Seconds between sweeps; each job has its own schedule.")

    def handle(self, *args, **opts):
        self._stop = False
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, self._request_stop)

        while True:
            try:
                self.tick()
            except Exception:
                log.exception("reconcile sweep failed")

            if not opts["loop"] or self._stop:
                break
            for _ in range(opts["interval"]):
                if self._stop:
                    break
                time.sleep(1)

    def _request_stop(self, *_):
        self._stop = True

    def tick(self) -> None:
        self.retry_submissions()
        self.poll_active()
        self.download_artifacts()
        self.flag_stale()
        notify.send_pending()

    # --- 1. submissions that never got an answer -------------------------

    def retry_submissions(self) -> None:
        """A PENDING row means the submit call didn't come back cleanly.

        The shim derives a stable job ID from (request_id, model), so sending
        the identical request again is safe and returns the original job.
        """
        cutoff = timezone.now() - dt.timedelta(seconds=30)
        stuck = Job.objects.filter(
            status=Status.PENDING, remote_job_id="", created_at__lt=cutoff
        ).select_related("owner__credential")[:20]
        for job in stuck:
            if job.poll_after and job.poll_after > timezone.now():
                continue
            try:
                remote = blablador.submit(
                    key_for(job.owner),
                    job.spec.alias,
                    str(job.request_id),
                    job.parameters,
                )
            except blablador.InvalidCredential as exc:
                self._reject_credential(job, exc)
                continue
            except blablador.BlabladorError as exc:
                self._record_poll_error(job, exc, context="resubmit")
                continue
            self._apply(job, remote, event="submitted-on-retry")

    # --- 2. polling -------------------------------------------------------

    def poll_active(self) -> None:
        now = timezone.now()
        due = Job.objects.filter(status__in=Status.active()).exclude(
            remote_job_id=""
        ).select_related("owner__credential")
        due = due.filter(poll_after__isnull=True) | due.filter(poll_after__lte=now)

        for job in due.distinct()[:200]:
            try:
                remote = blablador.status(
                    key_for(job.owner), job.spec.alias, job.remote_job_id
                )
            except blablador.InvalidCredential as exc:
                # The owner's key stopped working; their job keeps running on
                # the service, but we cannot watch it until they replace it.
                self._reject_credential(job, exc)
            except blablador.JobGone as exc:
                # Past retention, or never existed. Not a computation failure,
                # but there is nothing left to wait for.
                self._mark_gone(job, str(exc))
            except blablador.BlabladorError as exc:
                self._record_poll_error(job, exc, context="poll")
            else:
                self._apply(job, remote)

    def _apply(self, job: Job, remote: dict, event: str = "status") -> None:
        with transaction.atomic():
            job = Job.objects.select_for_update().get(pk=job.pk)
            previous = job.status
            changed = job.apply_remote(remote)

            # A reply proves the stored key works, so record when it last did.
            # Without this the column is never written and a key that died
            # months ago looks exactly like one used a minute ago.
            cred = getattr(job.owner, "credential", None)
            if cred is not None:
                cred.mark_used()

            if previous == Status.PENDING and job.remote_job_id:
                job.submitted_at = job.submitted_at or timezone.now()
                changed.append("submitted_at")

            # A good answer clears accumulated connection trouble. It does not
            # clear stale_since: that flag means "running far longer than it
            # should", and a poll succeeding is no evidence against it. Clearing
            # it here hid the warning for a poll and re-raised it on the next
            # one, which both flickered the notice and wrote an event each time.
            if job.consecutive_poll_errors or job.last_poll_error:
                job.consecutive_poll_errors = 0
                job.last_poll_error = ""
                changed += ["consecutive_poll_errors", "last_poll_error"]

            job.poll_after = self._next_poll(job, remote)
            changed.append("poll_after")

            job.save(update_fields=sorted(set(changed)))

            if previous != job.status:
                JobEvent.objects.create(
                    job=job,
                    kind=event,
                    detail=f"{previous} -> {job.status}",
                    actor=Actor.RECONCILER,
                )

            # A job that finishes after being flagged has answered the
            # question the flag raised, so it must not keep showing as
            # trouble. Done after the save so the status above is final.
            if job.is_terminal and job.stale_since:
                self._clear_stale(job, "finished after being flagged stale")

    def _next_poll(self, job: Job, remote: dict) -> dt.datetime | None:
        if job.is_terminal:
            return None
        suggested = remote.get("poll_after_seconds")
        seconds = max(MIN_POLL_SECONDS, int(suggested or MIN_POLL_SECONDS))
        return timezone.now() + dt.timedelta(seconds=seconds)

    def _record_poll_error(self, job: Job, exc: Exception, *, context: str) -> None:
        """Back off with jitter. The job's status is deliberately untouched."""
        attempts = job.consecutive_poll_errors + 1
        delay = min(MAX_BACKOFF_SECONDS, MIN_POLL_SECONDS * 2**min(attempts, 7))
        delay *= 0.5 + random.random()

        fatal = isinstance(exc, blablador.BlabladorError) and not exc.transient
        updates = {
            "consecutive_poll_errors": attempts,
            "last_poll_error": str(exc)[:500],
            "poll_after": timezone.now() + dt.timedelta(seconds=delay),
        }
        if context == "resubmit" and fatal:
            # A 400 here means the request itself is bad; retrying won't help.
            updates["status"] = Status.SUBMIT_FAILED
            updates["error"] = str(exc)[:4000]
            JobEvent.objects.create(
                job=job, kind="submit-failed", detail=str(exc)[:500],
                actor=Actor.RECONCILER,
            )
        Job.objects.filter(pk=job.pk).update(**updates)
        log.warning("%s error on job %s (attempt %d): %s", context, job.pk, attempts, exc)

    def _reject_credential(self, job: Job, exc: Exception) -> None:
        """Flag the owner's key as rejected and stop hammering the service.

        The job itself is left alone: it is still running on the service, we
        simply cannot see it until the user supplies a working key.
        """
        updated = ApiCredential.objects.filter(
            user=job.owner, rejected_at__isnull=True
        ).update(rejected_at=timezone.now())
        if updated:
            JobEvent.objects.create(
                job=job,
                kind="credential-rejected",
                detail=str(exc)[:300],
                actor=Actor.RECONCILER,
            )
            log.warning("API key for user %s was rejected by the service", job.owner_id)
        Job.objects.filter(pk=job.pk).update(
            poll_after=timezone.now() + dt.timedelta(seconds=MAX_BACKOFF_SECONDS),
            last_poll_error=str(exc)[:500],
        )

    def _mark_gone(self, job: Job, detail: str) -> None:
        Job.objects.filter(pk=job.pk).update(
            status=Status.FAILED if not job.is_terminal else job.status,
            artifact_state=ArtifactState.EXPIRED,
            error=detail[:4000],
            poll_after=None,
            finished_at=job.finished_at or timezone.now(),
        )
        JobEvent.objects.create(
            job=job, kind="gone", detail=detail[:500], actor=Actor.RECONCILER
        )

    # --- 3. artifacts -----------------------------------------------------

    def download_artifacts(self) -> None:
        """Fetch results promptly: upstream deletes them 48 hours after finishing."""
        pending = Job.objects.filter(
            status=Status.COMPLETED, artifact_state=ArtifactState.PENDING
        ).exclude(remote_job_id="").select_related("owner__credential")[:5]

        for job in pending:
            # Claim the download with a conditional update rather than assuming
            # it: a sweep overlapping a previous one (a slow download, or a pod
            # restart that leaves an old one finishing) would otherwise fetch
            # the same archive twice and pay for it twice in the owner's GPU
            # quota. Only the sweep that moves the row out of PENDING works on
            # it; everyone else skips.
            claimed = Job.objects.filter(
                pk=job.pk, artifact_state=ArtifactState.PENDING
            ).update(artifact_state=ArtifactState.DOWNLOADING)
            if not claimed:
                log.info("artifact for job %s already being fetched; skipping", job.pk)
                continue

            dest = Path(settings.ARTIFACT_ROOT) / str(job.pk) / blablador.ARTIFACT_FILENAME
            try:
                size = blablador.fetch_artifact(
                    key_for(job.owner), job.spec.alias, job.remote_job_id, dest
                )
            except blablador.InvalidCredential as exc:
                Job.objects.filter(pk=job.pk).update(artifact_state=ArtifactState.PENDING)
                self._reject_credential(job, exc)
            except blablador.JobGone:
                Job.objects.filter(pk=job.pk).update(artifact_state=ArtifactState.EXPIRED)
                JobEvent.objects.create(
                    job=job, kind="artifact-expired", actor=Actor.RECONCILER
                )
                log.warning("artifact for job %s expired before download", job.pk)
            except blablador.BlabladorError as exc:
                state = (
                    ArtifactState.TOO_LARGE
                    if "over the" in str(exc)
                    else ArtifactState.PENDING  # try again next sweep
                )
                Job.objects.filter(pk=job.pk).update(
                    artifact_state=state, last_poll_error=str(exc)[:500]
                )
                log.warning("artifact download failed for job %s: %s", job.pk, exc)
            else:
                # A completed job can still return an impossible structure, so
                # check the backbone before telling the user it is ready.
                report = structure.check_archive(dest)
                Job.objects.filter(pk=job.pk).update(
                    artifact_state=ArtifactState.STORED,
                    artifact_path=str(dest),
                    artifact_bytes=size,
                    structure_check=report,
                )
                JobEvent.objects.create(
                    job=job,
                    kind="artifact-stored",
                    detail=f"{size} bytes",
                    actor=Actor.RECONCILER,
                )
                if report.get("verdict") == structure.Verdict.IMPLAUSIBLE:
                    JobEvent.objects.create(
                        job=job,
                        kind="structure-implausible",
                        detail=(
                            f"{report.get('plausible_bonds')}/{report.get('bonds')} "
                            f"bonds plausible, mean {report.get('mean_ca_ca')} A"
                        ),
                        actor=Actor.RECONCILER,
                    )
                    log.warning(
                        "job %s returned an implausible structure (%s)",
                        job.pk, report.get("fraction"),
                    )

    # --- 4. stale running jobs -------------------------------------------

    def flag_stale(self) -> None:
        """A hard worker failure can leave a job 'running' forever.

        There is no lease-based recovery upstream and no per-job liveness API,
        so a job with no declared deadline that stays 'running' is flagged for
        operations rather than failed: without a deadline, a lost worker cannot
        be distinguished from a slow job.

        A job that declared its own walltime is a different case. The scheduler
        stops such a job at that walltime, so `running` well past it is not a
        slow computation, it is a job whose terminal update was lost (a
        cancelled allocation leaves its status file behind; see the worker's
        finalizer). Showing that to the owner indefinitely would be a lie, so
        this one is failed with the reason.

        Runs over every RUNNING row, including flagged ones, because a flagged
        job is exactly the one that may now have crossed its deadline.
        """
        now = timezone.now()
        for job in Job.objects.filter(status=Status.RUNNING):
            verdict, threshold = self._runtime_verdict(job)
            since = job.started_at or job.created_at
            past = since < now - dt.timedelta(seconds=threshold)
            # started_at can be missing on a row that never got a clean start;
            # fall back to created_at so it is surfaced rather than skipped.
            if not past:
                # A flagged job that turns out to be alive again should say so
                # once, not keep its warning up forever.
                if job.stale_since:
                    self._clear_stale(job)
                continue
            if verdict == "fail":
                self._fail_overdue(job, threshold)
                continue
            if job.stale_since:
                # Already flagged and still stale: the notice stands. Creating
                # another event per poll filled this table with 73k identical
                # rows before it was fixed.
                continue
            Job.objects.filter(pk=job.pk).update(stale_since=now)
            JobEvent.objects.create(
                job=job,
                kind="stale",
                detail=f"still running after {threshold}s",
                actor=Actor.RECONCILER,
            )
            log.error(
                "job %s (remote %s) has been running for over %ds - escalate to operations",
                job.pk, job.remote_job_id, threshold,
            )

    def _clear_stale(self, job: Job, detail: str = "") -> None:
        Job.objects.filter(pk=job.pk).update(stale_since=None)
        JobEvent.objects.create(
            job=job,
            kind="resumed",
            detail=detail or "reporting progress again; stale flag cleared",
            actor=Actor.RECONCILER,
        )

    @staticmethod
    def _runtime_verdict(job: Job) -> tuple[str, int]:
        """How long this job may run, and what to do once it passes that.

        A job that declared a walltime is failed at that walltime plus a margin
        for results still being written back. Everything else is only flagged
        after STALE_RUNNING_SECONDS.
        """
        overdue = Command._overdue_seconds(job)
        if overdue is not None:
            return "fail", overdue
        return "flag", settings.STALE_RUNNING_SECONDS

    @staticmethod
    def _overdue_seconds(job: Job) -> int | None:
        """When this job must be over, if it declared a walltime.

        The margin covers the queue-free part of the run plus the shim writing
        results back: `started_at` is when the worker picked the job up, so it
        lags the scheduler's own clock, and a job that finished right at its
        walltime still needs a moment to report.
        """
        walltime = (job.parameters or {}).get("walltime_seconds")
        if not isinstance(walltime, int) or walltime <= 0:
            return None
        return walltime + settings.OVERDUE_RUNNING_MARGIN_SECONDS

    def _fail_overdue(self, job: Job, overdue: int) -> None:
        declared = overdue - settings.OVERDUE_RUNNING_MARGIN_SECONDS
        detail = (
            f"This job was set to run for at most {declared // 3600} h, but it stopped "
            "reporting progress without finishing. The scheduler ends a job at its "
            "time limit, so it most likely hit that limit or its allocation was "
            "reclaimed; either way no result came back. Re-submitting is safe - it "
            f"starts a fresh run. If you need the partial output, quote job "
            f"{job.remote_job_id} to the service operators."
        )
        Job.objects.filter(pk=job.pk).update(
            status=Status.FAILED,
            error=detail,
            finished_at=job.finished_at or timezone.now(),
            poll_after=None,
        )
        JobEvent.objects.create(
            job=job, kind="overdue", detail=detail, actor=Actor.RECONCILER
        )
        log.error(
            "job %s (remote %s) was still running after %ds, past its declared walltime - failed",
            job.pk, job.remote_job_id, overdue,
        )
