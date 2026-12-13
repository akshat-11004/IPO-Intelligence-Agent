import argparse
import json
import sqlite3
import sys

from agents.data_agent import DataAgent
from agents.groq_chat import GroqChat
from agents.ipo_analysis import IPOAnalysisService, ipo_identity
from agents.ollama import OllamaRouter, OllamaSettings
from agents.orchestrator import IPOAgent
from config.settings import cache_path, public_enabled, refresh_minutes, subscription_enabled
from data_sources.analysis_models import AnalysisInputs
from data_sources.models import INDIA, utc_now
from database.repository import PublicCache
from ui.analysis_demo import demo_inputs, demo_listing_sample
from ui.demo import demo_records


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Research Indian IPOs from the terminal.")
    parser.add_argument("question", nargs="?", help="One question. Omit it for a conversation.")
    parser.add_argument("--demo", action="store_true", help="Use fictional fixtures.")
    parser.add_argument("--ollama-model", help="An installed local Ollama model.")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    opts = parser.parse_args()
    provider = None
    message = None
    evidence = None
    market_catalog = None
    if opts.demo:
        print("Fictional demo data.")
        records = demo_records(utc_now().astimezone(INDIA).date())
        lookup = {ipo_identity(ipo): ipo for ipo in records}

        def evidence(key):
            ipo = lookup.get(key) or (records[0] if not key else None)
            return demo_inputs(ipo) if ipo else AnalysisInputs()

        market_catalog = demo_listing_sample()
    elif public_enabled():
        records = []
        try:
            provider = DataAgent(PublicCache(cache_path()), refresh_minutes())
            result = provider.catalog()
            message = result.message
            if result.data:
                records = result.data.records
        except (OSError, sqlite3.Error):
            message = "The public cache is unavailable."
    else:
        records = []
        message = "Public feeds are disabled. Use --demo for fictional IPOs."
    if message:
        print(message)
    router = OllamaRouter(OllamaSettings(model=opts.ollama_model, url=opts.ollama_url)) if opts.ollama_model else None
    agent = IPOAgent(records, provider=provider, market_catalog=market_catalog, evidence=evidence,
                     cross_check=subscription_enabled(), ollama=router, groq=None if router else GroqChat.from_settings(),
                     catalog_message=message)
    if opts.question:
        display(agent.process_query(opts.question, "terminal"))
        return
    while True:
        try:
            question = input("IPO question (or /quit) > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if question == "/quit":
            break
        if question == "/clear":
            agent.clear("terminal")
        elif question:
            reply = agent.process_query(question, "terminal")
            display(reply)
            if provider and any(item.tool == "refresh_ipo_data" and item.status == "ok" for item in reply.trace):
                try:
                    latest = provider.catalog()
                    if latest.data:
                        agent.service = IPOAnalysisService(latest.data.records, provider, subscription_enabled())
                        agent.catalog_message = latest.message
                except (OSError, sqlite3.Error):
                    print("The refreshed catalog could not be reopened.")


def display(response):
    print(response.text)
    for table in response.tables:
        print(f"\n{table.title}")
        for row in table.rows:
            print(json.dumps(row, ensure_ascii=False))
    for source in response.sources[:12]:
        print(f"{source.name} · {source.observed_at or source.snapshot_at or source.retrieved_at} · {source.url or 'Local evidence'}")
    for error in response.errors:
        print(error)


if __name__ == "__main__":
    main()
