"""
Gemini tool-calling chat assistant for FlowExtract ('Ask your invoices').
Reuses extract.client and extract.MODEL_CHAIN.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import re
import time
from typing import Any

from google.genai import types

import analytics
import extract
from ui_logic import load_results

logger = logging.getLogger(__name__)

MAX_TOOL_TURNS = 8

CHAT_SYSTEM_PROMPT = """You are an Accounts Payable (AP) analyst assistant for FlowExtract.

Tool selection rules:
- Use get_spend_summary, get_tax_summary, get_tax_breakdown, check_line_item_totals, list_exceptions, or find_invoices for numbers, sums, totals, taxes, line-item math checks, GL categories, review flags, duplicates, and GST mismatches. Note: find_invoices.vendor filters by seller/vendor name only; billing_address / bill_to is NOT a structured field in the Invoice schema (only place_of_supply is structured).
- Use get_tax_breakdown(vendor=..., gl_category=..., group_by="document"|"gl_category"|"vendor") for CGST, SGST, IGST, and total tax breakdowns by document, vendor, or GL category.
- Use check_line_item_totals() to check whether any invoice has a discrepancy between the sum of its line items and its subtotal/total.
- For "list all / every / how many / which invoices" questions about a buyer/billing name, product, HSN code, or specific text term (e.g. "all invoices billed to Shivraj"), use find_text_exact (or find_invoices for seller/category/currency/amount), because they are exhaustive and return every match.
- Use search_invoice_text ONLY for open-ended content questions (late fees, payment terms, what an invoice says about something).
- For multi-part questions, call all independent tools in parallel in a single turn to minimize round-trips.
- Answer ONLY from tool results. Never invent numbers, dates, vendors, or Document IDs.
- Always cite Document IDs (e.g. DOC-0001) when referring to specific invoices, and when a list tool returns a count, state the count in your answer.
- When returning a list of invoices, keep your text summary brief (the UI automatically renders the full structured table of matching invoices below your answer).
- If the tools return no matching records or empty chunks, or if a requested field (like billing_address) is not structured, say so clearly.
- Keep answers concise, plain, and factual."""

TOOL_FUNCTIONS = {
    "get_spend_summary": analytics.get_spend_summary,
    "get_tax_summary": analytics.get_tax_summary,
    "get_tax_breakdown": analytics.get_tax_breakdown,
    "check_line_item_totals": analytics.check_line_item_totals,
    "list_exceptions": analytics.list_exceptions,
    "find_invoices": analytics.find_invoices,
    "find_text_exact": analytics.find_text_exact,
    "search_invoice_text": analytics.search_invoice_text,
}

TOOL_DECLARATIONS = [
    analytics.get_spend_summary,
    analytics.get_tax_summary,
    analytics.get_tax_breakdown,
    analytics.check_line_item_totals,
    analytics.list_exceptions,
    analytics.find_invoices,
    analytics.find_text_exact,
    analytics.search_invoice_text,
]


def _extract_cited_doc_ids(answer_text: str) -> list[str]:
    """Collect unique DOC-XXXX citations actually mentioned in the final answer, preserving order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for m in re.findall(r"\bDOC-\d{4}\b", answer_text or ""):
        if m not in seen:
            seen.add(m)
            ordered.append(m)
    return ordered


def _build_structured_rows(tool_calls_log: list[dict[str, Any]], tool_outputs_log: list[Any]) -> list[dict[str, Any]]:
    """
    For list-type tools (find_invoices, find_text_exact, list_exceptions), look up the
    authoritative vendor, date, and total from load_results() rather than trusting model text.
    """
    list_tool_names = {"find_invoices", "find_text_exact", "list_exceptions"}
    doc_ids: list[str] = []
    seen_ids: set[str] = set()

    for tc, out in zip(tool_calls_log, tool_outputs_log):
        if tc.get("name") not in list_tool_names or not isinstance(out, dict):
            continue
        entries = out.get("invoices") or out.get("matches") or []
        for entry in entries:
            if isinstance(entry, dict):
                did = entry.get("document_id")
                if did and did not in seen_ids:
                    seen_ids.add(did)
                    doc_ids.append(did)

    if not doc_ids:
        return []

    by_doc_id: dict[str, dict[str, Any]] = {}
    for _, jp, res in load_results():
        did = getattr(res, "document_id", None) or f"DOC-{jp.stem}"
        inv = res.invoice
        d = inv.invoice_date
        date_str = d.isoformat() if hasattr(d, "isoformat") else (str(d) if d else "")
        by_doc_id[did] = {
            "document_id": did,
            "invoice_id": jp.stem,
            "vendor": inv.vendor_name or "Unknown Vendor",
            "date": date_str,
            "total": inv.total,
            "currency": (inv.currency or "INR").upper(),
        }

    return [by_doc_id[did] for did in doc_ids if did in by_doc_id]


def _call_model_turn(contents: list[Any], config: types.GenerateContentConfig):
    """Run one Gemini turn across MODEL_CHAIN with transient retry handling."""
    if extract.client is None:
        raise RuntimeError("Missing GOOGLE_API_KEY or GEMINI_API_KEY environment variable.")

    last_error: Exception | None = None
    for model_name in extract.MODEL_CHAIN:
        for attempt in range(1, extract.ATTEMPTS_PER_MODEL + 1):
            try:
                return extract.client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
            except Exception as e:
                last_error = e
                if extract._is_model_unavailable(e):
                    break
                if extract._is_transient(e):
                    if attempt < extract.ATTEMPTS_PER_MODEL:
                        time.sleep(extract.RETRY_DELAY_SECONDS)
                        continue
                    break
                raise

    if extract._is_rate_limit(last_error):
        raise extract.RateLimitError(f"Rate limit exhausted: {last_error}") from last_error
    raise RuntimeError(f"All models failed: {last_error}") from last_error


def _run_single_tool(fn_name: str, fn_args: dict[str, Any]) -> tuple[Any, float]:
    """Execute a single analytics/RAG tool and return (result_obj, duration_ms)."""
    t0 = time.perf_counter()
    fn = TOOL_FUNCTIONS.get(fn_name)
    if fn is None:
        result_obj: Any = {"error": f"Unknown tool: {fn_name}"}
    else:
        try:
            result_obj = fn(**fn_args)
        except Exception as tool_err:
            result_obj = {"error": str(tool_err)}
    duration_ms = round((time.perf_counter() - t0) * 1000, 1)
    return result_obj, duration_ms


def ask_invoices(message: str, history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """
    Execute a multi-turn Gemini tool-calling conversation over deterministic AP analytics and RAG.
    Returns {answer, tool_calls: [{name, args}], sources: [doc_ids], rows, complete, total_ms, timings}.
    """
    q = (message or "").strip()
    if not q:
        raise ValueError("Question cannot be empty.")

    overall_t0 = time.perf_counter()
    timings: list[dict[str, Any]] = []

    contents: list[Any] = []
    if history:
        for turn in history[-6:]:
            role = "user" if turn.get("role") == "user" else "model"
            txt = (turn.get("content") or "").strip()
            if txt:
                contents.append(types.Content(role=role, parts=[types.Part.from_text(text=txt)]))
    contents.append(types.Content(role="user", parts=[types.Part.from_text(text=q)]))

    config = types.GenerateContentConfig(
        system_instruction=CHAT_SYSTEM_PROMPT,
        tools=TOOL_DECLARATIONS,
        temperature=0.0,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )

    tool_calls_log: list[dict[str, Any]] = []
    tool_outputs_log: list[Any] = []

    for turn_idx in range(1, MAX_TOOL_TURNS + 1):
        m_t0 = time.perf_counter()
        response = _call_model_turn(contents, config)
        m_ms = round((time.perf_counter() - m_t0) * 1000, 1)
        timings.append({"step": f"model_turn_{turn_idx}", "duration_ms": m_ms})
        logger.info("ask_invoices model_turn_%d took %.1fms", turn_idx, m_ms)

        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            break

        model_content = candidates[0].content
        contents.append(model_content)

        fn_calls = [p.function_call for p in (model_content.parts or []) if getattr(p, "function_call", None)]
        if not fn_calls:
            answer_text = (getattr(response, "text", None) or "").strip()
            if not answer_text:
                answer_text = "No matching invoice data was found for that question."
            total_ms = round((time.perf_counter() - overall_t0) * 1000, 1)
            logger.info("ask_invoices completed in %.1fms (%d tool calls)", total_ms, len(tool_calls_log))
            return {
                "answer": answer_text,
                "tool_calls": tool_calls_log,
                "sources": _extract_cited_doc_ids(answer_text),
                "rows": _build_structured_rows(tool_calls_log, tool_outputs_log),
                "complete": True,
                "total_ms": total_ms,
                "timings": timings,
            }

        parsed_calls = [(fc.name, dict(fc.args) if fc.args else {}) for fc in fn_calls]
        if len(parsed_calls) == 1:
            fn_name, fn_args = parsed_calls[0]
            results_with_timing = [_run_single_tool(fn_name, fn_args)]
        else:
            with ThreadPoolExecutor(max_workers=min(len(parsed_calls), 6)) as pool:
                futures = [pool.submit(_run_single_tool, name, args) for name, args in parsed_calls]
                results_with_timing = [f.result() for f in futures]

        response_parts: list[types.Part] = []
        for (fn_name, fn_args), (result_obj, t_ms) in zip(parsed_calls, results_with_timing):
            tool_calls_log.append({"name": fn_name, "args": fn_args})
            tool_outputs_log.append(result_obj)
            timings.append({"step": f"tool:{fn_name}", "duration_ms": t_ms})
            logger.info("ask_invoices tool:%s took %.1fms", fn_name, t_ms)
            response_parts.append(
                types.Part.from_function_response(name=fn_name, response={"result": result_obj})
            )

        contents.append(types.Content(role="user", parts=response_parts))

    # Tool-call cap reached: make one final model call with tools disabled to summarize
    # what was gathered so far and explicitly state which parts remain unanswered.
    summary_text = ""
    if tool_calls_log:
        final_contents = list(contents)
        final_contents.append(
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            "You have reached the tool-call limit. Using ONLY the tool results already "
                            "gathered above, summarize what you found so far and explicitly state which "
                            "parts of the user's question could not be answered yet. Do not invent any data."
                        )
                    )
                ],
            )
        )
        final_config = types.GenerateContentConfig(
            system_instruction=CHAT_SYSTEM_PROMPT,
            tools=None,
            temperature=0.0,
        )
        f_t0 = time.perf_counter()
        try:
            final_resp = _call_model_turn(final_contents, final_config)
            summary_text = (getattr(final_resp, "text", None) or "").strip()
        except Exception as final_err:
            logger.warning("ask_invoices final summary call failed: %s", final_err)
        f_ms = round((time.perf_counter() - f_t0) * 1000, 1)
        timings.append({"step": "model_cap_summary", "duration_ms": f_ms})
        logger.info("ask_invoices model_cap_summary took %.1fms", f_ms)

    if not summary_text:
        summary_text = (
            "I reached the tool-call limit before completing all parts of your question."
        )

    total_ms = round((time.perf_counter() - overall_t0) * 1000, 1)
    logger.info("ask_invoices stopped at cap in %.1fms (%d tool calls)", total_ms, len(tool_calls_log))
    return {
        "answer": summary_text,
        "tool_calls": tool_calls_log,
        "sources": _extract_cited_doc_ids(summary_text),
        "rows": [],
        "complete": False,
        "total_ms": total_ms,
        "timings": timings,
    }
