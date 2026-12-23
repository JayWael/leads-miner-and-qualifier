"""The scheduled daily run: what the Windows task starts. No AI agent is involved in it.

    pythonw -m leadvark daily        (the Windows task, set up by `python -m leadvark schedule`)
    python -m leadvark daily --force (run again today although today's run already finished)

WHY IT LOOKS LIKE THIS
----------------------
A daily run started by an AI agent adds nothing but failure: the agent makes no decision, it runs one command and
copies a report, and every layer around a script that needs no decisions is one more thing that can go wrong. So
the daily run is plain code:

1. **One run a day.** The run lock (common.run_lock) stops two runs at once, a `run` typed by hand included;
   today's record stops a second run the same day.
2. **The self-test must pass**, or nothing runs and nothing is touched.
3. **The run** (run.py) with the user's count.
4. **A stop for a passing reason is resumed later the same day.** The task fires every 30 minutes for a few hours
   after the start time; each firing does nothing once today is finished. A stop for a network or service reason
   is continued with --resume (nothing already paid for is bought again), at most 3 attempts. A refused batch, a
   settings problem or a used-up budget is never retried: it would fail the same way.
5. **Exactly one email a day** (when the user chose it): "N new leads" or "No new leads today - <reason>".
   A missing email is then itself the signal that the PC was off or the task is broken.
Each day's record is data/daily/<date>.json; the weekly check reads them (CLAUDE.md, "After onboarding").

It also prints what happened. The Windows task has no console (pythonw drops the output), but onboarding runs it
once by hand, so the user sees the whole daily path work, email included, before the first unattended morning.
(`leadvark run` sends no email, so a first run made with it would leave the user waiting for one.)
"""
import itertools
import sys
import traceback

from . import common, output as output_mod, run as run_mod, selftest, settings as settings_mod

MAX_ATTEMPTS = 3
NO_RETRY = ("settings.json", "no Google Places key", "more than 1 in 5", "budget is used up",
            "Google refused the request", "daily request limit", "costs.json, this month's record")


def record_path(day=None):
    return common.data_dir("daily", "%s.json" % (day or common.today().isoformat()))


def send_email(s, subject, body, rec):
    if not (s["output"].get("daily_email") and s["output"]["kind"] == "sheet") or rec.get("email_sent"):
        return
    try:
        output_mod.make(s).email(subject, body, s["output"].get("email_to") or "")
        rec["email_sent"] = common.now_iso()
    # An email failure must not fail the day: the run itself is done and recorded.
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        rec.setdefault("needs_review", []).append("the daily email failed: %s" % common.redact(exc))


def subject(day, result, attempts, finished):
    """The email's subject: the number of leads the whole day added. WHY NOT THE LAST ATTEMPT'S: a day cut short after
    4 leads and finished with 8 more would be announced as 8, and a day that failed at its third attempt as none."""
    added = max(sum(a.get("written") or 0 for a in attempts),
                (result.get("written") or 0) + (result.get("written_earlier") or 0))
    if not added:
        return "No new leads today - %s" % day
    return "%s added%s - %s" % (common.count(added, "new lead"), "" if finished else ", but the run did not finish", day)


def _log_without_console(day):
    """Under pythonw (the Windows task) there is no console and every print would vanish: keep them in
    data/daily/<date>.log instead, crash reports included."""
    if sys.stdout is None or sys.stderr is None:
        # Left open until the process ends: everything printed from here on belongs in it.
        log = open(common.data_dir("daily", "%s.log" % day), "a", encoding="utf-8")  # pylint: disable=consider-using-with
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def main(force=False):
    # The day is fixed once, at the start. A run that goes past midnight still belongs to the day it started:
    # reading the date again when saving would file it under tomorrow, and tomorrow's run would then do nothing.
    day = common.today().isoformat()
    path = record_path(day)
    _log_without_console(day)
    s = settings_mod.load()
    # The lock comes first and today's record is read under it: a second `daily` (typed while the task runs) must
    # neither start a run nor act on a record the first one is about to change.
    try:
        with common.run_lock():
            return _attempt(day, path, s, force)
    except common.Busy:
        print("A run is going on right now. Nothing to do.")
        return 0


def _attempt(day, path, s, force):
    try:
        rec = common.load_json(path, {"date": day, "status": "new", "attempts": []})
    except ValueError:
        # Today's record is damaged (a power cut). Without it the day cannot tell what was already done, and running
        # again could buy today's leads twice: so no run today, one email, and tomorrow starts clean.
        common.replace_file(path, path + ".damaged")
        rec = {"date": day, "status": "failed", "attempts": [],
               "reason": "today's record (data\\daily\\%s.json) was damaged, so no run today: nothing is bought twice. "
                         "It is kept as %s.json.damaged; tomorrow's run starts as usual." % (day, day)}
        print(rec["reason"])
        send_email(s, "No new leads today - %s" % day, rec["reason"], rec)
        common.save_json(path, rec)
        return 1
    if rec["status"] in ("finished", "failed") and not force:
        print("Today's run is already %s. Nothing to do (`--force` runs it again)." % rec["status"])
        return 0
    if len(rec["attempts"]) >= MAX_ATTEMPTS and not force:
        print("Today's run already had %d attempts. Nothing to do (`--force` runs it again)." % MAX_ATTEMPTS)
        return 0
    try:
        if rec["status"] == "running":
            # The last attempt never finished (PC off, power cut, a crash that killed Python): it counts as an
            # attempt, so a run that dies the same way every time stops after MAX_ATTEMPTS instead of all day.
            rec["attempts"].append({"at": common.now_iso(), "written": 0, "seconds": None,
                                    "stopped": "the previous attempt did not finish (PC off, power cut or crash)"})
        # Not after a finished day (--force): there is nothing left to continue, so it is a new run.
        resume = rec["status"] != "finished" and any(a.get("stopped") for a in rec["attempts"])
        # What the stopped attempts (since the last finished one) wrote counts toward today's number. The resumed run
        # knows that itself; this is for the task's new run after a run typed by hand came in between (run._run).
        written = sum(a.get("written") or 0 for a in itertools.takewhile(lambda a: a.get("stopped"),
                                                                         reversed(rec["attempts"])))
        try:
            failed = selftest.run_checks()
            if failed:
                rec.update(status="failed", reason="the self-test failed: %s" % "; ".join(failed[:3]))
                send_email(s, "No new leads today - %s" % day, rec["reason"], rec)
                return 1
            rec["status"] = "running"
            common.save_json(path, rec)
            result = run_mod.run(count=max(1, s["leads"]["per_run"] - written) if written else None,
                                 resume=resume, by="daily")
        # A crash is recorded and counted like any other stop, never a silent loop (pythonw shows nothing).
        except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            rec["crash"] = common.redact(traceback.format_exc())[-3000:]
            print(rec["crash"])
            result = {"started_at": common.now_iso(), "written": 0, "seconds": None,
                      "stopped": "the run crashed: %s" % common.redact("%s: %s" % (type(exc).__name__, exc)),
                      "report": "LEAD RUN %s\nThe run crashed. The details are in data\\daily\\%s.json." % (day, day)}
        rec["attempts"].append({"at": result["started_at"], "written": result.get("written", 0),
                                "stopped": result.get("stopped", ""), "seconds": result.get("seconds")})
        rec["last_report"] = result["report"]
        stopped = result.get("stopped", "")
        if not stopped:
            rec["status"] = "finished"
            send_email(s, subject(day, result, rec["attempts"], True), result["report"], rec)
        elif any(k in stopped for k in NO_RETRY) or len(rec["attempts"]) >= MAX_ATTEMPTS:
            rec["status"] = "failed"
            rec.setdefault("needs_review", []).append(stopped)
            send_email(s, subject(day, result, rec["attempts"], False), result["report"], rec)
        else:
            rec["status"] = "retry"                 # the next firing of the task (30 minutes) resumes it
        return 0 if rec["status"] != "failed" else 1
    finally:
        common.save_json(path, rec)
        tell(rec)


def tell(rec):
    """Print today's outcome (nothing appears under pythonw, which has no console)."""
    print(rec.get("last_report") or rec.get("reason") or "")
    print("Today's status: %s." % rec["status"])
    if rec.get("email_sent"):
        print("Daily email sent at %s." % rec["email_sent"][11:16])
    for note in rec.get("needs_review") or []:
        print("Needs a look: %s" % note)
