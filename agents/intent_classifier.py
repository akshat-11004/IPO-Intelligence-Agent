import re
from datetime import date, timedelta
from decimal import Decimal

from agents.chat_schemas import Intent, Parameters


PATTERNS = {
    Intent.PREDICTION: r"probabilit|chances? of|predict|guarantee|likelihood|\bodds\b",
    Intent.MODEL_PERFORMANCE: r"\b(?:model (?:accuracy|performance|metadata|validation|metrics|version|last trained|trained on)|model.s (?:actual )?accuracy|which model (?:is|are)|how many ipos (?:was|were).*trained|when was (?:the )?model|accuracy of the model|how accurate is the model)\b",
    Intent.HISTORICAL_SUCCESS: r"\b(?:historic(?:al)? (?:success|hit|achievement) rate|success rate of similar)\b",
    Intent.DATASET_QUALITY: r"\b(?:dataset (?:quality|coverage|size)|historical dataset|training data coverage)\b",
    Intent.UPDATE_STRATEGY: r"\b(?:change|set|update|switch|make)\b.{0,45}\b(?:target|holding|risk|strategy|preference|board)\b|\b(?:prefer|focus on)\s+(?:sme|mainboard)",
    Intent.SHOW_STRATEGY: r"(?:show|what|current|view).{0,28}(?:investment preferences|my (?:investment )?strategy|strategy settings|my (?:profit )?target|risk tolerance)",
    Intent.REFRESH_DATA: r"\b(?:refresh|reload|sync)\b",
    Intent.COMPARE_IPOS: r"\b(?:compar\w*|versus|vs\.?|difference between|which of)\b",
    Intent.RANK_IPOS: r"\b(?:rank|shortlist|top\s+(?:\d+|two|three|four|five)|best match\w*|ipos? (?:best |better )?(?:match|suit|fit)\w*|suitable ipos|find.+suitable)\b",
    Intent.LIST_OPEN_IPOS: r"\b(?:currently open|open (?:mainboard |sme )?ipos?|ipos? (?:are )?open|open for (?:bidding|subscription))\b",
    Intent.LIST_UPCOMING_IPOS: r"\b(?:upcoming|coming next|coming this|opening next|next week|next (?:\d+|few) days)\b",
    Intent.LIST_RECENT_IPOS: r"\b(?:recent(?:ly)? list(?:ed|ings)|last (?:few )?listings|listed (?:ipos|in|last|this)|ipos listed)\b",
    Intent.EXPLAIN_SCORE: r"\bwhy\b.{0,55}\b(?:score|rated|rating|fit|low|high)\b|\b(?:explain|breakdown of)\b.{0,40}\bscore\b",
    Intent.SUITABILITY_SCORE: r"\b(?:suitability|strategy fit|score|how well.+(?:fit|match)|matches my strategy)\b",
    Intent.GMP_ANALYSIS: r"\b(?:gmp|gr[ae]y market(?: premium)?)\b",
    Intent.SUBSCRIPTION_ANALYSIS: r"\b(?:subscri[bpt]\w*|institutional (?:demand|interest)|qib|nii|retail demand|bidding demand)\b",
    Intent.FINANCIAL_ANALYSIS: r"\b(?:fundamentals?|financ\w+|revenue|cash flow|balance sheet|debt|earnings growth)\b",
    Intent.VALUATION_ANALYSIS: r"\b(?:valuat\w+|overpriced|undervalued|expensive|peer multiples?|p/e|p/b)\b",
    Intent.MARKET_ANALYSIS: r"\b(?:market conditions|market sentiment|(?:current |the )market|nifty|vix|sector momentum)\b",
    Intent.RISK_ANALYSIS: r"\b(?:risks?|red flags?|risky|liquidity|litigation)\b",
    Intent.EXIT_CALCULATOR: r"\b(?:sell|selling|exit|break[ -]?even|deadline|stop[ -]?loss|hold for|holding period|profit target|target price)\b",
    Intent.PROFIT_CALCULATOR: r"\b(?:calculate.+(?:profit|return)|how much(?:.+)?(?:profit|make|earn)|net return|profit if|gain if|profit at)\b",
    Intent.IPO_DETAILS: r"\b(?:tell me about|ipo details?|details (?:of|for)|offer terms|lot size|issue price|listing date|when (?:does|will|is))\b",
    Intent.FULL_ANALYSIS: r"\b(?:analy[sz]e|review|assess|research|full analysis|analysis of)\b",
    Intent.HELP: r"\b(?:help|what can you do|how (?:can|do) i use|examples)\b|^(?:hi|hello|hey)[.! ]*$",
}
TYPOS = {
    "analize": "analyse", "anlyse": "analyse", "analye": "analyse", "anlayse": "analyse",
    "comapre": "compare", "compair": "compare", "subcription": "subscription",
    "subscripton": "subscription", "uppcoming": "upcoming", "upcomming": "upcoming",
    "profitt": "profit", "valution": "valuation", "gpm": "gmp", "riskes": "risks",
}
NUMBER = r"[-+]?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?"
MONEY = rf"(?:₹|rs\.?|inr|rupees?)?\s*({NUMBER})(?![\d-]|[.,]\d)"
WORD_COUNTS = {"two": 2, "three": 3, "four": 4, "five": 5}


def normalise(query: str) -> str:
    return re.sub(r"\b[a-z]+\b", lambda match: TYPOS.get(match[0], match[0]), query.casefold())


def extract_parameters(query: str, today: date) -> Parameters:
    q = normalise(query)

    def match(pattern):
        found = re.search(pattern, q)
        return found[1].replace(",", "") if found else None

    def amount(pattern):
        value = match(pattern + MONEY)
        return Decimal(value) if value else None

    def count(pattern):
        value = match(pattern)
        return int(value) if value else None

    issue_price = amount(r"\b(?:issue|entry|purchase|offer|buy) price\b\s*(?:is|of|at|=|:)?\s*")
    sale_price = amount(r"\b(?:(?:sell(?:ing)?|list(?:s|ing)?|exit)\s+at|(?:sale|selling|listing|exit) price\s*(?:is|of|=|:)?)\s*")
    if issue_price is None:
        issue_price = amount(r"\b(?:bought|paid|buy at)\s*(?:at)?\s*")
    target = match(rf"\b(?:target(?: (?:gross )?return)?|profit target|gross return)(?:\s+(?:is|to|of|at|were|was))?\s*({NUMBER})\s*(?:%|percent)")
    if target is None:
        target = match(rf"({NUMBER})\s*(?:%|percent)\s*(?:gross |profit |return )?(?:target|strategy|return strategy)")
    holding = count(r"(?:hold(?:ing)?(?: period)?\s*(?:to|of|for|is|at)?\s*|within\s+)(-?\d+)\s+(?:calendar )?days?")
    if holding is None:
        holding = count(r"(-?\d+)\s*[- ]day\s+holding")
    dates = []
    for item in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", q):
        try:
            dates.append(date.fromisoformat(item))
        except ValueError:
            pass
    start, end, listing_date = None, None, None
    if dates and re.search(r"\b(?:listed? on|listing(?: date)?(?: is| on)?)\s+\d{4}-", q):
        listing_date = dates[0]
    elif dates:
        start = dates[0]
        end = dates[-1] if len(dates) > 1 else start
        if re.search(r"\b(?:since|after)\s+\d{4}-", q):
            end = None
            if "after" in q:
                start = start + timedelta(days=1) if start < date.max else date.max
        elif re.search(r"\bbefore\s+\d{4}-", q):
            start, end = None, end - timedelta(days=1) if end > date.min else date.min
    elif "next week" in q:
        start = today + timedelta(days=7 - today.weekday())
        end = start + timedelta(days=6)
    elif "this week" in q:
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)
    elif "tomorrow" in q:
        start = end = today + timedelta(days=1)
    elif days := count(r"\b(?:next|coming)\s+(\d{1,3})\s+days?"):
        start, end = today + timedelta(days=1), today + timedelta(days=days)
    elif days := count(r"\b(?:last|past)\s+(\d{1,3})\s+days?"):
        start, end = today - timedelta(days=days), today
    main = bool(re.search(r"\bmain[ -]?board\b", q))
    sme = bool(re.search(r"\bsmes?\b", q)) and not re.search(r"\b(?:exclude|no|without)\s+small\b|\b(?:exclude|no|without)\s+smes?\b", q)
    board = ("Mainboard and SME" if main else "SME") if sme else ("Mainboard" if main or re.search(r"\b(?:exclude|no|without)\s+smes?\b", q) else None)
    risk = match(r"\b(low|moderate|medium|high)[ -]risk\b")
    risk = risk or match(r"\brisk(?: tolerance| preference)?\s*(?:to|of|is|=|:)\s*(low|moderate|medium|high)\b")
    if "conservative" in q:
        risk = "low"
    if "aggressive" in q:
        risk = "high"
    threshold = r"(?:of\s+)?(?:above|over|at least|minimum(?: of)?|>=|>)\s*"
    sub = match(rf"\b(?:qib|nii|retail|overall|subscription)(?: subscription)?\s*{threshold}({NUMBER})\s*[x×]")
    sub_category = next((key for key in ("qib", "nii", "retail") if re.search(rf"\b{key}(?: subscription)?\s*{threshold}", q)), "overall")
    gmp = match(rf"\bgmp\s*{threshold}({NUMBER})\s*%")
    gmp_rupees = match(rf"\bgmp\s*{threshold}(?:₹|inr|rs\.?)\s*({NUMBER})")
    top = match(r"\btop\s+(\d{1,3}|two|three|four|five)\b")
    return Parameters(
        board=board, start=start, end=end, listing_date=listing_date,
        issue_price=issue_price, sale_price=sale_price, shares=count(r"(?<![\d.])(-?\d[\d,]*)\s+shares?\b"),
        lots=count(r"(?<![\d.])(-?\d[\d,]*)\s+lots?\b"), profit_target_pct=float(target) if target else None,
        holding_days=holding, risk_tolerance=("Moderate" if risk == "medium" else risk.title()) if risk else None,
        min_subscription=Decimal(sub) if sub else None, subscription_category=sub_category,
        min_gmp=Decimal(gmp) if gmp else None, min_gmp_rupees=Decimal(gmp_rupees) if gmp_rupees else None,
        top=(int(top) if top.isdigit() else WORD_COUNTS[top]) if top else None,
        break_even=bool(re.search(r"break[ -]?even", q)), deadline="deadline" in q,
        net_return="net return" in q, hypothetical=bool(re.search(r"\b(?:what if|suppose|hypothetic\w*|imagine|if i change|if my)\b", q)),
    )


def classify(query: str, params: Parameters) -> list[Intent]:
    q = normalise(query)
    matched = {intent: result.start() for intent, pattern in PATTERNS.items()
               if (result := re.search(pattern, q))}
    def remove(*intents):
        for intent in intents:
            matched.pop(intent, None)

    for intent in (Intent.DATASET_QUALITY, Intent.HISTORICAL_SUCCESS, Intent.MODEL_PERFORMANCE):
        if intent in matched:
            return [intent]
    if Intent.PREDICTION in matched or re.search(
        r"\b(?:estimated (?:listing return|opening gain)|can .{0,25}ipo .{0,25}(?:reach|achieve) .{0,40}(?:target|30 days)"
        r"|highest validated .{0,35}(?:potential|probability)|features .{0,20}influencing)\b", q
    ):
        return [Intent.PREDICTION]
    if Intent.REFRESH_DATA in matched:
        return [Intent.REFRESH_DATA]
    if params.hypothetical:
        remove(Intent.UPDATE_STRATEGY)
        if params.profit_target_pct is not None or params.holding_days is not None:
            remove(Intent.SHOW_STRATEGY, Intent.IPO_DETAILS)
    elif Intent.UPDATE_STRATEGY in matched:
        remove(Intent.SHOW_STRATEGY, Intent.EXIT_CALCULATOR, Intent.RISK_ANALYSIS)
    if Intent.SHOW_STRATEGY in matched and Intent.UPDATE_STRATEGY not in matched:
        remove(Intent.EXIT_CALCULATOR, Intent.RISK_ANALYSIS)
    if Intent.PROFIT_CALCULATOR in matched:
        remove(Intent.IPO_DETAILS)
        if not params.break_even and not params.deadline:
            remove(Intent.EXIT_CALCULATOR)
    if Intent.EXPLAIN_SCORE in matched:
        remove(Intent.SUITABILITY_SCORE)
    if Intent.SUITABILITY_SCORE in matched and re.search(r"\b(?:this|that|it|its) ipo\b|\bhow well\b", q):
        remove(Intent.RANK_IPOS)
    if Intent.FULL_ANALYSIS in matched:
        specialised = (Intent.MARKET_ANALYSIS, Intent.GMP_ANALYSIS, Intent.SUBSCRIPTION_ANALYSIS,
                       Intent.FINANCIAL_ANALYSIS, Intent.VALUATION_ANALYSIS, Intent.RISK_ANALYSIS)
        if any(intent in matched and 0 <= matched[intent] - matched[Intent.FULL_ANALYSIS] <= 19
               for intent in specialised):
            remove(Intent.FULL_ANALYSIS)
    if Intent.RANK_IPOS in matched:
        remove(Intent.SUITABILITY_SCORE, Intent.LIST_OPEN_IPOS, Intent.LIST_UPCOMING_IPOS,
               Intent.LIST_RECENT_IPOS)
        if params.min_gmp is not None or params.min_gmp_rupees is not None:
            remove(Intent.GMP_ANALYSIS)
        if params.min_subscription is not None:
            remove(Intent.SUBSCRIPTION_ANALYSIS)
    if params.hypothetical and (params.profit_target_pct is not None or params.holding_days is not None):
        matched.setdefault(Intent.EXIT_CALCULATOR, len(q))
    if not matched and (params.sale_price is not None and params.issue_price is not None):
        return [Intent.PROFIT_CALCULATOR]
    if not matched and (params.start or params.end) and "ipo" in q:
        return [Intent.LIST_UPCOMING_IPOS]
    return sorted(matched, key=matched.get) or [Intent.UNKNOWN]
