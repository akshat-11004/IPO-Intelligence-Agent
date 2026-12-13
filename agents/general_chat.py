import re

from agents.chat_schemas import Intent
from agents.intent_classifier import normalise


DEFINITIONS = {
    "gmp": (
        "GMP stands for grey market premium. It is an unofficial indication of how much above or below "
        "the IPO offer price a share is quoted before listing. The actual listing price can differ."
    ),
    "ipo": (
        "An IPO is an initial public offering. It lets investors apply to buy a company's shares "
        "as part of its first public offering, usually before the shares start trading on an exchange."
    ),
    "qib": (
        "QIB stands for qualified institutional buyer. The QIB subscription multiple compares the "
        "shares bid for by qualified institutional buyers with the shares reserved for that category."
    ),
    "ipo subscription": (
        "IPO subscription measures demand against the shares on offer. The multiple is the shares "
        "applied for divided by the shares available for the same investor category."
    ),
    "suitability score": (
        "The suitability score combines available evidence about demand, valuation, fundamentals "
        "and market conditions. It is a heuristic for strategy fit. It does not estimate the return or the chance of achieving it."
    ),
}
TOPICS = {**{term: term for term in DEFINITIONS}, "grey market premium": "gmp",
          "gray market premium": "gmp", "initial public offering": "ipo", "subscription": "ipo subscription",
          "qualified institutional buyer": "qib", "qib subscription": "qib", "ipo score": "suitability score"}
TERM_PATTERN = "|".join(re.escape(term) for term in sorted(TOPICS, key=len, reverse=True))
DEFINITION = re.compile(
    rf"(?:what (?:is|are) (?:an? |the )?|what's (?:an? |the )?|what does (?:an? |the )?|"
    rf"(?:define|explain) (?:an? |the )?)({TERM_PATTERN})"
    rf"(?: mean| stand for| in ipos?| for an ipo| in simple terms)?[?.!]*$"
)
GMP_FORMULA = re.compile(
    r"(?:how (?:is|are) (?:the )?gmp(?: percentage)? (?:calculated|worked out)"
    r"|how (?:do (?:i|you)|to) calculate (?:the )?gmp(?: percentage)?)[?.!]*$"
)
CONCEPT_FOLLOW_UP = re.compile(
    r"^(?:and )?(?:how (?:is (?:it|that) calculated|(?:do (?:you|i)|to) calculate (?:it|that))"
    r"|what (?:does (?:it|that) (?:mean|tell me)|if (?:it(?:'s| is)|that(?:'s| is)) negative)"
    r"|why does (?:it|that) matter)[?.!]*$"
)
LIVE_PRICE = re.compile(
    r"\b(?:share price|stock price|trading price|trade price|closing price|closing quote|last traded|trading at|live (?:price|quote)|"
    r"(?:current|latest|today'?s) (?:price|quote)|(?:price|quote) (?:now|today)|clos(?:e|ed) at|last close)\b"
)
LIVE_SUBSCRIPTION = re.compile(
    r"\b(?:(?:subscription|bids?)\s+(?:now|today)|(?:fresh|live|latest|current|today'?s|updated) (?:ipo )?(?:bids?|subscription))\b"
)


def wants_live_price(query: str) -> bool:
    return bool(LIVE_PRICE.search(query))


def general_topic(query, turns) -> str | None:
    q = normalise(query).replace("’", "'")
    definition = DEFINITION.fullmatch(q)
    if definition:
        return TOPICS[definition[1]]
    if GMP_FORMULA.fullmatch(q):
        return "gmp"
    if CONCEPT_FOLLOW_UP.fullmatch(q) and turns and Intent.GENERAL_QUESTION in turns[-1][1].classification.intents:
        for question, response in reversed(turns):
            if Intent.GENERAL_QUESTION not in response.classification.intents:
                break
            definition = DEFINITION.fullmatch(normalise(question).replace("’", "'"))
            if definition:
                return TOPICS[definition[1]]
        return ""
    return None


def offline_answer(query: str, topic: str | None) -> str | None:
    if topic == "gmp":
        q = normalise(query)
        if "calculat" in q or "worked out" in q:
            return ("GMP as a percentage is the unofficial premium divided by the IPO issue price, then multiplied "
                    "by 100. If the final issue price is unavailable, the app can use the top of the price band "
                    "and labels that assumption.")
        if "negative" in q:
            return "Negative GMP means the unofficial pre-listing quote is below the offer price. The listing price can differ."
    return DEFINITIONS.get(topic)
