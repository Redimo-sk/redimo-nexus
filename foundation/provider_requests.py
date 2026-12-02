# SPDX-License-Identifier: AGPL-3.0-only
# Additional terms under AGPL-3.0 section 7: see ADDITIONAL-TERMS.md
"""Owner proposals. Names and documentation references are inert data."""
import hashlib
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from l0_catalog import catalogue


class InvalidProposal(ValueError):
    pass


def folded(value):
    return "".join(ch for ch in unicodedata.normalize("NFKD",value).casefold() if ch.isalnum())


def validate(payload):
    if set(payload)-{"name","documentation_url"} or not isinstance(payload.get("name"),str):
        raise InvalidProposal("invalid")
    name=unicodedata.normalize("NFKC",payload["name"]).strip()
    if not 2<=len(name)<=100 or not all(c.isalnum() or c in " .-+&'()" for c in name):
        raise InvalidProposal("invalid")
    slug=folded(name)
    if len(slug)<2 or re.match(r"^(sk-|gh[pousr]_|AIza|Bearer )",name,re.I):
        raise InvalidProposal("invalid")
    url=payload.get("documentation_url","")
    if not isinstance(url,str) or len(url)>512:
        raise InvalidProposal("invalid")
    host=""
    if url:
        try:
            parts=urlsplit(url)
            host=parts.hostname or ""
            if (not url.isascii() or not url.startswith("https://") or
                    not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",host)
                    or parts.netloc.lower()!=host or any(c in url for c in "\\?#")
                    or not re.fullmatch(r"(?:/[A-Za-z0-9_./~%-]*)?",parts.path)):
                raise InvalidProposal("invalid")
        except ValueError:
            raise InvalidProposal("invalid") from None
    joined=(slug, folded(unquote(url)))
    if (any(word in value for word in ("google","gemini","vertex","deepmind","gemma") for value in joined)
            or slug in ("gcp","aistudio","alphabet","alphabetinc","bard") or host in ("g.co","goo.gl","ai.dev") or host.endswith(".goog")):
        raise InvalidProposal("excluded")
    return name,url,slug


class InactiveOwner(PermissionError):
    pass


def require_active_owner(cur):
    # This first-thread view is scoped to the currently active foundation owner.
    cur.execute("SELECT id FROM owner_console_threads WHERE thread_key='first' LOCK IN SHARE MODE")
    if cur.fetchone() is None:
        raise InactiveOwner()


def proposals(store, payload=None):
    if payload is not None:
        with store.cursor() as cur:
            require_active_owner(cur)
            name,url,slug=validate(payload)
            slots=catalogue(cur)
            for slot in slots:
                aliases=[slot["provider_key"],slot["display_name"],slot["selector_label"],
                         *slot["selector_label"].split(" / ")]
                if slug in map(folded,aliases):
                    raise InvalidProposal("supported")
            key=hashlib.sha256(slug.encode()).hexdigest()
            try:
                cur.execute("CALL owner_propose_l0_provider(%s,%s,%s)",(key,name,url))
            except store.driver.MySQLError as err:
                if err.args == (1644,"provider_proposal_forbidden"):
                    raise InactiveOwner() from None
                raise
            while cur.nextset():
                pass
    # Duplicate insertions can wait for another transaction. Read the committed winner in a fresh snapshot.
    with store.cursor() as cur:
        require_active_owner(cur)
        cur.execute("SELECT name,documentation_url FROM owner_console_provider_proposals ORDER BY name")
        return {"proposals":list(cur.fetchall())}
