"""Shared plumbing: where files live, reading keys, saving JSON safely, and HTTP with retries.

WHY ONE MODULE
--------------
Every other module needs the same four things, and copies drift. Two rules matter most:

* **Keys are read here and nowhere else**, from one-line text files git ignores (`google-places-key.txt`,
  `gemini-key.txt`, `apify-key.txt`, `openrouter-key.txt`). A key is never printed, logged or put in an error message: errors from
  the services are passed through `redact()` first, because some APIs echo the key back.
* **JSON is written atomically** (write a temporary file, then rename). The miner is often stopped mid-run (a PC
  going to sleep, a power cut, the user closing the window). A half-written file of map squares or places would
  make the next run pay again for work already done.
"""
import datetime as dt
import http.client
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Windows: a child process started from a scheduled task flashes a black console window unless told not to.
# A mail-server lookup per website would flash one window each, for minutes on end. Every subprocess in this repo
# passes NO_WINDOW; the test NoConsoleWindows (tests/test_repo.py) fails if one does not.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# The miner says what it is, in the standard form for a program that is not a browser, and never pretends to be
# one. A site that does not want programs to read it says so in its robots.txt, which website.py obeys.
USER_AGENT = "Mozilla/5.0 (compatible; LeadsMinerAndQualifier/%s)" % __version__
ROBOTS_NAME = "LeadsMinerAndQualifier"      # the name a site's robots.txt rules are matched against


def home():
    """The folder that holds the user's settings, keys and data.

    It is the repo itself, so a user only ever has one folder to think about. Tests point LEADMINER_HOME at a
    temporary folder, so no test can ever touch a real user's data."""
    return os.environ.get("LEADMINER_HOME") or REPO


def data_dir(*parts):
    path = os.path.join(home(), "data", *parts)
    os.makedirs(path if not os.path.splitext(path)[1] else os.path.dirname(path), exist_ok=True)
    return path


def today():
    return dt.date.today()


def billing_today(now_utc=None):
    """Today's date on Google's billing clock: US Pacific time (UTC-8, UTC-7 from the second Sunday of March to the
    first Sunday of November, at 2 a.m. local time).

    WHY: Google's free monthly Places allowance and Gemini's free daily limit both reset at midnight Pacific time.
    Counted by the PC's own date, a run early on the 1st in Europe or Asia is still in Google's previous month, and
    the month's budget would be spent twice. Worked out here, not with zoneinfo: Windows ships no time-zone
    database for Python, and one rule is cheaper than a package."""
    now = now_utc or dt.datetime.now(dt.timezone.utc)

    def sunday(month, nth):
        first = dt.date(now.year, month, 1)
        return first + dt.timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    dst_from = dt.datetime.combine(sunday(3, 2), dt.time(10), dt.timezone.utc)    # 2 a.m. PST
    dst_to = dt.datetime.combine(sunday(11, 1), dt.time(9), dt.timezone.utc)      # 2 a.m. PDT
    return (now + dt.timedelta(hours=-7 if dst_from <= now < dst_to else -8)).date()


class Busy(Exception):
    """Another miner run holds the run lock."""


def _lock_handle(fh, block_seconds):
    """Lock one byte of an open file; the operating system frees it when the process ends, crash or not."""
    deadline = time.monotonic() + block_seconds
    while True:
        try:
            if os.name == "nt":
                import msvcrt                      # pylint: disable=import-outside-toplevel
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl                       # pylint: disable=import-outside-toplevel
                fcntl.lockf(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def _unlock_handle(fh):
    try:
        if os.name == "nt":
            import msvcrt                          # pylint: disable=import-outside-toplevel
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl                           # pylint: disable=import-outside-toplevel
            fcntl.lockf(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass                                       # closing the file frees it anyway


class file_lock:  # noqa: N801  (used as `with common.file_lock(path):`, like a function)
    """Hold an operating-system lock on `path` for the `with` block, waiting up to `wait` seconds for it.

    WHY THE OPERATING SYSTEM'S LOCK, NOT A FILE THAT EXISTS: a lock file left by a crash or a power cut needs a
    guess about when it is stale, and a guess is wrong for some run (a run of 10,000 leads takes hours). Windows
    frees this lock the moment the process ends, however it ends."""

    def __init__(self, path, wait=0.0):
        self.path, self.wait, self.fh = path, wait, None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fh = open(self.path, "a+b")         # pylint: disable=consider-using-with
        try:
            self.fh.seek(0)
            _lock_handle(self.fh, self.wait)
        except OSError:
            self.fh.close()
            raise
        return self

    def __exit__(self, *exc):
        _unlock_handle(self.fh)
        self.fh.close()
        return False


_RUN_LOCK = {"depth": 0, "lock": None}


class run_lock:  # noqa: N801
    """One miner run at a time on this PC (`run`, `daily`, dry runs). Raises Busy when another process runs.

    WHY: two runs at once would both pay for the same places, both write them (duplicate rows; in an Excel file the
    last save wins and the other run's rows are lost), and overwrite each other's spending counts. The Windows
    task never starts twice, but a user (or their Claude) can type `run` while the daily run is going. Nested use
    in one process (daily calls run) just counts in."""

    def __enter__(self):
        if _RUN_LOCK["depth"] == 0:
            lock = file_lock(data_dir("run.lock"))
            try:
                lock.__enter__()
            except OSError as exc:
                raise Busy("another miner run is going on right now") from exc
            _RUN_LOCK["lock"] = lock
        _RUN_LOCK["depth"] += 1
        return self

    def __exit__(self, *exc):
        _RUN_LOCK["depth"] -= 1
        if _RUN_LOCK["depth"] == 0:
            _RUN_LOCK["lock"].__exit__(*exc)
            _RUN_LOCK["lock"] = None
        return False


def run_going():
    """Is a miner run at work on this PC, in any process? It only looks. WHY NOT TAKE THE LOCK TO SEE IF IT IS FREE:
    a run that starts in that same moment would find it taken and stop."""
    if _RUN_LOCK["depth"]:
        return True
    path = data_dir("run.lock")
    try:
        if os.name == "nt":
            with open(path, "rb") as fh:
                fh.read(1)                         # Windows refuses to read a byte another process has locked
        elif os.path.exists(path):                 # elsewhere such a lock does not show without asking for it
            with file_lock(path):
                pass
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def now_iso():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# --- keys -----------------------------------------------------------------------------------------------

KEY_FILES = {
    "places": "google-places-key.txt",
    "gemini": "gemini-key.txt",
    "apify": "apify-key.txt",
    "openrouter": "openrouter-key.txt",
}
_SEEN_KEYS = set()


def read_key(name):
    """The key's text, or "" when the file is missing or empty. Never prints it."""
    path = os.path.join(home(), KEY_FILES[name])
    try:
        with open(path, encoding="utf-8-sig") as fh:
            value = fh.read().strip()
    except OSError:
        return ""
    if value:
        _SEEN_KEYS.add(value)
    return value


def redact(text):
    """Remove every key this process has read, plus anything shaped like a token, from a message."""
    text = str(text)
    for key in _SEEN_KEYS:
        if key:
            text = text.replace(key, "[key hidden]")
    text = re.sub(r"(key|token)=[^&\s\"']+", r"\1=[hidden]", text, flags=re.I)
    return text


# --- JSON files -----------------------------------------------------------------------------------------

_RAISE = object()


def load_json(path, default, damaged=_RAISE):
    """The file's content, or `default` when there is none. WHY THE RETRIES: on Windows a file that another process
    is swapping in (save_json) cannot be opened for a split second; one such moment must not crash a run.

    A DAMAGED FILE (docs/DEVELOPER.md, "Files the miner writes"): by default it raises ValueError, for the files whose
    loss could spend money twice or that the user edits (each caller turns that into a plain message). A caller
    that can rebuild the file passes `damaged`: the file is set aside as <name>.damaged and `damaged` is returned."""
    for attempt in range(5):
        if not os.path.exists(path):
            return default
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))
        except ValueError:                        # not JSON, or not UTF-8 (UnicodeDecodeError is a ValueError)
            if damaged is _RAISE:
                raise
            try:
                replace_file(path, path + ".damaged")
            except OSError:
                pass
            return damaged
    return default


def save_json(path, data):
    """Write the whole file to a temporary copy, then swap it in: a crash or power cut mid-write leaves the old file,
    never half a file. WHY THE FSYNC: Windows may record the swap before the copy's bytes reach the disk, and a power
    cut in between leaves an empty or zero-filled file; forcing the bytes out first closes that gap."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        to_disk(fh)
    replace_file(tmp, path)


def to_disk(fh):
    """Force what was written to an open file onto the disk (save_json says why). Every file that holds the user's
    leads or spending goes through here before it counts as saved: JSON, the CSV, the Excel file."""
    fh.flush()
    os.fsync(fh.fileno())


def when_free(action, tries=5):
    """action(), tried again for a few seconds when Windows says the file is in use.

    WHY: an antivirus scan, a backup tool, OneDrive or the Windows search indexer can hold a file open for a moment
    just after it changes, and Windows then refuses to replace, change or delete it. Waiting a second and trying
    again is enough."""
    for attempt in range(tries):
        try:
            return action()
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(1 + attempt)
    return None


def replace_file(src, dst):
    """os.replace that waits out another program (when_free)."""
    when_free(lambda: os.replace(src, dst))


# --- HTTP -----------------------------------------------------------------------------------------------

class HttpError(RuntimeError):
    """`code` is the HTTP status (0 for a network failure). `body` is the start of the answer, already redacted."""

    def __init__(self, code, body, url=""):
        # The run report is read by the user, and a raw, cut-off JSON error means nothing to them. Most services
        # name the problem in a "message" field, so only that is shown.
        found = re.search(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)', body or "")
        text = found.group(1).replace('\\"', '"') if found else re.sub(r"\s+", " ", body or "")
        super().__init__("HTTP %s: %s" % (code, text[:160] + ("..." if len(text) > 160 else "")))
        self.code = code
        self.body = body
        self.address_not_found = False
        self.url = url
        # True when the service may have acted on the request although this error came back (it answered, or the
        # connection broke after the request went out). apify.Apify.start counts such a paid run at its cap.
        self.maybe_sent = False


class _HookFailed(Exception):
    """on_answer raised. Carried past the network error handling below, which would read it as "the connection
    dropped", send the paid request again and tell the user the service is down."""


def _never_sent(exc):
    """True when the request surely never reached the server (the name did not resolve, or the connection was
    refused), so sending it again cannot do anything twice."""
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, (socket.gaierror, ConnectionRefusedError))


def http_json(url, body=None, headers=None, timeout=60, retries=3, method=None, once_only=False, expect=dict,
              on_answer=None):
    """POST `body` as JSON (or GET when body is None) and return the parsed answer.

    THE BOUNDARY RULE (docs/DEVELOPER.md, "Outside services"): whatever goes wrong, this raises HttpError and nothing
    else, and what it returns is always of the `expect` type (a dict, or a list for Apify's result lists). So each
    service module needs to handle one error type, and an odd answer (a JSON list where an object belongs, "null")
    never reaches code that would trip over it.

    429 and 5xx are retried with a growing pause: a busy service is not a broken one, and one "slow down" must
    not stop a whole run. A 4xx is a real error and raised at once: an identical retry cannot
    fix a bad request.

    `once_only` is for a request that must never happen twice (starting a paid Apify run): it is sent again only
    when the service said "too many requests" (429) or the request surely never left this PC. After a timeout or a
    server error the service may already have acted on it, so it is not repeated.

    `on_answer` is called once for every "200 OK" that arrives, before its body is read. WHY: a paid service bills
    an answer it sent, even when the connection then drops halfway through the body and the request is sent again;
    counting at this point keeps the spending record at or above the bill, never below it. An error in `on_answer`
    itself is this PC's fault, not the service's: it is raised as it is, and nothing is sent again."""
    web_only(url)
    data = None if body is None else json.dumps(body).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    last = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:   # web_only(): http(s) only  # nosec B310
                if on_answer:
                    try:
                        on_answer()
                    except Exception as exc:
                        raise _HookFailed() from exc
                raw = resp.read()
            try:
                # An empty answer is not JSON either: it is retried like one, never read as "nothing found".
                answer = _parse(raw.decode("utf-8"))
                if isinstance(answer, expect):
                    return answer
                last = HttpError(0, redact("the answer was not the expected kind of data: %s"
                                           % raw[:200].decode("utf-8", "replace")), redact(url))
                last.maybe_sent = True
                if once_only:
                    raise last
            except ValueError:
                # Google's script service answers an overload or quota error with an HTML page, not JSON: that is
                # a busy service, so it is retried like a 5xx instead of crashing the run. Not with once_only:
                # whatever answered may have acted on the request already.
                last = HttpError(0, redact("the answer was not JSON: %s" % raw[:200].decode("utf-8", "replace")),
                                 redact(url))
                last.maybe_sent = True
                if once_only:
                    raise last from None
        except urllib.error.HTTPError as exc:
            try:
                detail = redact(exc.read()[:2000].decode("utf-8", "replace"))
            except (OSError, http.client.HTTPException):
                detail = "(the error's text was cut off)"   # the code is what counts; a cut-off text must not crash
            last = HttpError(exc.code, detail, redact(url))
            last.maybe_sent = exc.code >= 500          # a server error may come after the work was done
            if (exc.code != 429 and exc.code < 500) or (once_only and exc.code != 429):
                raise last from exc
        # http.client.HTTPException: an answer cut off halfway (IncompleteRead) or garbled (BadStatusLine), as
        # when the Wi-Fi drops mid-answer. It is not an OSError, and uncaught it would crash a run that has
        # already paid for its searches.
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as exc:
            last = HttpError(0, redact("%s: %s" % (type(exc).__name__, exc)), redact(url))
            last.maybe_sent = not _never_sent(exc)
            if once_only and last.maybe_sent:
                raise last from exc
        except HttpError:
            raise                                     # already ours (a once_only refusal above)
        except _HookFailed as exc:
            raise exc.__cause__
        # Anything else is a failure nobody listed (the boundary rule above): it is handled like a network failure,
        # and with once_only it is not repeated, because the request may have reached the service.
        except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
            last = HttpError(0, redact("%s: %s" % (type(exc).__name__, exc)), redact(url))
            last.maybe_sent = True
            if once_only:
                raise last from exc
        if attempt < retries:
            time.sleep(3.0 * attempt)
    raise last


def _parse(text):
    """json.loads, with half characters made whole. WHY: a tool that cuts a review at a fixed length can cut an emoji
    in two. JSON carries the half ("\\ud83d"), Python reads it, and no file can be written with it: the run would
    crash at its first save, after paying. The half becomes a "?"."""
    answer = json.loads(text)
    if re.search(r"\\u[dD][89a-fA-F]", text):
        answer = json.loads(json.dumps(answer, ensure_ascii=False).encode("utf-8", "replace"))
    return answer


def text_of(value):
    """`value` when it is text, else "". For fields in other services' records: a tool that starts sending an object
    where it sent a name must cost that field, not the run."""
    return value if isinstance(value, str) else ""


def text_in(rec, field, inner=None):
    """rec[field] as text; with `inner`, the text inside an object there: {"text": "Bar Lane"}."""
    value = rec.get(field)
    return text_of((value.get(inner) if isinstance(value, dict) else "") if inner else value)


def texts_in(rec, field):
    value = rec.get(field)
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def dicts_in(rec, field):
    value = rec.get(field)
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def object_in(rec, field):
    value = rec.get(field)
    return value if isinstance(value, dict) else {}


def number_in(rec, field, empty=None):
    """A usable number, or `empty`. The range leaves out what JSON can carry but no field here can mean, and what
    int() or the database would refuse: "not a number", infinity, a number of a hundred digits."""
    value = rec.get(field)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and -1e15 < value < 1e15 else empty


def web_only(url):
    """Refuse anything but http(s): urllib would also open file:// and ftp:// addresses (see leadnorm.normalise_url)."""
    if not re.match(r"^https?://", str(url or ""), re.I):
        raise HttpError(0, "not a web address", redact(str(url or "")))


def _resolve(host, port):
    """socket.getaddrinfo, looked up at each call (tests replace it, or socket.getaddrinfo, to stay offline)."""
    return socket.getaddrinfo(host, port)


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Some VPN and proxy programs (Clash, sing-box and others in their "fake IP" mode) answer every name with a made-up
# address from these ranges and look up the real one themselves when the request comes.
_MADE_UP = (ipaddress.ip_network("198.18.0.0/15"), ipaddress.ip_network("fc00::/18"))


def _made_up(ip):
    return any(ip.version == net.version and ip in net for net in _MADE_UP)


def _vpn_names():
    """Does this PC get made-up addresses for every name, Google's too? Asked each time (the answer comes from this PC
    itself, at once), because a VPN can be switched on or off during a run."""
    try:
        return any(_made_up(ipaddress.ip_address(info[4][0]))
                   for info in _resolve(urllib.parse.urlsplit(ONLINE_PAGE).hostname, None))
    except (OSError, ValueError):
        return False


def public_only(url):
    """Refuse an address that points into a private network: the user's router, printer or PC.

    WHY: a business's listed website is written by whoever controls the listing. "http://192.168.1.1/..." or a name
    that resolves to a private address would make the user's PC send a request into their own network. Every
    address the name resolves to must be on the public internet. A name that does not resolve is let through, so
    the fetch itself reports "address not found". Behind a VPN that makes up addresses (_MADE_UP) they say nothing:
    they are let through, or every lead there would be written as "points into a private network"."""
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        infos = _resolve(host, None)
    except (OSError, ValueError):                 # not found (gaierror is an OSError), or a malformed name
        return
    for info in infos:
        try:
            ip = ipaddress.ip_address(str(info[4][0]).split("%")[0])
        except ValueError:
            continue
        if ip.version == 6 and ip in _NAT64:
            # 64:ff9b::c0a8:101 is 192.168.1.1 on a network that translates IPv6 to IPv4: check the address inside.
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if not ip.is_global and not (_made_up(ip) and _vpn_names()):
            err = HttpError(0, "the address points into a private network", redact(url))
            err.private = True
            raise err


class _SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another public web address (the same checks as the first request)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # pylint: disable=too-many-arguments
        web_only(newurl)
        public_only(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SafeRedirects)


def _open(req, timeout):
    """Open a web page through the safe opener (tests replace this to stay offline)."""
    return _OPENER.open(req, timeout=timeout)


# Labels as pages write them -> the codec browsers really use for them (a superset in each case).
_CHARSET_ALIASES = {"shift_jis": "cp932", "shift-jis": "cp932", "sjis": "cp932", "x-sjis": "cp932",
                    "windows-31j": "cp932", "gb2312": "gb18030", "gbk": "gb18030", "iso-8859-1": "cp1252",
                    "latin1": "cp1252", "us-ascii": "cp1252", "ks_c_5601-1987": "cp949", "euc-kr": "cp949"}


def decode_page(raw, header_charset=None):
    """The page's bytes as text, in the encoding the server or the page itself declares.

    WHY: many older sites (Japanese Shift_JIS, Chinese GBK, Korean EUC-KR, Russian windows-1251) declare their
    encoding only in a <meta> tag. Read as UTF-8, such a page comes out as "����O�X", a handful
    of readable words, and its website checks end up "not checked"."""
    found = re.search(rb"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9_\-:.]+)", raw[:4096], re.I)
    label = (header_charset or (found.group(1).decode("ascii", "ignore") if found else "") or "utf-8").lower()
    try:
        return raw.decode(_CHARSET_ALIASES.get(label, label), "replace")
    except LookupError:                           # a label Python does not know
        return raw.decode("utf-8", "replace")


PAGE_SECONDS = 40           # the longest one page may take, from asking to the last byte


def _socket_of(resp):
    """The socket under a urllib response, or None (a test's fake response has none)."""
    return getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)


def http_text(url, timeout=20, max_bytes=1_500_000):
    """GET a web page. Returns (final_url, status, text). Raises HttpError on failure.

    WHY A LIMIT FOR THE WHOLE PAGE: `timeout` covers each wait for the server, not the page. A server that sends a
    few bytes every few seconds never trips it and could hold one of the website readers for hours; on a big run
    that is a reader lost for the day. Past PAGE_SECONDS the page counts as not answering. Two details make the
    limit real: each read takes what has arrived (read1) instead of waiting for a full 64 KB, and before each read
    the socket's own wait is cut to the time left, so one slow read cannot run past the limit either."""
    try:
        web_only(url)
        public_only(url)
    except ValueError as exc:                     # a malformed address ("http://[x/"): not a page to read
        raise HttpError(0, "not a valid web address", redact(url)) from exc
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "text/html,application/xhtml+xml"})
    deadline = time.monotonic() + PAGE_SECONDS
    try:
        with _open(req, timeout) as resp:
            parts, size = [], 0
            sock, read = _socket_of(resp), getattr(resp, "read1", resp.read)
            while size < max_bytes:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise HttpError(0, "the page took longer than %d seconds" % PAGE_SECONDS, url)
                if sock is not None:
                    try:
                        sock.settimeout(max(0.1, min(timeout, left)))
                    except OSError:
                        # The whole page is in: Python has already closed the connection, and on Windows a
                        # closed socket refuses any call. What is left is in the buffer; read() returns it.
                        sock = None
                chunk = read(min(65536, max_bytes - size))
                if not chunk:
                    break
                parts.append(chunk)
                size += len(chunk)
            raw = b"".join(parts)
            return resp.geturl(), resp.status, decode_page(raw, resp.headers.get_content_charset())
    except urllib.error.HTTPError as exc:
        raise HttpError(exc.code, "", url) from exc
    except HttpError:
        raise                                     # a refused redirect (not http(s), or a private address)
    except Exception as exc:                      # noqa: BLE001 -- DNS, TLS, timeouts: all mean "not readable"
        err = HttpError(0, "%s: %s" % (type(exc).__name__, exc), url)
        # The name could not be looked up. That alone does not say the domain is gone: Windows gives the same error
        # when this PC is offline, so website.name_gone asks further before telling the user anything.
        err.address_not_found = isinstance(getattr(exc, "reason", exc), socket.gaierror)
        raise err from exc


# The address "is this PC online?" is asked of: the one the search has just used. WHY NOT A SITE MADE FOR THIS: an
# office network can block it while the miner works, and then every dead website would look like a dropped connection
# and stop the run. No key is sent and nothing is billed: the bare address answers "404 not found", and any answer
# means online.
ONLINE_PAGE = "https://places.googleapis.com/"
# "Bad gateway", "unavailable", "gateway timeout": what a proxy between this PC and the internet answers, for every
# address, when its own line is down.
BETWEEN = (502, 503, 504)


def online():
    """Does this PC reach the internet right now? Any answer counts, an error page included, except BETWEEN. It goes
    through the same door as the websites (_open), so it is right behind a company proxy too. WHY NOT http_text: some
    VPN programs give every name a private-looking address and pass the request on; http_text may refuse such an
    address, and a run on that PC would wait for a connection it has."""
    try:
        with _open(urllib.request.Request(ONLINE_PAGE, headers={"User-Agent": USER_AGENT}), 8):
            return True
    except urllib.error.HTTPError as exc:
        return exc.code not in BETWEEN
    except Exception:                             # noqa: BLE001 -- no name, no route, no answer, a stranger's page
        return False


def wait_until_online(seconds):
    """Wait up to about `seconds` for this PC's connection. True when it is there. By the clock too, because one check
    can take long: its time limit counts for each address the name has."""
    end = time.monotonic() + seconds
    for wait in [0] + [15] * int(seconds // 15):
        time.sleep(wait)
        if online():
            return True
        if time.monotonic() >= end:
            break
    return False


def map_with_deadline(fn, items, workers, seconds, late):
    """[fn(x) for x in items], in order, on `workers` threads. An item still running `seconds` after it started
    gets late(x) instead, and the run moves on.

    WHY NOT A PLAIN THREAD POOL: a pool's map() waits for every item, and Python cannot stop a thread. One website
    that never finishes (a server that drips its headers a byte at a time, which no socket timeout catches) would
    hold the whole run until Windows stops it, with nothing written. Here the main thread watches the clock: a
    late item's thread is left behind, a fresh thread takes its place, and the left-behind one is a daemon thread,
    so it cannot keep the program from ending either. Errors inside fn are raised here, as map() would."""
    import queue                                   # pylint: disable=import-outside-toplevel
    items = list(items)
    results, started, done, todo = {}, {}, set(), queue.Queue()
    errors = []
    cond = threading.Condition()
    for i, x in enumerate(items):
        todo.put(i)

    def worker():
        while True:
            try:
                i = todo.get_nowait()
            except queue.Empty:
                return
            with cond:
                started[i] = time.monotonic()
            try:
                value = fn(items[i])
            except BaseException as exc:          # noqa: BLE001  # pylint: disable=broad-exception-caught
                with cond:
                    errors.append(exc)
                    done.add(i)
                    started.pop(i, None)
                    cond.notify_all()
                return
            with cond:
                if i in done:                      # given up on while it ran: its thread is not needed any more
                    return
                results[i] = value
                done.add(i)
                # Only items in flight stay in `started`: the watcher below scans it after every finished item, and
                # with every item ever started in it, 10,000 websites would cost about 100 million checks.
                started.pop(i, None)
                cond.notify_all()

    def start_worker():
        threading.Thread(target=worker, daemon=True).start()

    for _ in range(max(1, min(int(workers), len(items)))):
        start_worker()
    with cond:
        while len(done) < len(items) and not errors:
            now = time.monotonic()
            for i, t in list(started.items()):
                if i not in done and now - t > seconds:
                    results[i] = late(items[i])
                    done.add(i)
                    del started[i]
                    start_worker()
            cond.wait(timeout=0.5)
    if errors:
        raise errors[0]
    return [results[i] for i in range(len(items))]


def count(n, word):
    """count(1, "call") -> "1 call", count(3, "call") -> "3 calls", count(2, "search") -> "2 searches". The run
    report is read word for word."""
    if n == 1:
        return "%s %s" % (n, word)
    return "%s %s%s" % (n, word, "es" if word.endswith(("s", "sh", "ch", "x")) else "s")


def say(msg):
    """Progress line for a person watching. Goes to stderr so stdout stays clean JSON for tools. A window or log file
    that is gone must not stop a run (and print() to a missing stderr would write into stdout)."""
    try:
        if sys.stderr:
            print(msg, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def force_utf8_output():
    """Windows consoles default to cp1252; review quotes carry curly apostrophes and other scripts."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
