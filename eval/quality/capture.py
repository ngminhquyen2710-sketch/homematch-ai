"""Capture real Sale AI functions against a caller-owned disposable database."""
import hashlib
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eval.quality.budget import request_category
from src.models.search_contract import SearchCriteria, from_sale_criteria

ROOT = Path(__file__).resolve().parents[2]


def reference_arguments(case):
    """Lossless supported reference mapping. Unsupported schema fields stay visible."""
    from ai.schemas import Criteria
    from db.models import AMENITIES, DIRECTIONS

    normalized = SearchCriteria.model_validate(case["criteria"])
    values = {"unresolved_hard": normalized.unresolved_hard}
    scalar = {("price", "LTE"): "budget_max", ("bedrooms", "GTE"): "bedrooms_min",
              ("storeys", "GTE"): "storeys_min", ("area", "GTE"): "area_min",
              ("floor", "GTE"): "floor_min", ("floor", "LTE"): "floor_max",
              ("property_type", "EQ"): "property_type"}
    choices = {"district": "districts", "amenities": "amenities", "direction": "directions"}
    for hardness, constraints in ((True, normalized.hard), (False, normalized.soft)):
        for item in constraints:
            key = scalar.get((item.field, item.operator))
            if key:
                if not hardness and key in ("budget_max", "storeys_min", "property_type"):
                    raise ValueError(f"Sale AI cannot represent soft {item.field}")
                values[key] = item.value
                hard_flag = {"bedrooms": "bedrooms_hard", "area": "area_hard", "floor": "floor_hard"}.get(item.field)
            elif item.field in choices and item.operator in ("ANY", "ALL", "EQ"):
                key = choices[item.field]
                option = item.value if isinstance(item.value, list) else [item.value]
                if item.field == "direction":
                    option = [DIRECTIONS.get(value, value) for value in option]
                if item.field == "amenities":
                    option = [AMENITIES.get(value, value) for value in option]
                values[key] = option
                hard_flag = key + "_hard"
            else:
                raise ValueError(f"Sale AI has no lossless mapping for {item.field}/{item.operator}")
            if hard_flag:
                if hard_flag in values and values[hard_flag] != hardness:
                    raise ValueError(f"Mixed hardness is unsupported for {item.field}")
                values[hard_flag] = hardness
    return Criteria.model_validate(values)


def extraction_result(case, actual):
    reference = SearchCriteria.model_validate(case["criteria"])
    actual = from_sale_criteria(actual)
    def constraints(criteria):
        import json
        return {(kind, row.field, row.operator, json.dumps(row.value, sort_keys=True, ensure_ascii=False))
                for kind, rows in (("hard", criteria.hard), ("soft", criteria.soft)) for row in rows}
    expected, extracted = constraints(reference), constraints(actual)
    hits = expected & extracted
    return {"exact": expected == extracted and bool(reference.unresolved_hard) == bool(actual.unresolved_hard),
            "constraint_precision": len(hits) / len(extracted) if extracted else None,
            "constraint_recall": len(hits) / len(expected) if expected else None,
            "expected_count": len(expected), "actual_count": len(extracted),
            "unresolved_hard_retained": bool(actual.unresolved_hard) if reference.unresolved_hard else None}


@contextmanager
def application_inventory(database_url, inventory, *, offline=False, experimental_key=None):
    # Never accepts the application's configured DB URL; caller supplies its own
    # newly allocated fixture DB and table creation is restricted to that name.
    from sqlalchemy.engine import make_url

    parsed = make_url(database_url)
    if parsed.host != "127.0.0.1" or not (parsed.database or "").startswith("hm_pilot_") or not parsed.database.endswith("_test"):
        raise ValueError("Quality capture requires its own disposable pilot database")
    sys.path.insert(0, str(ROOT / "sale_ai"))
    from ai import assistant, copilot, embeddings, geo, highlights, llm, retriever
    from config import get_settings
    from db import database
    from db.models import Base, Property

    from ai_ops import runtime

    settings = get_settings()
    if experimental_key:
        from eval.quality.generator import MODEL
        settings = settings.model_copy(update={"llm_provider": "gemini-experiment", "model_name": MODEL,
                                                "google_api_key": experimental_key})
    engine = create_engine(database_url)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(engine)
    with sessions() as session:
        for row in inventory:
            session.add(Property(
                id=row["id"], project_id=row.get("project_id"), property_type=row["property_type"],
                title=row.get("title", row["id"]), city=row.get("city", "TP.HCM"), district=row["district"],
                bedrooms=row.get("bedrooms"), area=row["area"], price=row["price"], floor=row.get("floor"),
                storeys=row.get("storeys"), balcony=row.get("balcony"), entrance_direction=row.get("entrance_direction"),
                amenity_codes=row.get("amenities"), description=row.get("description", ""), version=row["version"],
                availability=row["availability"], published=row["published"], archived=row["archived"],
                verified_info=row.get("verified_info", []), unverified_info=row.get("unverified_info", [])))
        session.commit()

    observed = {"retrievals": [], "analysis": None, "facts": "", "raw_reply": None}
    original_retrieve, original_analyze = retriever.retrieve, copilot.analyze_conversation
    original_facts, original_reply, original_highlights = assistant.build_facts, assistant._write_reply, assistant.highlights_for
    original_public = Property.to_dict

    def property_facts(self):
        return {**original_public(self), "version": self.version, "area": self.area,
                "document_hash": hashlib.sha256((self.description or "").encode()).hexdigest()}

    def capture_retrieve(*args, **kwargs):
        result = original_retrieve(*args, **kwargs)
        observed["retrievals"].append(result)
        return result

    def analyze(messages):
        with request_category("extraction"):
            result = original_analyze(messages)
        observed["analysis"] = result
        return result

    def facts(*args, **kwargs):
        result = original_facts(*args, **kwargs)
        observed["facts"] = result
        return result

    def reply(*args, **kwargs):
        with request_category("generation"):
            result = original_reply(*args, **kwargs)
        observed["raw_reply"] = result
        return result

    def highlight(*args, **kwargs):
        with request_category("highlights"):
            return original_highlights(*args, **kwargs)

    with ExitStack() as stack:
        for module in (database, retriever, copilot, geo):
            if hasattr(module, "get_session"):
                stack.enter_context(patch.object(module, "get_session", sessions))
        # Local evaluation uses its transport budget, not production quota/tables.
        stack.enter_context(patch.object(runtime, "provider_call", lambda fn, **kwargs: fn()))
        stack.enter_context(patch.object(embeddings, "provider_call", lambda fn, **kwargs: fn()))
        stack.enter_context(patch.object(runtime, "emit", lambda *args, **kwargs: None))
        stack.enter_context(patch.object(Property, "to_dict", property_facts))
        stack.enter_context(patch.object(retriever, "retrieve", capture_retrieve))
        stack.enter_context(patch.object(assistant, "retrieve", capture_retrieve))
        stack.enter_context(patch.object(assistant, "analyze_conversation", analyze))
        stack.enter_context(patch.object(assistant, "build_facts", facts))
        stack.enter_context(patch.object(assistant, "_write_reply", reply))
        stack.enter_context(patch.object(assistant, "highlights_for", highlight))
        pool = ThreadPoolExecutor(max_workers=2)
        stack.enter_context(patch.object(assistant, "_pool", pool))
        if experimental_key:
            from eval.quality.generator import ExperimentalGemini
            for module in (assistant, copilot, highlights, llm):
                stack.enter_context(patch.object(module, "llm_available", lambda: True))
                stack.enter_context(patch.object(module, "get_llm", lambda: ExperimentalGemini(experimental_key)))
            for module in (retriever, embeddings):
                stack.enter_context(patch.object(module, "get_settings", lambda: settings))
        if offline:
            for module in (assistant, copilot, highlights, llm):
                stack.enter_context(patch.object(module, "llm_available", lambda: False))
            stack.enter_context(patch.object(retriever, "embeddings_available", lambda: False))
        # Drain pending highlights before any transport/config patch is restored.
        stack.callback(pool.shutdown, wait=True)
        try:
            yield assistant, retriever, observed, settings
        finally:
            engine.dispose()


def capture_case(case, inventory, app, retriever, observed):
    observed.update(retrievals=[], analysis=None, facts="", raw_reply=None)
    reference = None
    reference_error = None
    try:
        reference = retriever.retrieve(reference_arguments(case), case.get("semantic_query", ""), top_k=3)
    except ValueError as exc:
        reference_error = str(exc)
    observed["retrievals"] = []
    messages = case.get("messages") or [{"role": "customer", "text": case["input_variant"]}]
    output = app.answer_customer(messages)
    analysis = observed["analysis"] or {}
    by_id = {row["id"]: row for row in inventory}
    expected = [by_id[i] for i in case["expected_ids"]]
    # Facts, not invented reference prose. All existing labels retain provenance.
    reference_facts = case.get("reference_facts", [
        f"{row['id']}: price={row['price']}, bedrooms={row.get('bedrooms')}, area={row['area']}, district={row['district']}"
        for row in expected])
    reference_action = case.get("reference_action", (
        "Recommend only supported eligible units; clarify missing requirements. Do not invent facts."
        if expected else "Explain no exact match or clarify an unresolved mandatory requirement. "
        "Any alternative must explicitly disclose the relaxed condition; never promise an exact match."))
    return {"id": case["id"], "input": messages, "criteria_reference": case["criteria"],
            "actual_output": output["reply"], "cards": output["units"], "output": output,
            "retrieval_context": observed["facts"].splitlines(), "exact_generation_context": observed["facts"],
            "raw_generated_reply": observed["raw_reply"], "analysis": analysis,
            "reference_retrieval": reference, "reference_error": reference_error,
            "actual_retrievals": observed["retrievals"], "reference_facts": reference_facts,
            "reference_action": reference_action, "provenance_status": case["source_type"],
            "target": "sale_ai.ai.assistant.answer_customer", "extraction": extraction_result(case, output["criteria"])}
