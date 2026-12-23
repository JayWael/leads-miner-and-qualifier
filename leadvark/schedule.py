"""`python -m leadvark schedule`: set up (or remove) the Windows task that starts the daily run.

WHY THESE TASK SETTINGS
-----------------------
* **pythonw.exe, not python.exe**: no console window ever opens on the user's screen; every subprocess here also
  passes NO_WINDOW.
* **Runs as the signed-in user, only while signed in**: no password is stored, and nothing runs while nobody is
  there to see it. A PC that is off at the start time catches up when it is back ("start when available").
* **Fires every 30 minutes for 6 hours after the start time**: a missed or stopped run is picked up later the same
  day. Each firing does nothing once today's run is finished (daily.py).
* **A 12-hour limit** per firing: a run of 10,000 leads takes a few hours, and a stuck run still cannot hold the
  PC for days. Only one firing runs at a time ("IgnoreNew"), and common.run_lock also keeps out a `run` typed by
  hand meanwhile.
"""
import os
import subprocess

from . import common, settings as settings_mod

TASK = "Leadvark - daily run"
# The task's name before version 0.6, when the tool and its command were called something else. That task starts a command
# that is gone, so switching the daily run on or off also takes it away.
OLD_TASK = "Leads Miner and Qualifier - daily run"
_DROP_OLD = "Get-ScheduledTask -TaskName '%s' -ErrorAction SilentlyContinue | Unregister-ScheduledTask -Confirm:$false; " % OLD_TASK
DAY_NAMES = {"MON": "Monday", "TUE": "Tuesday", "WED": "Wednesday", "THU": "Thursday", "FRI": "Friday",
             "SAT": "Saturday", "SUN": "Sunday"}


def pythonw():
    path = os.path.join(common.REPO, ".venv", "Scripts", "pythonw.exe")
    return path if os.path.exists(path) else ""


def _ps(script):
    cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, creationflags=common.NO_WINDOW, timeout=120,
                              check=False)
    except subprocess.TimeoutExpired:                # answered like any other failure: the caller prints stderr
        return subprocess.CompletedProcess(cmd, 1, "", "Windows' task scheduler did not answer within 2 minutes")


def _q(s):
    return "'" + str(s).replace("'", "''") + "'"


def install():
    s = settings_mod.load()
    exe = pythonw()
    if not exe:
        print("No .venv found: run setup.ps1 first.")
        return 1
    days = ",".join(DAY_NAMES[d.upper()[:3]] for d in s["schedule"]["days"])
    at = s["schedule"]["time"]
    script = (
        "$a = New-ScheduledTaskAction -Execute %s -Argument '-m leadvark daily' -WorkingDirectory %s; "
        "$t = New-ScheduledTaskTrigger -Weekly -DaysOfWeek %s -At %s; "
        "$t.Repetition = (New-ScheduledTaskTrigger -Once -At %s -RepetitionInterval (New-TimeSpan -Minutes 30) "
        "-RepetitionDuration (New-TimeSpan -Hours 6)).Repetition; "
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 12) -MultipleInstances IgnoreNew; "
        "Register-ScheduledTask -TaskName %s -Action $a -Trigger $t -Settings $s -Force | Out-Null; %s'ok'"
        % (_q(exe), _q(common.REPO), days, _q(at), _q(at), _q(TASK), _DROP_OLD))
    res = _ps(script)
    if res.returncode != 0 or "ok" not in res.stdout:
        print("Could not create the task: %s" % (res.stderr.strip()[:400] or res.stdout.strip()[:400]))
        return 1
    print("Task %r set: %s at %s, retried every 30 minutes for 6 hours if it stops." % (TASK, days, at))
    return 0


def remove():
    res = _ps("%sUnregister-ScheduledTask -TaskName %s -Confirm:$false; 'ok'" % (_DROP_OLD, _q(TASK)))
    if res.returncode:
        print("The task was not removed: %s" % (res.stderr or "").strip())
        return 1
    print("Task removed." if "ok" in res.stdout else "No task to remove.")
    return 0


def state():
    """{"on", "state", "last", "next", "problem"}: the task as Windows knows it. Times as 2026-12-21T09:00:00, or ""."""
    res = _ps("$t = Get-ScheduledTask -TaskName %s -ErrorAction SilentlyContinue; if ($t) { $i = $t | "
              "Get-ScheduledTaskInfo; 'state=' + $t.State; if ($i.LastRunTime) { 'last=' + $i.LastRunTime.ToString('s') };"
              " if ($i.NextRunTime) { 'next=' + $i.NextRunTime.ToString('s') } } else { 'none' }" % _q(TASK))
    told = dict(line.strip().split("=", 1) for line in res.stdout.splitlines() if "=" in line)
    # "problem" only when Windows said nothing at all: asking for a task that is not there also ends with an error.
    problem = "" if told or "none" in res.stdout else (res.stderr or "").strip()[:300] or "Windows did not answer"
    last = told.get("last", "")
    return {"on": told.get("state", "Disabled") != "Disabled", "state": told.get("state", ""),
            "last": "" if last < "2000" else last,          # Windows says 30 November 1999 for a task that never ran
            "next": told.get("next", ""), "problem": problem}


def show():
    now = state()
    if now["problem"]:
        print("Could not ask Windows: %s" % now["problem"])
        return 1
    if not now["state"]:
        print("no task")
        return 0
    print("state: %s\nlast run: %s\nnext run: %s" % (now["state"], now["last"].replace("T", " ") or "never yet",
                                                    now["next"].replace("T", " ") or "none"))
    return 0
