"""Jev, a decision model, asked through OpenRouter: the one place that talks to it (`Jev`), and the second review
screener (`JevScreener`). Paid, a tiny amount per question. The four extra checks (checks.py) use the same door.

WHAT JEV IS
-----------
Jev (made by TypeSafe) writes no text. It gets a text and a question with a fixed list of options, and picks one.
For reviews that is exactly the job: the options are the user's own answers ("clear", "hint", "no"), and for the quote they are
the review's own sentences. So the promises at the top of screener.py hold here by the model's nature: it has no way
to invent an answer or change a word of a quote.

HOW THE SCREENER DIFFERS FROM GEMINI'S, AND WHY THE CODE DOES
-------------------------------------------------
* **One review in each request.** Jev reads one text at a time, and answers in under a second. So reviews are not
  put together in batches; WORKERS requests are in flight side by side instead.
* **Two questions in that request**: which answer fits, and which sentence shows it. Jev answers them side by side,
  without seeing its other answer, so the second never bends the first. One request instead of two means a review is
  either done or not asked: there is no half-finished one to repair.
* **Money instead of a daily limit.** Every answer says what it cost. That goes into the spending record (costs.py),
  and nothing is sent once the user's monthly budget could be passed. The budget starts at 0: the user names a
  number first, like for Apify.
* **A fixed model version.** The maker says answers can shift between versions. MODEL is changed only after the new
  one is measured on labelled reviews (docs/DECISIONS.md has the last measurement).
"""
import json
import math
import threading
import time

from . import common, costs, screener

ENDPOINT = "https://openrouter.ai/api/v1/decisions"
KEY_INFO = "https://openrouter.ai/api/v1/key"      # free: what `leadvark check` asks
MODEL = "typesafe/jev-1.16"
WORKERS = 8                     # requests in flight at once
TIMEOUT = 30
RETRY_WAITS = (0, 1, 4, 15, 45)  # seconds before each try; 65 in all, so an outage of a minute passes
MAX_CHOICES = 255               # Jev refuses a question with more options
MAX_CHARS = 5000                # Google's reviews end at about 4,100 characters; this only guards against odd input

SORT = ("This is a customer's review of a local business. Find what the customer says about this problem, even if it is "
        "only one sentence: %s. Decide which statement fits that part of the review.")
QUOTE = ("This is a customer's review of a local business. Pick the sentence that best shows this problem: %s. The "
         "best sentence says what happened to the customer.")

# What each refusal means for the user. All of them stop the screening: the next review would be refused the same way.
REFUSED = {
    401: "OpenRouter did not accept the key (openrouter-key.txt)",
    402: "your OpenRouter credit, or this key's own limit there, is used up",
    403: "OpenRouter refused the key: its spending limit is reached, or it was switched off",
    404: "OpenRouter does not offer the model %s any more" % MODEL,
}


def check_key(key):
    """(works, note) for `leadvark check`. Free."""
    try:
        info = common.http_json(KEY_INFO, headers={"Authorization": "Bearer " + key}, retries=2).get("data")
    except common.HttpError as exc:
        return False, REFUSED.get(exc.code) or "OpenRouter did not answer (HTTP %s)" % exc.code
    left = info.get("limit_remaining") if isinstance(info, dict) else None
    if isinstance(left, (int, float)) and not isinstance(left, bool):
        if left <= 0:
            return False, "the key works, but its own spending limit on OpenRouter is used up"
        return True, "the key works; $%.2f left of the key's own limit" % left
    return True, "the key works (it has no spending limit of its own on OpenRouter)"


def _number(value):
    """`value` when it is a usable amount, else None: an odd answer must not reach the spending record."""
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    return float(value) if ok else None


class Jev:
    """The door to Jev: asks, tries again, keeps to the user's monthly budget, and counts what it cost. Safe to use from
    several threads at once."""

    waits, timeout = RETRY_WAITS, TIMEOUT

    def __init__(self, key, monthly_usd):
        self.key = key
        self.monthly_usd = float(monthly_usd or 0)
        self.calls, self.usd = 0, 0.0
        self.refused = ""                          # why Jev cannot be used at all this run (key, credit, budget)
        self._held = 0.0                           # dollars the requests in flight can cost at most
        self._lock = threading.Lock()
        self._stop = threading.Event()             # set when Jev cannot be used: requests still waiting are not sent

    def decide(self, state, questions, read):
        """What read(answer) makes of Jev's answer to these questions about the text `state`. Raises
        ScreenerUnavailable when Jev cannot be used, BatchFailed when only this request failed."""
        if not self.key:
            raise self._refuse("no OpenRouter key (openrouter-key.txt)")
        last = None
        for wait in self.waits:
            time.sleep(wait)
            if self._stop.is_set():                # another worker found out that Jev cannot be used
                raise screener.ScreenerUnavailable("stopped: the AI is not answering")
            try:
                return read(self._call({"model": MODEL, "state": state, "questions": questions}))
            except common.HttpError as exc:
                last = exc
                if exc.code in REFUSED:
                    raise self._refuse(REFUSED[exc.code]) from exc
                if 400 <= exc.code < 500 and exc.code not in (408, 429):
                    raise screener.BatchFailed("Jev refused this request: %s" % exc) from exc
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                if isinstance(last, screener.BatchFailed):
                    break                          # unreadable twice: this one stays "not checked"
                last = screener.BatchFailed("Jev's answer could not be read: %s: %s" % (type(exc).__name__, exc))
        if isinstance(last, screener.BatchFailed):
            raise last
        raise screener.ScreenerUnavailable("Jev did not answer: %s" % common.redact(last))

    def _refuse(self, why):
        self.refused = why
        return screener.ScreenerUnavailable(why)

    def _call(self, body):
        """One request, with its cost in the spending record.

        The most it can cost is held back before it is sent, under the lock: requests side by side could otherwise
        all pass the check at the same moment and go over the budget together. A text never counts more tokens than
        it has bytes, so that is a safe upper limit."""
        most = len(json.dumps(body)) * costs.PRICES["jev_per_million"] / 1e6
        with self._lock:
            if costs.jev_spent() + self._held + most > self.monthly_usd:
                raise self._refuse("your Jev budget for this month ($%.2f) is used up" % self.monthly_usd)
            self._held += most
        paid, arrived = None, []                   # None: this request cost nothing

        def answered():
            arrived.append(1)
        try:
            data = common.http_json(ENDPOINT, body, headers={"Authorization": "Bearer " + self.key}, retries=1,
                                    timeout=self.timeout, on_answer=answered)
            cost = _number((data.get("usage") or {}).get("cost")) if isinstance(data.get("usage"), dict) else None
            paid = most if cost is None else cost
            return data
        except common.HttpError as exc:
            # A cut-off answer, or a time-out after the request went out, may have been billed: count the most it can
            # be. OpenRouter bills no error answers.
            if arrived or (exc.code == 0 and exc.maybe_sent):
                paid = most
            raise
        finally:
            if paid is not None:
                costs.add_jev(paid)                # before the hold ends, so no other request sees that money as free
            with self._lock:
                self._held -= most
                if paid is not None:
                    self.calls += 1
                    self.usd += paid


class JevScreener(Jev, screener.Screener):
    """The review screener. `screen` (the side-by-side work, the stops, the saving) is Screener's; the rest is Jev's."""
    batch = 1

    def __init__(self, key, monthly_usd):
        screener.Screener.__init__(self, key)
        Jev.__init__(self, key, monthly_usd)
        self.workers = WORKERS

    def plan(self):
        return "Jev, %s" % ("under $0.01" if self.usd < 0.005 else "$%.2f" % self.usd)

    def ask(self, chunk, problem, levels):
        it = chunk[0]                              # batch = 1
        questions = {"answer": {"type": "choice", "instructions": SORT % problem, "criteria": dict(levels)}}
        options = it["sentences"][:MAX_CHOICES]
        if len(options) > 1:                       # a review of one sentence is its own quote
            questions["sentence"] = {"type": "choice", "instructions": QUOTE % problem,
                                     "criteria": {str(i): s for i, s in enumerate(options, 1)}}

        def read(data):
            answer = data["answers"]["answer"]["choice"]
            n = int(data["answers"]["sentence"]["choice"]) if len(options) > 1 else 1
            if answer not in levels or not 1 <= n <= len(options):
                raise ValueError("an answer that was not on the list")
            return answer, n
        answer, n = self.decide("Review: " + it["text"][:MAX_CHARS], questions, read)
        # The last answer in the list means "not about it", so no sentence shows it (Gemini gives 0 there).
        return {it["id"]: {"answer": answer, "quote": "" if answer == list(levels)[-1] else options[n - 1]}}
