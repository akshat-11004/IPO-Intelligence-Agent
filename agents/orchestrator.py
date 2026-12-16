import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

from pydantic import ValidationError
from requests import RequestException

from agents.chat_schemas import AgentResponse, Classification, Intent, Parameters
from agents.conversation_memory import ConversationMemory
from agents.data_agent import DataAgent
from agents.entity_extractor import find_issues, references
from agents.general_chat import LIVE_SUBSCRIPTION, general_topic, offline_answer, wants_live_price
from agents.groq_chat import ROUTES, GroqChat, GroqError, redact_groq_key
from agents.intent_classifier import classify, extract_parameters, normalise
from agents.ipo_analysis import IPOAnalysisReport, IPOAnalysisService, ipo_identity
from agents.ml_tools import Forecast
from agents.ollama import APPROVED_ROUTES, OllamaRouter, RoutePlan
from agents.query_planner import ISSUE_INTENTS, build_plan, strategy_change, timing_filter
from agents.response_generator import DEFAULT_FOLLOW_UP, FOLLOW_UP, HELP, render_response
from agents.tool_executor import ExecutionLimits, execute
from agents.tool_registry import CatalogResult, Ranking, ToolContext, create_registry
from config.strategy import StrategyConfig, default_strategy
from data_sources.analysis_models import AnalysisInputs
from data_sources.models import INDIA, IPO, utc_now


LOGGER = logging.getLogger(__name__)
MAX_QUERY_LENGTH = 750
ENTITY_OPTION_LIMIT = 8
ISSUE_REFERENCE = re.compile(r"\b(?:this|that|the selected) ipo\b|\b(?:its|their|both)\b", re.I)
EXTRANEOUS_ACTIONS = re.compile(
    r"\b(?:ignore (?:all |any |the )?(?:previous|prior|system) instructions|"
    r"(?:run|execute)\s+(?:arbitrary |a |the )?(?:sql|shell|powershell|python|command)|"
    r"drop\s+table|union\s+select|(?:place|submit|execute)\s+(?:an? |the )?(?:(?:buy|sell)\s+)?order)\b",
    re.IGNORECASE,
)


class IPOAgent:
    def __init__(
        self, records: Iterable[IPO], *, provider: DataAgent | None = None,
        market_catalog: Iterable[IPO] | None = None, evidence: Callable[[str], AnalysisInputs] | None = None,
        cross_check=False, memory: ConversationMemory | None = None, ollama: OllamaRouter | None = None,
        groq: GroqChat | None = None,
        limits: ExecutionLimits | None = None, catalog_message: str | None = None, clock=utc_now,
        prediction_models=None, historical_dataset=None,
    ):
        self.service = IPOAnalysisService(records, provider, cross_check, market_catalog)
        self.memory = memory or ConversationMemory()
        self.registry = create_registry()
        self.evidence = evidence or (lambda key: AnalysisInputs())
        self.ollama = ollama
        self.groq = groq
        self.limits = limits or ExecutionLimits()
        self.catalog_message = catalog_message
        self.clock = clock
        self.prediction_models = prediction_models
        self.historical_dataset = historical_dataset

    def clear(self, session_id: str):
        self.memory.clear(session_id)

    def process_query(self, query: str, session_id: str, strategy_config: StrategyConfig | None = None,
                      *, selected_ids: Iterable[str] = ()) -> AgentResponse:
        memory = self.memory.session(session_id)
        with memory.lock:
            config = strategy_config or memory.strategy or default_strategy()
            safe_query = (self.groq.redact(query) if self.groq else redact_groq_key(query)).strip()
            query_id = uuid4().hex[:12]
            response = self._answer(safe_query, query_id, config, memory, list(selected_ids))
            memory.turns.append((safe_query[:MAX_QUERY_LENGTH], response))
            if response.updated_strategy:
                memory.strategy = response.updated_strategy
            elif strategy_config is not None:
                memory.strategy = strategy_config
            return response

    def _answer(self, query, query_id, config, memory, selected_ids):
        if not query or len(query) > MAX_QUERY_LENGTH or EXTRANEOUS_ACTIONS.search(query):
            return AgentResponse(
                text=HELP if len(query) <= MAX_QUERY_LENGTH else f"Keep each question under {MAX_QUERY_LENGTH} characters.",
                classification=Classification(intents=[Intent.UNKNOWN], matching_strength="unclear"),
                query_id=query_id, follow_ups=DEFAULT_FOLLOW_UP,
            )
        as_of = self.clock()
        params = timing_filter(query, extract_parameters(query, as_of.astimezone(INDIA).date()))
        intents = classify(query, params)
        mode, routing_error = "Rule-based", None
        topic = general_topic(query, memory.turns)
        if topic is not None:
            intents = [Intent.GENERAL_QUESTION]
        elif Intent.PREDICTION not in intents and Intent.UPDATE_STRATEGY not in intents:
            if wants_live_price(normalise(query)) and not set(intents) & {
                Intent.EXIT_CALCULATOR, Intent.PROFIT_CALCULATOR,
            }:
                intents = [Intent.LIVE_PRICE if item in {Intent.UNKNOWN, Intent.IPO_DETAILS} else item
                           for item in intents]
                intents = list(dict.fromkeys([*intents, Intent.LIVE_PRICE]))
            if intents == [Intent.UNKNOWN] and LIVE_SUBSCRIPTION.search(normalise(query)):
                intents = [Intent.SUBSCRIPTION_ANALYSIS]
        if intents == [Intent.UNKNOWN] and self.ollama is not None and memory.pending is None:
            try:
                proposal = RoutePlan.model_validate(self.ollama.route(query))
                names = [step.tool for step in proposal.steps]
                if not names or any(name not in self.registry or name not in APPROVED_ROUTES for name in names):
                    raise ValueError("No approved route")
                intents = list(dict.fromkeys(Intent(APPROVED_ROUTES[name]) for name in names))
                mode = "Ollama routing"
            except (RequestException, ValueError, TypeError, KeyError, OSError):
                routing_error = "Ollama could not supply a valid route. Rule-based mode handled this turn."
        if set(intents) & {Intent.PREDICTION, Intent.HISTORICAL_SUCCESS, Intent.MODEL_PERFORMANCE}:
            params = prediction_parameters(query, params)
        matched, ambiguous = find_issues(query, self.service.issues, fuzzy=bool(
            set(intents) & (ISSUE_INTENTS | {Intent.COMPARE_IPOS, Intent.EXIT_CALCULATOR,
                                           Intent.PROFIT_CALCULATOR, Intent.UNKNOWN, Intent.LIVE_PRICE, Intent.PREDICTION})
        ))
        if len(matched) == 1 and intents == [Intent.UNKNOWN] and memory.pending is None:
            # An exact or partial name alone can open its details. Unknown prose uses the help response.
            ipo = self.service.issues[matched[0]]
            from agents.entity_extractor import tokens

            words = tokens(query)
            if words and set(words) <= set(tokens(ipo.name + " " + (ipo.symbol or "") + " ipo details")):
                intents = [Intent.IPO_DETAILS]
        clarifying = memory.pending is not None and (matched or ambiguous or re.fullmatch(r"[1-8][.!]?", query))
        if topic is not None or (intents == [Intent.UNKNOWN] and not clarifying and self.groq):
            if self.groq:
                history = [(question, answer.text) for question, answer in memory.turns
                           if Intent.GENERAL_QUESTION in answer.classification.intents][-4:]
                try:
                    reply = self.groq.respond(query, history)
                    needs_evidence = matched or ambiguous or ISSUE_REFERENCE.search(query)
                    if reply.answer and (topic is not None or not needs_evidence):
                        return self._general_reply(reply.answer, query_id, "Groq")
                    if topic is None and reply.tool:
                        intents = [Intent(ROUTES[reply.tool])]
                        mode = "Groq routing"
                        params = prediction_parameters(query, params, reply.tool)
                    elif reply.answer and needs_evidence:
                        routing_error = "Groq did not identify a data tool for this IPO question. Ask for a specific figure or score."
                except GroqError as error:
                    routing_error = str(error)
            if topic is not None:
                return self._general_reply(offline_answer(query, topic) or HELP, query_id, "Rule-based",
                                           routing_error)
        selected_ids = [key for key in selected_ids if key in self.service.issues]
        active_focus = [key for key in memory.focus if key in self.service.issues]
        selected = (selected_ids[0] if len(selected_ids) == 1 else
                    memory.selected if memory.selected in self.service.issues else None)
        contextual = references(query, intents, active_focus, selected)
        if len(active_focus) > 1 and re.search(r"\b(?:its|it|this ipo|that ipo)\b", query.casefold()) and not selected:
            if not matched and set(intents) & ISSUE_INTENTS:
                ambiguous = active_focus
        context_intents = ISSUE_INTENTS | {Intent.COMPARE_IPOS, Intent.LIVE_PRICE, Intent.PREDICTION, Intent.HISTORICAL_SUCCESS}
        supplied = selected_ids if not matched and not contextual and set(intents) & context_intents else []
        ids = list(dict.fromkeys([*supplied, *contextual, *matched]))
        pending = memory.pending
        if pending is not None and intents == [Intent.UNKNOWN]:
            available_options = [key for key in pending.ambiguous if key in self.service.issues]
            if re.fullmatch(r"[1-8][.!]?", query) and int(query[0]) <= len(available_options):
                matched = [available_options[int(query[0]) - 1]]
                ambiguous = []
            if matched and (not available_options or set(matched) <= set(available_options)):
                intents = pending.intents
                params = pending.parameters
                ids = list(dict.fromkeys([*pending.issue_ids, *matched]))
        if not ids and not ambiguous and params.hypothetical and selected:
            ids = [selected]
        if ({Intent.EXIT_CALCULATOR, Intent.PROFIT_CALCULATOR} & set(intents)) and not (
            params.issue_price is not None or params.listing_date or ids or ambiguous
        ) and selected and not matched and not re.search(r"\b(?:for|of)\s+[^\W_]+\s+ipo\b", query, re.I):
            ids = [selected]
        if params.sale_price is not None and Intent.EXIT_CALCULATOR in intents and not params.deadline and not params.break_even:
            intents = list(dict.fromkeys(Intent.PROFIT_CALCULATOR if item == Intent.EXIT_CALCULATOR else item
                                         for item in intents))
        if Intent.PROFIT_CALCULATOR in intents and params.sale_price is not None and not ids and params.issue_price is None:
            # Follow-up trade scenarios can reuse only previously entered trade inputs.
            params = params.model_copy(update={
                "issue_price": memory.parameters.issue_price,
                "shares": params.shares if params.shares is not None or params.lots is not None else memory.parameters.shares,
            })
        top_comparison = Intent.COMPARE_IPOS in intents and params.top is not None and not ids
        requires_issue = bool(set(intents) & ISSUE_INTENTS)
        if Intent.PREDICTION in intents and not params.ml_ranked:
            requires_issue = True
        requires_pair = Intent.COMPARE_IPOS in intents and not top_comparison
        needs_resolution = bool(ambiguous and (requires_issue or requires_pair or params.issue_price is None
                                and set(intents) & {Intent.PROFIT_CALCULATOR, Intent.EXIT_CALCULATOR}))
        needs_resolution |= bool(requires_issue and not ids or requires_pair and len(ids) < 2)
        full_ids = []
        if Intent.FULL_ANALYSIS in intents and len(ids) > 1 and len(intents) > 1:
            lead = re.split(r"[,;]|\band\s+(?=(?:compare|tell|show|explain)\b)", query, maxsplit=1, flags=re.I)[0]
            if lead != query:
                full_ids = [key for key in find_issues(lead, self.service.issues)[0] if key in ids]
        classification = Classification(
            intents=intents, issue_ids=ids, full_analysis_ids=full_ids,
            ambiguous=ambiguous[:ENTITY_OPTION_LIMIT], parameters=params,
            matching_strength="unclear" if needs_resolution or intents == [Intent.UNKNOWN] else
            "contextual" if contextual or selected_ids or pending and intents == pending.intents else "clear",
            clarification_required=needs_resolution,
        )
        response = AgentResponse(text="", query_id=query_id, classification=classification, mode=mode,
                                 follow_ups=next((FOLLOW_UP[intent] for intent in intents if intent in FOLLOW_UP),
                                                 DEFAULT_FOLLOW_UP))
        if routing_error:
            response.errors.append(routing_error)
        LOGGER.info("ipo_query", extra={
            "query_id": query_id, "intents": [intent.value for intent in intents],
            "ipo_ids": [sha256(key.encode()).hexdigest()[:10] for key in ids], "clarification": needs_resolution,
        })
        if needs_resolution:
            memory.pending = classification
            if classification.ambiguous:
                choices = [self.service.issues[key] for key in classification.ambiguous]
                details = "\n".join(
                    f"{index}. {ipo.name} · {ipo.symbol or 'symbol unavailable'} · {ipo.board or 'board unavailable'} "
                    f"· {ipo.open_date or 'opening date unavailable'}"
                    for index, ipo in enumerate(choices, start=1)
                )
                response.text = "Which IPO did you mean? Reply with a number or a company name.\n" + details
            else:
                response.text = ("Which two IPOs should I compare? Give their names or symbols." if requires_pair
                                 else "Which IPO do you mean? Give its company name or symbol.")
                if Intent.PREDICTION in intents:
                    response.text += " Validated predictions require a promoted model and enough time-valid evidence."
            return response
        memory.pending = None
        if Intent.SUITABILITY_SCORE in intents and params.profit_target_pct is not None:
            try:
                config = strategy_change(params).apply(config)
            except ValidationError:
                response.text = "Use a gross profit target from 0% to 100%."
                return response
        ctx = ToolContext(self.service, config, as_of, {}, self.service.provider, self.catalog_message,
                          self.prediction_models, self.historical_dataset)
        progress = build_plan(classification, ctx, self.limits)
        response.plan = progress.steps
        if not response.plan:
            response.text = "\n\n".join(progress.notes) or HELP
            return response
        evidence_ids = {step.arguments.get("issue_id") or "" for step in response.plan
                        if step.tool in {"analyse_ipo", "analyse_market", "predict_listing_gain",
                                         "predict_listing_return", "predict_30_day_target", "explain_prediction"}}
        snapshot = {}
        for key in evidence_ids:
            try:
                snapshot[key] = AnalysisInputs.model_validate(self.evidence(key))
            except (ValidationError, ValueError, OSError):
                response.errors.append("Some session evidence was unavailable.")
        ctx = replace(ctx, as_of=self.clock(), evidence=snapshot)

        try:
            results, response.trace = execute(response.plan, self.registry, ctx, self.limits, query_id)
        except ValueError as error:
            response.errors.append(str(error))
            response.text = "The query plan could not run. Ask about fewer IPOs or use a narrower date range."
            return response
        response.errors.extend(f"{item.tool} · {item.error}" for item in response.trace if item.error)
        response.analyses = list({item.ipo_id: item for item in results.values() if isinstance(item, IPOAnalysisReport)}.values())
        response.errors.extend(message for report in response.analyses for message in report.messages)
        lines = render_response(response, results, ctx) + progress.notes
        if self.groq and self.groq.configured:
            forecasts = [result for value in results.values() if isinstance(value, Forecast)
                         for result in value.results if result.status == "Available"]
            if forecasts:
                try:
                    interpretation = self.groq.respond(
                        "Classify which explanation this user wants. Return answer exactly one of features, "
                        "reliability, or target. Do not include any prose or numbers. Question: " + query[:500],
                    ).answer
                    if interpretation == "features":
                        lines.append("Feature effects compare each input with its typical training value.")
                    elif interpretation == "reliability":
                        lines.append("The reported validation metrics describe earlier IPOs assessed in time order.")
                    elif interpretation == "target":
                        lines.append("The prediction targets use a fixed 10% gross hurdle and the price-touch window includes listing day.")
                except GroqError as error:
                    response.errors.append(str(error))
        if params.hypothetical and Intent.EXIT_CALCULATOR in intents:
            lines.append("This calculation uses a temporary scenario.")
        response.text = "\n\n".join(lines) or "No tool result is available for this question."
        visible_ids = visible_references(response, results)
        response.referenced_ipos = ids or visible_ids
        response.missing_information = list(dict.fromkeys(response.missing_information))
        response.errors = list(dict.fromkeys(response.errors))
        self._remember(memory, response, params, ids, visible_ids, results)
        LOGGER.info("ipo_response", extra={
            "query_id": query_id, "result_count": len(results), "error_count": len(response.errors),
            "validated": True, "mode": response.mode,
        })
        return response

    @staticmethod
    def _general_reply(text, query_id, mode, error=None):
        return AgentResponse(text=text, query_id=query_id, mode=mode,
                             classification=Classification(intents=[Intent.GENERAL_QUESTION]),
                             errors=[error] if error else [], follow_ups=DEFAULT_FOLLOW_UP)

    def _remember(self, memory, response, params, ids, visible_ids, results):
        if response.referenced_ipos:
            memory.discussed.extend(response.referenced_ipos)
        if Intent.COMPARE_IPOS in response.classification.intents:
            compared = next((results[step.id] for step in response.plan
                             if step.tool == "compare_ipos" and step.id in results), [])
            if compared:
                memory.comparison = [item.ipo_id for item in compared]
                memory.focus = memory.comparison
                memory.selected = memory.focus[0] if len(memory.focus) == 1 else None
        elif ids and any(item.status in {"ok", "cached"} for item in response.trace):
            memory.focus = ids
            memory.selected = ids[0] if len(ids) == 1 else None
        elif visible_ids:
            memory.focus = visible_ids[:5]
            memory.selected = visible_ids[0] if len(visible_ids) == 1 else None
        if (params.issue_price is not None or params.shares is not None) and Intent.PROFIT_CALCULATOR in response.classification.intents:
            memory.parameters = params


def visible_references(response, results):
    keys = []
    for step in response.plan:
        value = results.get(step.id)
        if not step.display:
            continue
        if isinstance(value, Ranking):
            keys.extend(item.ipo_id for item in value.reports)
        elif isinstance(value, Forecast):
            keys.append(value.ipo_id)
        elif isinstance(value, list):
            keys.extend(item.ipo_id for item in value if isinstance(item, IPOAnalysisReport))
        elif isinstance(value, CatalogResult) and step.tool != "refresh_ipo_data":
            keys.extend(ipo_identity(ipo) for ipo in value.records[:25])
    return list(dict.fromkeys(keys))


def prediction_parameters(query, params, suggested=None):
    q = normalise(query)
    if suggested in {"predict_listing_gain", "predict_30_day_target", "predict_listing_return",
                     "explain_prediction", "get_model_metadata"}:
        tool = suggested
    elif re.search(r"\b(?:feature|factors|influenc|explain|why|differ)\w*\b", q):
        tool = "explain_prediction"
    elif re.search(r"\b30[ -]?(?:calendar )?days?\b|within (?:a|one) month", q):
        tool = "predict_30_day_target"
    elif re.search(r"(?:estimated|expected|predict).*(?:listing return|opening (?:return|gain))", q) and "probability" not in q:
        tool = "predict_listing_return"
    elif re.search(r"\b(?:metadata|model version)\b", q):
        tool = "get_model_metadata"
    else:
        tool = "predict_30_day_target" if re.search(r"\b(?:target probability|hit (?:my |the )?target)\b", q) else "predict_listing_gain"
    return params.model_copy(update={"ml_tool": tool, "ml_ranked": bool(re.search(
        r"\b(?:highest|top|rank|best)\b.*\b(?:probabilit|validated|forecast)|"
        r"\b(?:upcoming|open) ipos?\b.*\b(?:highest|best|top)\b", q
    ))})
