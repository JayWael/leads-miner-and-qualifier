"""The AI screener: an AI model sorts each review into one of a few fixed answers.

TWO SCREENERS, ONE ENGINE
-------------------------
The user picks one in onboarding (`signals.review_complaints.screener`). `Screener` here asks Google's Gemini, free
inside a daily limit. `jev.JevScreener` asks Jev, a decision model paid per review (jev.py says what differs). Both
go through `screen` below, so the side-by-side work, the stops and the saving are written and tested once.
`make` returns the one the settings name.

WHAT THE AI DOES, AND WHAT IT CAN NEVER DO
------------------------------------------
It screens. It picks one answer from a short fixed list for each review ("clear", "hint", "no") and the NUMBER of
the review sentence that shows it. It does not write anything that reaches the sheet:

* **The quote is always the customer's own sentence.** We split each review into numbered sentences ourselves and
  the AI returns a number. The cell gets our copy of that sentence, so the AI cannot invent or change a word. (A
  model asked to quote directly can "quote" words the customer never wrote.)
* **Only answers from the fixed list count.** Gemini's request uses structured output with an enum, Jev can only pick
  one of the options it is given, and anything else is thrown away.
* **When the AI cannot be asked, nothing is guessed.** The review cells stay blank ("not checked") and the run
  report says so. A guessed "no complaint" would quietly push a lead down the list; a blank is honest.

WHICH GEMINI MODEL
------------------
Gemini's free tier allows far fewer requests a day on the full Flash model than on Flash-Lite, and sorting short
reviews into a fixed list of answers is well within Flash-Lite. So Flash-Lite does the daily work and Flash is only
the stand-in. A
per-minute "429" passes within a minute (wait and retry); a per-day 429 does not, so that model is left alone for
the rest of the run. Several reviews go in one request to stay well inside the free daily limit.

THE PACE (AI Studio's rate-limit page, read 2026-12-16)
-------------------------------------------------------
The free tier allowed Flash-Lite 15 requests a MINUTE and 500 a day, and Flash 5 a minute and 20 a day; every key in
one Google project shares those limits. Without a pace, a run sends the next batch as soon as the last answer
arrives (every 1-3 seconds), hits the per-minute limit inside the first minute, and then falls through to Flash,
spending its 20 requests a day on a problem that a short wait would have solved. So requests go out at least
MIN_GAP_SECONDS apart, and the waits after a per-minute 429 add up to more than a minute.
"""
import concurrent.futures
import json
import math
import re
import threading
import time

from . import common, costs

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
MODELS = ("gemini-flash-lite-latest", "gemini-flash-latest")
BATCH = 8
MIN_GAP_SECONDS = 4.5          # about 13 requests a minute: under the free 15, with room for a slow clock
MAX_WORKERS = 8                # batches in flight at once, on a paid key only (see Screener.__init__)
# Seconds Gemini takes to answer one batch: an assumption (2 to 4 seconds is typical for a short prompt), not a
# measurement. The free tier's 4.5-second gap is longer, so the live tests never showed it. One request at a time
# therefore manages at most 60 / ANSWER_SECONDS a minute, whatever the gap allows.
ANSWER_SECONDS = 3.0
RETRY_WAITS = (0, 20, 45)      # seconds before each try of one model; 65 in all, so a full minute window passes


class ScreenerUnavailable(RuntimeError):
    """`partial` holds the answers of the batches that came back before the failure."""

    def __init__(self, message, partial=None):
        super().__init__(message)
        self.partial = partial or {}


class BatchFailed(ScreenerUnavailable):
    """One batch's own failure (an unreadable answer, a request the service refused for its content): the service
    itself works, so the other batches are still asked."""


# Batches in a row that fail on their own before the screener stops anyway: that many is no longer about one
# batch's content (a changed answer format, say), and every further call would be spent for nothing.
MAX_BAD_BATCHES_IN_A_ROW = 5


# Latin full stops need a space after them ("3.5 stars" stays whole). Chinese and Japanese write no space after
# 。！？, so those (and the Hindi, Urdu and Ethiopic full stops) end a sentence on their own; the Arabic question
# mark is a Latin-style one. Without them a Japanese review would be one "sentence", and its quote the whole review.
# "!" and "?" end a sentence even with no space after them: casual reviews often run on ("...charity!!the number they
# list never answers"), and a rant and the complaint would otherwise be one "sentence", with the quote opening on the
# rant. A full stop still needs its space ("3.5", "site.com").
_SENT_SPLIT = re.compile(r"(?<=[.!?\u061f])\s+|(?<=[!?\u061f])(?![\s!?\u061f\"'\u201d\u2019)\]])"
                         r"|(?<=[\u3002\uff01\uff1f\u0964\u06d4\u1362])(?![\u300d\u300f\uff09)\]\"'\u201d\u2019])\s*|\n+")


def sentences(text):
    """The review cut into sentences, each at least a few characters long."""
    parts = [p.strip() for p in _SENT_SPLIT.split(text or "") if p and p.strip()]
    out = []
    for p in parts:
        if out and len(p) < 4:
            out[-1] += " " + p
        else:
            out.append(p)
    return out or ([text.strip()] if text and text.strip() else [])


def _prompt(problem, levels, items):
    lines = ["You screen customer reviews of local businesses for one problem: %s." % problem,
             "For each review, choose exactly one answer:"]
    for name, meaning in levels.items():
        lines.append("- %s: %s" % (name, meaning))
    lines.append("Also give the number of the ONE sentence that best shows your answer (0 when the answer is the "
                 "last one in the list and no sentence applies). Answer for every review id.")
    for it in items:
        lines.append("")
        lines.append("Review id %s:" % it["id"])
        for i, s in enumerate(it["sentences"], 1):
            lines.append("  [%d] %s" % (i, s))
    return "\n".join(lines)


def workers_for(per_minute):
    """Batches in flight at once for a pace of `per_minute` requests (the calculator uses the same rule)."""
    if not per_minute:
        return 1
    return max(1, min(MAX_WORKERS, int(math.ceil(float(per_minute) * ANSWER_SECONDS / 60.0))))


def minutes_for(calls, per_minute):
    """How long `calls` requests take at `per_minute` with workers_for(per_minute) in flight."""
    gap = MIN_GAP_SECONDS if not per_minute else 60.0 / float(per_minute)
    return calls * max(gap, ANSWER_SECONDS / workers_for(per_minute)) / 60.0


def make(s):
    """The screener the user chose, with its key and its spending limit."""
    if s["signals"]["review_complaints"].get("screener") == "jev":
        from . import jev                          # here, because jev.py builds on this file
        return jev.JevScreener(common.read_key("openrouter"), s["budgets"].get("jev_monthly_usd"))
    return Screener(common.read_key("gemini"), s["budgets"].get("gemini_daily_calls"),
                    per_minute=s["budgets"].get("gemini_per_minute"))


class Screener:
    """Gemini. A subclass changes who is asked by replacing `batch` (reviews in one request), `workers` and `ask`."""

    batch = BATCH
    usd = 0.0                                      # what this run paid; Gemini reports no price with its answers

    def __init__(self, key, daily_cap=300, per_minute=None):
        self.key = key
        self.daily_cap = int(daily_cap or 0)
        self.done_for_today = set()
        self.calls = 0
        self.errors = []
        # The free tier's pace by default. A paid key's higher limit shortens the gap, but one request at a time
        # waits for each answer (ANSWER_SECONDS), so it cannot go faster than that: batches then go out side by
        # side, as many as it takes to use the allowed pace.
        self.gap = MIN_GAP_SECONDS if not per_minute else 60.0 / float(per_minute)
        self.workers = workers_for(per_minute)
        self._next_slot = None
        self._lock = threading.Lock()
        self._in_flight = 0
        self._stop = threading.Event()             # set when the AI is down: batches still waiting are not sent

    def _pace(self):
        """Wait for this request's turn: requests start at least `gap` seconds apart (see THE PACE above), also
        when several threads send them."""
        with self._lock:
            now = time.monotonic()
            start = now if self._next_slot is None else max(now, self._next_slot)
            self._next_slot = start + self.gap
        if start > now:
            time.sleep(start - now)

    def _call(self, model, prompt, level_names):
        schema = {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
            "id": {"type": "STRING"},
            "answer": {"type": "STRING", "enum": list(level_names)},
            "sentence": {"type": "INTEGER"}}, "required": ["id", "answer", "sentence"]}}
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                     "responseSchema": schema}}
        # The daily cap is checked and a place held under the lock, so batches in flight side by side cannot all
        # pass the check at the same moment and go over it together.
        with self._lock:
            if self.daily_cap and costs.gemini_calls_today() + self._in_flight >= self.daily_cap:
                raise ScreenerUnavailable("today's AI budget (%d calls) is used up" % self.daily_cap)
            self._in_flight += 1

        def answered():                            # as each answer arrives, so a cut-off answer counts too
            with self._lock:
                self.calls += 1
            costs.add_gemini(model)
        try:
            self._pace()
            data = common.http_json(ENDPOINT % model, body, headers={"x-goog-api-key": self.key}, retries=1,
                                    timeout=90, on_answer=answered)
        finally:
            with self._lock:
                self._in_flight -= 1
        text = data["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)

    def _ask(self, prompt, level_names):
        if not self.key:
            raise ScreenerUnavailable("no Gemini key (gemini-key.txt)")
        if self.daily_cap and costs.gemini_calls_today() >= self.daily_cap:
            raise ScreenerUnavailable("today's AI budget (%d calls) is used up" % self.daily_cap)
        last = None
        for model in MODELS:
            if model in self.done_for_today:
                continue
            for wait in RETRY_WAITS:
                if self._stop.is_set():
                    raise ScreenerUnavailable("stopped: the AI is not answering")
                time.sleep(wait)
                if self._stop.is_set():             # again: another worker may have stopped it during the wait
                    raise ScreenerUnavailable("stopped: the AI is not answering")
                try:
                    return self._call(model, prompt, level_names)
                except common.HttpError as exc:
                    last = exc
                    if exc.code == 429 and ("PerDay" in exc.body or "per day" in exc.body.lower()
                                            or re.search(r"retry in \d+h", exc.body)):
                        self.done_for_today.add(model)
                        break
                    if exc.code == 400:
                        raise BatchFailed("Gemini refused this batch: %s" % exc) from exc
                    if exc.code not in (0, 429, 500, 502, 503, 504):
                        raise ScreenerUnavailable("Gemini refused the request: %s" % exc) from exc
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    last = exc                    # an unreadable answer: try once more, then the next model
        if isinstance(last, (KeyError, IndexError, TypeError, ValueError)):
            raise BatchFailed("Gemini's answer could not be read: %s" % common.redact(last))
        raise ScreenerUnavailable("Gemini did not answer: %s" % common.redact(last))

    def plan(self):
        """How the report names this screener. Above 15 a minute the key cannot be on the free tier (its limit), so
        the report must not say "free"."""
        return "Gemini, %s" % ("paid key" if self.gap < 60.0 / 15 else "free tier")

    def ask(self, chunk, problem, levels):
        """{id: {"answer", "quote"}} for one batch of [{"id", "text", "sentences"}]. Raises ScreenerUnavailable when
        the service cannot be used, BatchFailed when only this batch failed."""
        answers = self._ask(_prompt(problem, levels, chunk), list(levels))
        by_id = {it["id"]: it for it in chunk}
        got = {}
        for a in answers if isinstance(answers, list) else []:
            it = by_id.get(str(a.get("id"))) if isinstance(a, dict) else None
            if not it or a.get("answer") not in levels:
                continue
            n = a.get("sentence")
            quote = it["sentences"][n - 1] if isinstance(n, int) and 1 <= n <= len(it["sentences"]) else ""
            got[it["id"]] = {"answer": a["answer"], "quote": quote}
        return got

    def screen(self, reviews, problem, levels, on_batch=None):
        """reviews: [{"id", "text"}]. Returns {id: {"answer", "quote"}}; a review missing from the result was not
        screened (the AI could not be asked), never "no". on_batch(answers) is called with each batch's answers as
        it comes back, always on the calling thread (the caller saves them: a run stopped halfway keeps them)."""
        items = [{"id": str(r["id"]), "text": r["text"], "sentences": sentences(r["text"])}
                 for r in reviews if r.get("text")]
        chunks = [items[i:i + self.batch] for i in range(0, len(items), self.batch)]
        out, failed = {}, []
        self._stop.clear()

        def one(chunk):
            try:
                got = self.ask(chunk, problem, levels)
                if chunk and not got:
                    # Asked to answer for every review, the AI answered none of them: a failed batch (so that a
                    # model gone wrong reaches the stop), not a batch of reviews quietly left "not checked".
                    raise BatchFailed("the AI's answer covered none of the batch's reviews")
                return got
            except ScreenerUnavailable:
                raise
            except Exception as exc:  # pylint: disable=broad-exception-caught
                # Anything else (an answer shaped oddly, an error no one foresaw) costs this batch only, and counts
                # toward the stop after MAX_BAD_BATCHES_IN_A_ROW: it must never leave the side-by-side loop, where
                # the batches still queued would all be sent and paid for with nobody keeping their answers.
                raise BatchFailed("a batch could not be used (%s: %s)" % (type(exc).__name__, exc)) from exc

        def keep(got):
            out.update(got)
            if on_batch and got:
                on_batch(got)

        if self.workers == 1:
            bad_in_a_row = 0
            for chunk in chunks:
                try:
                    keep(one(chunk))
                    bad_in_a_row = 0
                except BatchFailed as exc:
                    failed.append(exc)              # this batch only: the next one is still asked
                    bad_in_a_row += 1
                    if bad_in_a_row >= MAX_BAD_BATCHES_IN_A_ROW:
                        break
                except ScreenerUnavailable as exc:
                    failed.append(exc)
                    break                           # the AI is down: the rest would fail the same way
        else:
            # Side by side (a paid Gemini key, or Jev). The same stops as one at a time: the AI down, or MAX_BAD_BATCHES_IN_A_ROW
            # batches failing on their own. WHY: without them an outage at 10,000 leads a day sends every batch
            # through every retry (hours of waiting, past the task's time limit). Batches are kept in the order
            # they come back, so each is saved at once.

            def guarded(chunk):
                if self._stop.is_set():
                    raise ScreenerUnavailable("stopped: the AI is not answering")
                try:
                    return one(chunk)
                except BatchFailed:
                    raise
                except ScreenerUnavailable:
                    self._stop.set()               # at once, from this thread: the other workers stop trying
                    raise
            bad_in_a_row = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
                futures = [pool.submit(guarded, c) for c in chunks]
                for fut in concurrent.futures.as_completed(futures):
                    try:
                        try:
                            keep(fut.result())
                        except (ScreenerUnavailable, concurrent.futures.CancelledError):
                            raise
                        except Exception:
                            # Saving failed (a full disk, say): stop sending before the error leaves, or every
                            # batch still queued would be paid for and lost.
                            self._stop.set()
                            for f in futures:
                                f.cancel()
                            raise
                        bad_in_a_row = 0
                    except concurrent.futures.CancelledError:
                        continue
                    except BatchFailed as exc:
                        failed.append(exc)
                        bad_in_a_row += 1
                        if bad_in_a_row >= MAX_BAD_BATCHES_IN_A_ROW:
                            self._stop.set()
                    except ScreenerUnavailable as exc:
                        if not str(exc).startswith("stopped:"):
                            failed.append(exc)
                        self._stop.set()
                    if self._stop.is_set():
                        for f in futures:
                            f.cancel()
        if failed:
            # The batches that came back are kept: a time-out on one batch must not throw away the answers of the
            # others (the places they cover count as checked).
            raise type(failed[0])(str(failed[0]), partial=out) from failed[0]
        return out
