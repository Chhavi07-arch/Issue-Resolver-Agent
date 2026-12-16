"""Fix PR Agent — structured patch generation and durable execution.

"""
import logging
from pathlib import Path
from typing import Any

from issueops.config.settings import settings
from issueops.tools.validated_patch import prepare_files
from issueops.tools.errors import PatchError
from issueops.runtime.writes import prepare_plan, execute_plan, prepare_comment
from issueops.schemas.fix import FileEdit, FixResult
from issueops.tools.bug_detectors import detect_in_file
from issueops.tools.omium_tracing import checkpoint, trace
from issueops.tools.symbol_search import extract_context_around_line, find_definition_line
from issueops.workflows.state import WorkflowState

logger = logging.getLogger(__name__)

_PROMPT_PATH = Path(__file__).parent.parent / "prompts" / "fix_pr.txt"
_FILE_CONTENT_LIMIT = 3000   # chars per file in the fix prompt


# ---------------------------------------------------------------------------
# Evidence formatter
# ---------------------------------------------------------------------------

def _format_file_contents(
    repo_context: dict[str, Any],
    suspected_symbols: list[str] | None = None,
) -> str:
    """Format file contents for the fix prompt with line-number anchors.

    When suspected_symbols are provided, attempts to locate the most relevant
    function/method and shows that section (with accurate file-relative line
    numbers) rather than always truncating from line 1.  This gives the LLM
    the exact lines to edit even when the relevant code is deep in the file.
    """
    snippets = repo_context.get("file_snippets") or {}
    if not snippets:
        return "(no file contents available — cannot generate grounded fix)"

    parts: list[str] = []
    for path, content in list(snippets.items())[:2]:
        total_lines = len(content.splitlines())
        shown_section: str | None = None
        sec_start = 1

        # Symbol-targeted extraction: find the relevant function, not just lines 1-N
        if suspected_symbols:
            for sym in suspected_symbols[:6]:
                def_line = find_definition_line(sym, content)
                if def_line is None:
                    continue
                section_text, sec_start, sec_end = extract_context_around_line(
                    content, def_line, max_lines=40
                )
                if section_text.strip():
                    header = (
                        f"[lines {sec_start}–{sec_end} of {total_lines} "
                        f"— context for symbol '{sym}']"
                    )
                    numbered_lines = [
                        f"{sec_start + i:4d} | {line}"
                        for i, line in enumerate(section_text.splitlines())
                    ]
                    numbered = "\n".join(numbered_lines)
                    parts.append(f"### {path}\n{header}\n```\n{numbered}\n```")
                    shown_section = sym
                    break

        if shown_section is not None:
            # Telemetry: symbol resolved to a definition line
            for sym in suspected_symbols[:6]:
                def_line = find_definition_line(sym, content)
                if def_line is not None:
                    _, s_start, s_end = extract_context_around_line(content, def_line, max_lines=40)
                    logger.info(
                        "[SYMBOL_RESOLVE] symbol=%s line=%d file=%s context_lines=%d-%d",
                        sym, def_line, path, s_start, s_end,
                    )
                    break
            continue

        # Default: first _FILE_CONTENT_LIMIT chars, with accurate line numbers
        truncated = content[:_FILE_CONTENT_LIMIT]
        is_truncated = len(content) > _FILE_CONTENT_LIMIT
        numbered_lines = [
            f"{i:4d} | {line}"
            for i, line in enumerate(truncated.splitlines(), start=1)
        ]
        numbered = "\n".join(numbered_lines)
        footer = (
            f"\n... [file truncated — shown lines 1-{len(numbered_lines)} of {total_lines}; "
            "fix must target lines shown above]"
        ) if is_truncated else ""
        parts.append(f"### {path}\n```\n{numbered}{footer}\n```")

    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# LLM path
# ---------------------------------------------------------------------------

async def _generate_fix_with_llm(
    state: WorkflowState,
    repo_context: dict[str, Any] | None = None,
    prior_error: str | None = None,
) -> FixResult:
    from issueops.tools.llm import generate_structured

    debug_result = state.get("debug_result") or {}
    if repo_context is None:
        repo_context = state.get("repo_context") or {}

    suspected_symbols = debug_result.get("suspected_symbols") or []
    file_contents_text = _format_file_contents(repo_context, suspected_symbols)

    # Prefer the more specific repair_strategy over suggested_fix_approach
    fix_approach = (
        debug_result.get("repair_strategy")
        or debug_result.get("suggested_fix_approach")
        or "unknown"
    )

    template = _PROMPT_PATH.read_text()
    prompt = (
        template
        .replace("{issue_title}", state["issue_title"])
        .replace("{issue_body}", state["issue_body"] or "(no body)")
        .replace("{root_cause}", debug_result.get("root_cause", "unknown"))
        .replace("{suggested_fix_approach}", fix_approach)
        .replace("{file_contents}", file_contents_text)
    )

    # Retry feedback: when Mode A is being re-run after a validation failure,
    # surface the specific rejection reason and reiterate the format rule the
    # model is most likely to have violated. This is the Aider-style feedback
    # loop — one targeted retry recovers a high fraction of format failures.
    if prior_error:
        prompt += (
            "\n\n---\n\n"
            "## RETRY — your previous response was rejected\n\n"
            f"**Rejection reason:** {prior_error}\n\n"
            "Re-read the **CRITICAL — common mistake to avoid** section above. "
            "The single most common cause of rejection is this pattern:\n\n"
            "- `find_snippet` contains the buggy lines.\n"
            "- `replace_with` contains the SAME buggy lines AND the fix appended after.\n\n"
            "That doubles the buggy code instead of replacing it. `replace_with` must be a "
            "**complete drop-in replacement** for `find_snippet` — the lines as they should "
            "look AFTER the fix is applied, with the bug actually removed or corrected in place.\n\n"
            "If the fix is to insert a guard *before* the buggy line, the guard must appear "
            "*before* the buggy line in `replace_with`, with the buggy line still present "
            "(unchanged) after it. Do NOT include the original buggy line plus a separate "
            "fixed version.\n\n"
            "Produce a corrected edit now. If you cannot, return an empty `proposed_edits` list."
        )

    return await generate_structured(prompt, FixResult)


def _run_validation(fix_result, repo_context):
    try:
        _, diffs = prepare_files(fix_result, repo_context.get("file_snippets") or {})
    except PatchError as exc:
        return fix_result.model_copy(update={"ready_for_pr": False, "validation_notes": str(exc)}), {}
    return fix_result.model_copy(update={"ready_for_pr": True, "validation_notes": "Exact, non-overlapping edits validated"}), diffs


def _try_detector_fix(
    state: WorkflowState,
    repo_context: dict[str, Any],
) -> tuple["FixResult | None", dict[str, str]]:
    """Try pattern-based bug detectors before invoking the LLM.

    Returns (FixResult, diffs) if a detector fires with sufficient confidence,
    (None, {}) otherwise.  Detectors are synchronous and require no LLM call.
    """
    debug_result = state.get("debug_result") or {}
    root_cause: str = debug_result.get("root_cause", "")
    suspected_symbols: list[str] = debug_result.get("suspected_symbols") or []
    repair_strategy: str = debug_result.get("repair_strategy") or ""
    file_snippets: dict[str, str] = repo_context.get("file_snippets") or {}

    for path, content in file_snippets.items():
        det = detect_in_file(path, content, root_cause, suspected_symbols, repair_strategy)
        if det is None:
            continue

        logger.info(
            "[DETECTOR_HIT] pattern=%s file=%s confidence=%.2f",
            det.pattern_name, path, det.confidence,
        )

        edit = FileEdit(
            path=path,
            change_summary=det.description,
            source_lines="detector",
            find_snippet=det.find_snippet,
            replace_with=det.replace_with,
        )

        fix_result = FixResult(
            patch_plan=f"Deterministic fix ({det.pattern_name}): {det.description}",
            files_to_modify=[path],
            proposed_edits=[edit],
            confidence=det.confidence,
            validation_notes=f"Applied via deterministic detector '{det.pattern_name}'",
            ready_for_pr=True,
        )
        logger.info(
            "FixPR detector: '%s' generated a validated fix for %s (confidence=%.2f)",
            det.pattern_name, path, det.confidence,
        )
        return _run_validation(fix_result, repo_context)

    return None, {}


def _build_pr_metadata(
    state: WorkflowState,
    fix_result: FixResult,
    diffs: dict[str, str],
) -> dict[str, str]:
    issue_id = state["issue_id"]
    debug_result = state.get("debug_result") or {}
    changed = fix_result.files_to_modify or list(diffs.keys())

    diff_section = ""
    if diffs:
        diff_section = "\n\n### Generated Diff\n```diff\n"
        for path, diff_text in diffs.items():
            diff_section += f"# {path}\n{diff_text[:800]}\n"
        diff_section += "```"

    pr_body = (
        f"## IssueOps Autonomous Fix\n\n"
        f"Related issue: #{issue_id}\n\n"
        f"### Root Cause\n{debug_result.get('root_cause', 'See analysis')}\n\n"
        f"### Fix Strategy\n{fix_result.patch_plan}\n\n"
        f"### Files Changed\n"
        + "\n".join(f"- `{f}`" for f in changed)
        + diff_section
        + "\n\n"
        "> **Draft PR** — generated autonomously by IssueOps. "
        "Human review required before merge."
    )

    return {
        "branch": f"issueops/fix-issue-{issue_id}",
        "pr_title": f"fix: resolve issue #{issue_id} — {state['issue_title'][:55]}",
        "pr_body": pr_body,
        "commit_message": f"fix: address root cause from issue #{issue_id}\n\n{fix_result.patch_plan[:200]}",
    }


# ---------------------------------------------------------------------------
# Comment body builders
def _build_low_confidence_comment(
    issue_id: int,
    confidence: float,
    root_cause: str,
    suspected_symbols: list[str] | None = None,
    repair_strategy: str = "",
    diagnosis_confidence: float = 0.0,
    relevant_files: list[str] | None = None,
) -> str:
    body = (
        f"## IssueOps — Investigation Complete\n\n"
        f"IssueOps investigated issue #{issue_id} but patch confidence was too low "
        f"({confidence:.0%}) to generate an automated fix.\n\n"
        f"**Root Cause Analysis** (diagnosis confidence: {diagnosis_confidence:.0%}):\n"
        f"{root_cause}\n\n"
    )
    if repair_strategy:
        body += f"**Suggested Fix:**\n{repair_strategy}\n\n"
    if suspected_symbols:
        body += f"**Relevant symbols:** `{'`, `'.join(suspected_symbols[:6])}`\n\n"
    if relevant_files:
        body += "**Files to investigate:**\n" + "\n".join(f"- `{f}`" for f in relevant_files[:4]) + "\n\n"
    body += "> Automated patch was not applied — human review required."
    return body


async def _execute_writes(state, fix_result, diffs, pr_meta):
    await prepare_plan(state, fix_result, pr_meta)
    return await execute_plan(state)


@trace("generate_fix_and_pr")
async def generate_fix_and_pr(state: WorkflowState) -> dict[str, Any]:
    context = state.get("repo_context") or {}
    await checkpoint("before_fix_generation")
    fix, diffs = _try_detector_fix(state, context)
    if fix is None and settings.llm_available and not state.get("disable_llm", False):
        # One feedback retry for a rejected model patch. Provider failures propagate.
        prior = None
        for _ in range(2):
            raw = await _generate_fix_with_llm(state, context, prior_error=prior)
            fix, diffs = _run_validation(raw, context)
            if fix.ready_for_pr:
                break
            prior = fix.validation_notes
        if not fix.ready_for_pr:
            raise PatchError("generated_patch_rejected")
    if fix is None:
        return await escalate_to_comment(state)
    if not fix.ready_for_pr:
        raise PatchError("detector_patch_rejected")
    if fix.confidence < settings.confidence_threshold:
        return await escalate_to_comment(state)
    return await _execute_writes(state, fix, diffs, _build_pr_metadata(state, fix, diffs))


async def escalate_to_comment(state: WorkflowState) -> dict[str, Any]:
    debug = state.get("debug_result") or {}
    body = _build_low_confidence_comment(
        state["issue_id"], debug.get("confidence", 0), debug.get("root_cause", "Unknown"),
        suspected_symbols=debug.get("suspected_symbols"),
        repair_strategy=debug.get("repair_strategy", ""),
        diagnosis_confidence=debug.get("diagnosis_confidence", 0),
        relevant_files=debug.get("relevant_files"))
    return await prepare_comment(state, body)
