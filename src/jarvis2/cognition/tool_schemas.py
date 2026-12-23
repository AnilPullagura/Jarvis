"""Strict Pydantic tool schemas, policy tiers, compact export, and validator for Jarvis 2.0."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Tuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError

PolicyTier = Literal["safe", "guarded", "restricted", "confirm"]


class StrictToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Browser Tools ---

class BrowserNavigateArgs(StrictToolArgs):
    url: str = Field(..., min_length=1, description="http/https URL")


class BrowserSnapshotArgs(StrictToolArgs):
    pass


class BrowserClickArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1, description="element ref")
    snapshot_id: Optional[str] = Field(default=None, description="injected by engine")


class BrowserFillArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1, description="input ref")
    text: str = Field(..., description="text to type")
    snapshot_id: Optional[str] = Field(default=None, description="injected by engine")


class BrowserPressArgs(StrictToolArgs):
    key: str = Field(..., min_length=1, description="key name e.g. Enter")


class BrowserScrollArgs(StrictToolArgs):
    direction: Literal["up", "down", "top", "bottom"] = "down"
    amount: int = Field(default=600, ge=50, le=5000)


class BrowserSelectArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1, description="select ref")
    value: str = Field(..., description="option value")
    snapshot_id: Optional[str] = Field(default=None, description="injected by engine")


class BrowserBackArgs(StrictToolArgs):
    pass


class BrowserTabsArgs(StrictToolArgs):
    action: Literal["list", "switch", "close", "new"]
    index: Optional[int] = Field(default=None, ge=0)
    url: Optional[str] = None


class BrowserScreenshotArgs(StrictToolArgs):
    pass


class BrowserReadTextArgs(StrictToolArgs):
    ref: Optional[str] = None
    snapshot_id: Optional[str] = None


class BrowserWaitForArgs(StrictToolArgs):
    condition: Literal[
        "selector_visible",
        "selector_hidden",
        "text_present",
        "url_matches",
        "network_idle",
        "media_playing",
        "media_ended",
        "media_time_gte",
    ]
    value: Optional[str] = None
    timeout_ms: int = Field(default=15000, ge=100, le=120000)


class BrowserDomQueryArgs(StrictToolArgs):
    selector: str = Field(..., min_length=1)
    limit: int = Field(default=10, ge=1, le=25)
    attrs: List[str] = Field(default_factory=list)


class DomPatchOp(StrictToolArgs):
    op: Literal["remove", "hide", "set_attr", "click_js"]
    selector: str = Field(..., min_length=1)
    attr: Optional[str] = None
    value: Optional[str] = None


class BrowserDomPatchArgs(StrictToolArgs):
    ops: List[DomPatchOp] = Field(..., min_length=1, max_length=10)


class BrowserEvalArgs(StrictToolArgs):
    script: str = Field(..., min_length=1)


class BrowserDownloadWaitArgs(StrictToolArgs):
    timeout_ms: int = Field(default=30000, ge=100, le=120000)


# --- Recorder Tools (Phase 3) ---

class RecorderStartArgs(StrictToolArgs):
    course_slug: str = Field(default="capture")
    lesson_ordinal: int = Field(default=1, ge=1)
    lesson_title: str = Field(default="lesson")
    backend: Literal["auto", "media_element", "ffmpeg_screen", "cdp_screencast"] = "auto"
    expected_duration_s: Optional[float] = Field(default=None, ge=0.0)


class RecorderStopArgs(StrictToolArgs):
    recording_id: Optional[str] = None


class RecorderStatusArgs(StrictToolArgs):
    pass


# --- Course Tools (Phase 4) ---

class CourseStartArgs(StrictToolArgs):
    url: str = Field(..., min_length=1)
    confirm_mode: Optional[Literal["each_lesson", "every_n", "until_end"]] = None
    every_n: Optional[int] = Field(default=None, ge=1, le=100)


class CourseStatusArgs(StrictToolArgs):
    course_id: Optional[str] = None


class CourseControlArgs(StrictToolArgs):
    action: Literal["skip_lesson", "restart_lesson", "pause", "resume", "stop_after_lesson", "until_end", "status"]


# --- YouTube / Media Tools ---

class YouTubePlayArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)


class YouTubeControlArgs(StrictToolArgs):
    action: Literal["play", "pause", "mute", "unmute", "fullscreen"]


# --- GitHub Tools ---

class GitHubOpenRepoArgs(StrictToolArgs):
    repo: Optional[str] = None
    url: Optional[str] = None


class GitHubOpenCommitsArgs(StrictToolArgs):
    repo: Optional[str] = None
    url: Optional[str] = None


class GitHubReadFileArgs(StrictToolArgs):
    repo: Optional[str] = None
    path: str = Field(..., min_length=1)
    ref: Optional[str] = None


class GitHubPreparePRArgs(StrictToolArgs):
    repo_path: Optional[str] = None
    title: str = Field(..., min_length=1)
    body: str = Field(default="")
    base: str = Field(default="main")


class GitHubCreatePRArgs(StrictToolArgs):
    repo_path: Optional[str] = None
    title: str = Field(..., min_length=1)
    body: str = Field(default="")
    base: str = Field(default="main")
    confirmed: bool = False


# --- File Tools ---

class FileReadArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    max_bytes: Optional[int] = Field(default=None, ge=1)


class FileListArgs(StrictToolArgs):
    path: str = Field(default=".")


class FileSearchArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)
    path: Optional[str] = None
    limit: int = Field(default=25, ge=1, le=200)


class FileWriteArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    content: str = Field(default="")
    confirm_overwrite: bool = False


class FileAppendArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    content: str = Field(...)


class FileEditArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    old_text: str = Field(..., min_length=1)
    new_text: str = Field(...)


class FileMoveArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    destination: str = Field(..., min_length=1)
    confirm_overwrite: bool = False


class FileRenameArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    new_name: str = Field(..., min_length=1)
    confirm_overwrite: bool = False


class FileCopyArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    destination: str = Field(..., min_length=1)
    confirm_overwrite: bool = False


class FileDeleteArgs(StrictToolArgs):
    path: str = Field(..., min_length=1)
    confirm_delete: bool = False


# --- Research, System, Vision, Memory, Notify, Control ---

class ResearchTopicArgs(StrictToolArgs):
    topic: str = Field(..., min_length=1)
    save_report: bool = True
    max_sources: Optional[int] = Field(default=None, ge=1, le=10)


class SystemOpenAppArgs(StrictToolArgs):
    target: str = Field(..., min_length=1)


class SystemFindFileArgs(StrictToolArgs):
    target: str = Field(..., min_length=1)
    open_if_unique: bool = True


class VisionAnalyzeScreenArgs(StrictToolArgs):
    query: str = Field(default="Describe what is on screen concisely.")


class VisionLocateArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)


class MemorySearchArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)
    n_results: int = Field(default=3, ge=1, le=10)
    host: Optional[str] = None


class NotifyUserArgs(StrictToolArgs):
    level: Literal["info", "warn", "action_needed", "fatal"] = "info"
    title: str = Field(..., min_length=1)
    body: str = Field(..., min_length=1)


class PlanAddSubtaskArgs(StrictToolArgs):
    title: str = Field(..., min_length=1)
    step_budget: int = Field(default=15, ge=1, le=100)


class PlanAmendArgs(StrictToolArgs):
    op: Literal["add_after", "remove", "reorder", "update_criteria", "replace_goal"]
    detail: str = Field(..., min_length=1)


class TaskCompleteArgs(StrictToolArgs):
    summary: str = Field(..., min_length=1)


class AskUserArgs(StrictToolArgs):
    question: str = Field(..., min_length=1)


# --- Desktop Computer-Use Tools (Phase 10) ---

class DesktopSnapshotArgs(StrictToolArgs):
    window_title: Optional[str] = None


class DesktopClickArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1)
    snapshot_id: Optional[str] = None


class DesktopTypeArgs(StrictToolArgs):
    text: str = Field(...)
    ref: Optional[str] = None
    snapshot_id: Optional[str] = None


class DesktopKeyArgs(StrictToolArgs):
    combo: str = Field(..., min_length=1)


class DesktopFocusWindowArgs(StrictToolArgs):
    title: str = Field(..., min_length=1)


class DesktopWaitForArgs(StrictToolArgs):
    mode: Literal["window", "element", "idle"]
    value: Optional[str] = None
    timeout_ms: int = Field(default=10000, ge=100, le=60000)


class DesktopPointArgs(StrictToolArgs):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    label: str = Field(default="")


class DesktopCircleArgs(StrictToolArgs):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    width: int = Field(..., ge=1)
    height: int = Field(..., ge=1)
    label: str = Field(default="")


class DesktopNoteArgs(StrictToolArgs):
    text: str = Field(..., min_length=1)
    x: int = Field(default=40, ge=0)
    y: int = Field(default=40, ge=0)


class ValidatedToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    arguments: Dict[str, Any] = Field(default_factory=dict)


# Registry entry: (SchemaClass, short_description, policy_tier)
TOOL_REGISTRY: Dict[str, Tuple[Type[StrictToolArgs], str, PolicyTier]] = {
    "browser_navigate": (BrowserNavigateArgs, "Open http/https URL", "guarded"),
    "browser_snapshot": (BrowserSnapshotArgs, "Snapshot interactive elements", "safe"),
    "browser_click": (BrowserClickArgs, "Click ref", "guarded"),
    "browser_fill": (BrowserFillArgs, "Fill ref", "guarded"),
    "browser_press": (BrowserPressArgs, "Press key", "guarded"),
    "browser_scroll": (BrowserScrollArgs, "Scroll page", "safe"),
    "browser_select": (BrowserSelectArgs, "Select ref option", "guarded"),
    "browser_back": (BrowserBackArgs, "Go back in history", "safe"),
    "browser_tabs": (BrowserTabsArgs, "List/switch/close/new tab", "guarded"),
    "browser_screenshot": (BrowserScreenshotArgs, "Save page screenshot", "safe"),
    "browser_read_text": (BrowserReadTextArgs, "Read visible text", "safe"),
    "browser_wait_for": (BrowserWaitForArgs, "Wait condition", "guarded"),
    "browser_dom_query": (BrowserDomQueryArgs, "Query DOM outline by CSS", "safe"),
    "browser_dom_patch": (BrowserDomPatchArgs, "Apply allow-listed DOM overlay fix", "guarded"),
    "browser_eval": (BrowserEvalArgs, "Run JS in page (disabled by default)", "restricted"),
    "browser_download_wait": (BrowserDownloadWaitArgs, "Wait for file download", "restricted"),
    "recorder_start": (RecorderStartArgs, "Start recording lesson", "guarded"),
    "recorder_stop": (RecorderStopArgs, "Stop recording lesson", "guarded"),
    "recorder_status": (RecorderStatusArgs, "Get recorder status", "safe"),
    "course_start": (CourseStartArgs, "Start unattended course runner", "guarded"),
    "course_status": (CourseStatusArgs, "Get course progress", "safe"),
    "course_control": (CourseControlArgs, "Control running course", "guarded"),
    "youtube_play": (YouTubePlayArgs, "Search & play YouTube video", "guarded"),
    "youtube_control": (YouTubeControlArgs, "Control YouTube playback", "safe"),
    "github_open_repo": (GitHubOpenRepoArgs, "Open GitHub repo", "safe"),
    "github_open_commits": (GitHubOpenCommitsArgs, "Open GitHub commit history", "safe"),
    "github_read_file": (GitHubReadFileArgs, "Read file on GitHub", "safe"),
    "github_prepare_pr": (GitHubPreparePRArgs, "Inspect git and propose PR", "safe"),
    "github_create_pr": (GitHubCreatePRArgs, "Push & create PR (confirm)", "confirm"),
    "file_read": (FileReadArgs, "Read file in allowed roots", "safe"),
    "file_list": (FileListArgs, "List directory in allowed roots", "safe"),
    "file_search": (FileSearchArgs, "Search files in allowed roots", "safe"),
    "file_write": (FileWriteArgs, "Write file atomically", "guarded"),
    "file_append": (FileAppendArgs, "Append to existing file", "guarded"),
    "file_edit": (FileEditArgs, "Edit unique text fragment", "guarded"),
    "file_move": (FileMoveArgs, "Move file in allowed roots", "guarded"),
    "file_rename": (FileRenameArgs, "Rename file in same directory", "guarded"),
    "file_copy": (FileCopyArgs, "Copy file in allowed roots", "guarded"),
    "file_delete": (FileDeleteArgs, "Delete file (confirm)", "confirm"),
    "research_topic": (ResearchTopicArgs, "Research via local SearXNG", "safe"),
    "system_open_app": (SystemOpenAppArgs, "Launch installed app safely", "guarded"),
    "system_find_file": (SystemFindFileArgs, "Find local file", "safe"),
    "vision_analyze_screen": (VisionAnalyzeScreenArgs, "Ask local vision model about screen", "safe"),
    "vision_locate": (VisionLocateArgs, "Locate element visually on screen", "safe"),
    "memory_search": (MemorySearchArgs, "Search local memory", "safe"),
    "notify_user": (NotifyUserArgs, "Send local notification", "safe"),
    "plan_add_subtask": (PlanAddSubtaskArgs, "Add subtask node to plan", "guarded"),
    "plan_amend": (PlanAmendArgs, "Amend plan", "guarded"),
    "task_complete": (TaskCompleteArgs, "Complete node", "safe"),
    "ask_user": (AskUserArgs, "Ask user", "safe"),
    "desktop_snapshot": (DesktopSnapshotArgs, "Snapshot active Windows UIA tree", "safe"),
    "desktop_click": (DesktopClickArgs, "Click UIA element by ref", "guarded"),
    "desktop_type": (DesktopTypeArgs, "Type text into desktop element", "guarded"),
    "desktop_key": (DesktopKeyArgs, "Send desktop key combo", "guarded"),
    "desktop_focus_window": (DesktopFocusWindowArgs, "Focus desktop window by title", "guarded"),
    "desktop_wait_for": (DesktopWaitForArgs, "Wait for window/element/idle", "safe"),
    "desktop_point": (DesktopPointArgs, "Overlay arrow pointer (teach mode)", "safe"),
    "desktop_circle": (DesktopCircleArgs, "Overlay circle highlight (teach mode)", "safe"),
    "desktop_note": (DesktopNoteArgs, "Overlay note (teach mode)", "safe"),
}


# Per-node compact tool subsets (G16)
TOOL_SUBSETS: Dict[str, List[str]] = {
    "navigate": ["browser_navigate", "browser_snapshot", "browser_back", "browser_wait_for", "browser_read_text", "browser_tabs"],
    "interact": ["browser_click", "browser_fill", "browser_select", "browser_press", "browser_scroll", "browser_wait_for"],
    "media": ["youtube_play", "youtube_control", "browser_wait_for", "recorder_start", "recorder_stop", "recorder_status"],
    "files": ["file_read", "file_list", "file_search", "file_write", "file_edit", "file_append", "file_move", "file_delete"],
    "recover": ["browser_snapshot", "browser_dom_query", "browser_dom_patch", "browser_back", "browser_navigate", "notify_user"],
    "course": ["course_start", "course_status", "course_control", "recorder_status", "notify_user"],
    "github": ["github_open_repo", "github_open_commits", "github_read_file", "github_prepare_pr", "github_create_pr"],
    "system": ["system_open_app", "system_find_file", "research_topic", "memory_search", "vision_analyze_screen"],
    "desktop": ["desktop_snapshot", "desktop_click", "desktop_type", "desktop_key", "desktop_focus_window", "desktop_wait_for", "vision_locate"],
}

ALWAYS_INCLUDED_TOOLS = ["task_complete", "ask_user", "plan_amend"]


def get_tool_tier(tool_name: str) -> PolicyTier:
    entry = TOOL_REGISTRY.get(tool_name)
    return entry[2] if entry else "restricted"


def get_tool_subset(subset_name: str) -> List[str]:
    base = list(TOOL_SUBSETS.get(subset_name, TOOL_SUBSETS["interact"]))
    for extra in ALWAYS_INCLUDED_TOOLS:
        if extra not in base:
            base.append(extra)
    return base


def _coerce_value(raw_val: Any, target_type: str) -> Any:
    if isinstance(raw_val, str):
        s = raw_val.strip()
        if target_type == "integer":
            try:
                return int(s)
            except ValueError:
                return raw_val
        if target_type == "number":
            try:
                return float(s)
            except ValueError:
                return raw_val
        if target_type == "boolean":
            if s.lower() in ("true", "yes", "1"):
                return True
            if s.lower() in ("false", "no", "0"):
                return False
        return s
    return raw_val


def coerce_tool_arguments(schema_cls: Type[StrictToolArgs], arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Lightly coerce scalar string mismatches (e.g. '3' -> 3) before strict Pydantic validation."""
    if not isinstance(arguments, dict):
        return arguments
    schema = schema_cls.model_json_schema()
    props = schema.get("properties", {})
    coerced = dict(arguments)
    for key, val in arguments.items():
        prop = props.get(key)
        if not isinstance(prop, dict):
            continue
        ptype = prop.get("type")
        if ptype:
            coerced[key] = _coerce_value(val, ptype)
        elif "anyOf" in prop:
            types = [item.get("type") for item in prop["anyOf"] if isinstance(item, dict) and item.get("type") != "null"]
            if len(types) == 1:
                coerced[key] = _coerce_value(val, types[0])
    return coerced


def validate_tool_call(
    raw_call: Dict[str, Any],
    *,
    allow_coercion: bool = True,
) -> Tuple[Optional[ValidatedToolCall], Optional[str]]:
    """
    Validate a proposed tool call dict {"tool": ..., "arguments": {...}}.
    Rejects unknown tool names and unknown/invalid arguments (extra="forbid").
    """
    if not isinstance(raw_call, dict):
        return None, "Tool call must be a JSON object with 'tool' and 'arguments'."

    extra_keys = set(raw_call.keys()) - {"tool", "arguments"}
    if extra_keys:
        return None, f"Unexpected top-level keys in tool call: {sorted(extra_keys)}."

    tool_name = raw_call.get("tool")
    if not isinstance(tool_name, str) or tool_name not in TOOL_REGISTRY:
        return None, f"Unknown tool '{tool_name}'. Allowed tools: {sorted(TOOL_REGISTRY.keys())}."

    arguments = raw_call.get("arguments", {})
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return None, f"'arguments' for tool '{tool_name}' must be an object."

    schema_cls, _, _ = TOOL_REGISTRY[tool_name]
    if allow_coercion:
        arguments = coerce_tool_arguments(schema_cls, arguments)
    try:
        parsed_args = schema_cls.model_validate(arguments)
    except ValidationError as exc:
        return None, f"Invalid arguments for '{tool_name}': {exc.errors()}"

    return ValidatedToolCall(tool=tool_name, arguments=parsed_args.model_dump()), None


def _compact_param_schema(schema: Dict[str, Any], hide_fields: set[str]) -> Dict[str, Any]:
    props_out: Dict[str, Any] = {}
    raw_props = schema.get("properties", {})
    required = [r for r in schema.get("required", []) if r not in hide_fields]
    for name, info in raw_props.items():
        if name in hide_fields or not isinstance(info, dict):
            continue
        compact: Dict[str, Any] = {}
        if "type" in info:
            compact["type"] = info["type"]
        elif "enum" in info:
            compact["type"] = "string"
            compact["enum"] = info["enum"]
        elif "anyOf" in info:
            non_null = [x for x in info["anyOf"] if isinstance(x, dict) and x.get("type") != "null"]
            if non_null and "type" in non_null[0]:
                compact["type"] = non_null[0]["type"]
            else:
                compact["type"] = "string"
        if "enum" in info and "enum" not in compact:
            compact["enum"] = info["enum"]
        if compact.get("type") == "array":
            compact["items"] = {"type": "object"} if name == "ops" else {"type": "string"}
        props_out[name] = compact
    out: Dict[str, Any] = {"type": "object", "properties": props_out}
    if required:
        out["required"] = required
    return out


def build_ollama_tools(
    tool_names: Optional[List[str]] = None,
    *,
    compact: bool = True,
    hide_volatile_ids: bool = False,
) -> List[Dict[str, Any]]:
    """
    Export registered tools in Ollama chat tool-calling format.
    With compact=True (default), emits trimmed flat JSON schemas (<= ~60 tokens/tool).
    With hide_volatile_ids=True, strips `snapshot_id` so the engine injects it automatically (G14).
    """
    names = tool_names if tool_names is not None else list(TOOL_REGISTRY.keys())
    hide = {"snapshot_id"} if hide_volatile_ids else set()
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": _compact_param_schema(TOOL_REGISTRY[name][0].model_json_schema(), hide) if compact else TOOL_REGISTRY[name][0].model_json_schema(),
            },
        }
        for name in names
        if name in TOOL_REGISTRY
        for description in (TOOL_REGISTRY[name][1],)
    ]
