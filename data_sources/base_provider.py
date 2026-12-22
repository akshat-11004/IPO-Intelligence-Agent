import re
import time
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from data_sources.models import utc_now

USER_AGENT = "IPOIntelligenceAgent/1.0"
TRANSIENT = {408, 500, 502, 503, 504}


class ProviderError(Exception):
    def __init__(self, message: str, retry_after: timedelta | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def retry_delay(value: str | None) -> timedelta:
    try:
        if not value:
            return timedelta(minutes=15)
        seconds = int(value) if value.isascii() and value.isdigit() else (
            parsedate_to_datetime(value) - utc_now()
        ).total_seconds()
        return timedelta(seconds=max(60, seconds))
    except (TypeError, ValueError, OverflowError):
        return timedelta(minutes=15)


class PublicHTTP:
    def __init__(self):
        self.robots = {}
        self.paused_until = {}

    def request(self, url: str, accept: str) -> requests.Response:
        for attempt in range(3):
            try:
                response = requests.get(
                    url, headers={"User-Agent": USER_AGENT, "Accept": accept},
                    timeout=(3.05, 8), allow_redirects=False,
                )
            except requests.exceptions.SSLError:
                raise ProviderError("The provider’s TLS connection failed verification.") from None
            except (requests.Timeout, requests.ConnectionError):
                if attempt == 2:
                    raise ProviderError("The provider could not be reached.") from None
            except requests.RequestException:
                raise ProviderError("The provider request failed.") from None
            else:
                if response.status_code == 429:
                    raise ProviderError("The provider is rate limiting requests.",
                                        retry_delay(response.headers.get("Retry-After")))
                if response.status_code not in TRANSIENT or attempt == 2:
                    return response
                delay = response.headers.get("Retry-After")
                if delay:
                    raise ProviderError("The provider asked clients to retry later.", retry_delay(delay))
            time.sleep(0.5 * 2**attempt)
        raise AssertionError("Retry loop did not return")

    def get_json(self, url: str, *, csv=False):
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        now = utc_now()
        paused = self.paused_until.get(origin)
        if paused and paused > now:
            raise ProviderError("The provider asked clients to retry later.", paused - now)
        try:
            return self.fetch_json(url, origin, now, csv=csv)
        except ProviderError as error:
            if error.retry_after is not None:
                self.paused_until[origin] = utc_now() + error.retry_after
            raise

    def fetch_json(self, url: str, origin: str, now, *, csv=False):
        self.check_access(url, origin, now)
        return self.read_json(url, origin, csv=csv)

    def check_access(self, url, origin, now):
        parts = urlsplit(url)
        if origin not in self.robots or now >= self.robots[origin][0]:
            robots_url = origin + "/robots.txt"
            response = self.request(robots_url, "text/plain")
            if response.status_code not in (200, 404):
                raise ProviderError(f"Robots policy unavailable (HTTP {response.status_code}).")
            parser = RobotFileParser(robots_url)
            parser.parse(response.text.splitlines() if response.status_code == 200 else [])
            # urllib.robotparser uses prefix matching and does not implement * or $.
            rules = []
            if response.status_code == 200:
                for line in response.text.splitlines():
                    directive, _, rule = line.split("#", 1)[0].partition(":")
                    if directive.lower().strip() == "disallow" and any(c in rule for c in "*$"):
                        rule = rule.strip()
                        pattern = re.escape(rule.removesuffix("$")).replace(r"\*", ".*")
                        rules.append(pattern + ("$" if rule.endswith("$") else ""))
            delay = parser.crawl_delay(USER_AGENT) or 0
            rate = parser.request_rate(USER_AGENT)
            if rate and rate.requests:
                delay = max(delay, rate.seconds / rate.requests)
            self.robots[origin] = (now + timedelta(hours=1), parser, rules, delay, time.monotonic())
        _, parser, rules, delay, last_request = self.robots[origin]
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        if not parser.can_fetch(USER_AGENT, url) or any(re.match(rule, path) for rule in rules):
            raise ProviderError("The provider’s robots policy disallows this request.")
        time.sleep(max(0, last_request + delay - time.monotonic()))

    def read_json(self, url, origin, *, csv=False):
        expiry, parser, rules, delay, _ = self.robots[origin]
        try:
            response = self.request(url, "text/csv" if csv else "application/json")
        finally:
            self.robots[origin] = (expiry, parser, rules, delay, time.monotonic())
        if response.status_code != 200:
            raise ProviderError(f"Provider returned HTTP {response.status_code}.")
        if csv:
            return response.content.decode("utf-8-sig")
        if "application/json" not in response.headers.get("Content-Type", "").lower():
            raise ProviderError("The provider did not return JSON.")
        try:
            return response.json()
        except ValueError:
            raise ProviderError("The provider returned invalid JSON.") from None
