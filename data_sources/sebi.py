"""Read only public RHP links from SEBI. Keep the raw document in memory."""

import re
import time
from datetime import timedelta

import requests
from pydantic import BaseModel

from data_sources.base_provider import TRANSIENT, USER_AGENT, ProviderError, retry_delay
from data_sources.models import utc_now
from services.opening import identity

ORIGIN = "https://www.sebi.gov.in"
DIRECTORY = ORIGIN + "/sebiweb/home/HomeAction.do?doListing=yes&sid=3&smid=11&ssid=15"
DETAIL = re.compile(r"/filings/public-issues/[a-z]{3}-\d{4}/([a-z0-9-]+)-rhp_\d+\.html", re.IGNORECASE)
PDF = re.compile(r"/sebi_data/attachdocs/[a-z]{3}-\d{4}/[\d_]+\.pdf", re.IGNORECASE)


class Directory(BaseModel):
    links: list[str]

    def lookup(self, name):
        matches = set()
        for link in self.links:
            match = allowed(link, DETAIL)
            if match:
                # Some titles truncate the final "d" of Limited.
                issuer = match[1].removesuffix("-limite").replace("-", " ")
                if identity(issuer) == identity(name):
                    matches.add(link)
        return next(iter(matches)) if len(matches) == 1 else None


def allowed(url, pattern):
    if not url.startswith(ORIGIN + "/") or "?" in url or "#" in url:
        return None
    return pattern.fullmatch(url[len(ORIGIN) :])


def read(http, url):
    pdf = allowed(url, PDF)
    if not (pdf or url == DIRECTORY or allowed(url, DETAIL)):
        raise ProviderError("Unrecognized SEBI document address.")
    limit = (35 if pdf else 2) * 1024**2
    for attempt in range(2):
        now = utc_now()
        if http.paused_until.get(ORIGIN, now) > now:
            raise ProviderError("SEBI has requested a pause.", http.paused_until[ORIGIN] - now)
        http.check_access(url, ORIGIN, now)
        try:
            with requests.get(
                url,
                stream=True,
                headers={"User-Agent": USER_AGENT},
                allow_redirects=False,
                timeout=(3.05, 18),
            ) as response:
                status = response.status_code
                retry = response.headers.get("Retry-After")
                if status == 429 or (retry and status in TRANSIENT):
                    delay = retry_delay(retry)
                    http.paused_until[ORIGIN] = utc_now() + delay
                    raise ProviderError("SEBI has requested a pause.", delay)
                if status == 200:
                    if int(response.headers.get("Content-Length", 0)) > limit:
                        raise ProviderError("SEBI document exceeds the download limit.")
                    body = bytearray()
                    for part in response.iter_content(65536):
                        body.extend(part)
                        if len(body) > limit:
                            raise ProviderError("SEBI document exceeds the download limit.")
                        if (utc_now() - now).total_seconds() > (90 if pdf else 20):
                            raise ProviderError("SEBI download timed out. Try refreshing later.")
                    if pdf and not body.startswith(b"%PDF-"):
                        raise ProviderError("SEBI did not return a PDF.")
                    return bytes(body)
                if status not in TRANSIENT or attempt:
                    raise ProviderError(f"SEBI returned HTTP {status}.")
        except requests.exceptions.SSLError:
            raise ProviderError("SEBI certificate verification failed.") from None
        except requests.RequestException:
            if attempt:
                raise ProviderError("Could not download the complete SEBI document.") from None
        finally:
            http.robots[ORIGIN] = (*http.robots[ORIGIN][:-1], time.monotonic())
        time.sleep(0.5)


def directory(http):
    html = read(http, DIRECTORY).decode("utf8", "replace")
    links = [u for u in re.findall(r"""href=["']([^"']+)["']""", html, re.IGNORECASE) if allowed(u, DETAIL)]
    if not links:
        raise ProviderError("SEBI's recent RHP list is unavailable.")
    return Directory(links=links)


def resolve(http, link):
    if allowed(link, PDF):
        return link
    if allowed(link, DETAIL):
        html = read(http, link).decode("utf8", "replace")
        urls = {u for u in re.findall(r"""[?&]file=([^"'\s]+)""", html) if allowed(u, PDF)}
        if len(urls) == 1:
            return urls.pop()
    raise ProviderError("No unique SEBI prospectus PDF was found.", timedelta(hours=2))


def filing_key(ipo):
    return f"sebi:rhp:v3:{identity(ipo.name)}:{ipo.open_date}:{ipo.close_date}"
