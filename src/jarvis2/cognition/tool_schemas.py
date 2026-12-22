"""Strict Pydantic tool schemas and validator for Jarvis 2.0 tool calling."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Tuple, Type

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class StrictToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Browser Tools ---

class BrowserNavigateArgs(StrictToolArgs):
    url: str = Field(..., min_length=1, description="http or https URL to navigate to.")


class BrowserSnapshotArgs(StrictToolArgs):
    pass


class BrowserClickArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1, description="Element reference from the latest snapshot (e.g., e12).")
    snapshot_id: str = Field(..., min_length=1, description="Latest snapshot ID (e.g., snap-4).")


class BrowserFillArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    text: str = Field(...)


class BrowserPressArgs(StrictToolArgs):
    key: str = Field(..., min_length=1, description="Keyboard key name, e.g. Enter, Escape, k, m, f.")


class BrowserScrollArgs(StrictToolArgs):
    direction: Literal["up", "down", "top", "bottom"] = "down"
    amount: int = Field(default=600, ge=50, le=5000)


class BrowserSelectArgs(StrictToolArgs):
    ref: str = Field(..., min_length=1)
    snapshot_id: str = Field(..., min_length=1)
    value: str = Field(...)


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


# --- YouTube / Media Tools ---

class YouTubePlayArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)


class YouTubeControlArgs(StrictToolArgs):
    action: Literal["play", "pause", "mute", "unmute", "fullscreen"]


# --- GitHub Tools ---

class GitHubOpenRepoArgs(StrictToolArgs):
    repo: Optional[str] = Field(default=None, description="owner/repo or search query")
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


# --- Research, System, Vision, Memory, Control ---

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
    query: str = Field(default="Describe what is on screen and identify any visible errors concisely.")


class MemorySearchArgs(StrictToolArgs):
    query: str = Field(..., min_length=1)
    n_results: int = Field(default=3, ge=1, le=10)


class TaskCompleteArgs(StrictToolArgs):
    summary: str = Field(..., min_length=1)


class AskUserArgs(StrictToolArgs):
    question: str = Field(..., min_length=1)


class ValidatedToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: str
    arguments: Dict[str, Any] = Field(default_factory=dict)


TOOL_REGISTRY: Dict[str, Tuple[Type[StrictToolArgs], str]] = {
    "browser_navigate": (BrowserNavigateArgs, "Open an http/https URL in the controlled Chromium browser."),
    "browser_snapshot": (BrowserSnapshotArgs, "Capture a snapshot of visible interactive elements with snapshot_id and refs."),
    "browser_click": (BrowserClickArgs, "Click an interactive element using ref and snapshot_id from the latest snapshot."),
    "browser_fill": (BrowserFillArgs, "Fill text into an input/textarea using ref and snapshot_id from the latest snapshot."),
    "browser_press": (BrowserPressArgs, "Press a keyboard key on the active browser page."),
    "browser_scroll": (BrowserScrollArgs, "Scroll the active browser page up, down, top, or bottom."),
    "browser_select": (BrowserSelectArgs, "Select an option in a dropdown using ref and snapshot_id."),
    "browser_back": (BrowserBackArgs, "Navigate back in browser history."),
    "browser_tabs": (BrowserTabsArgs, "List, switch, close, or open a new browser tab."),
    "browser_screenshot": (BrowserScreenshotArgs, "Save a local screenshot of the current browser page."),
    "browser_read_text": (BrowserReadTextArgs, "Read visible text from the page or a specific element ref."),
    "youtube_play": (YouTubePlayArgs, "Search YouTube, open a matching video, and verify playback started."),
    "youtube_control": (YouTubeControlArgs, "Control YouTube video playback: play, pause, mute, unmute, fullscreen."),
    "github_open_repo": (GitHubOpenRepoArgs, "Open a GitHub repository in the browser."),
    "github_open_commits": (GitHubOpenCommitsArgs, "Open commit history page for a GitHub repository."),
    "github_read_file": (GitHubReadFileArgs, "Read a file from a GitHub repository."),
    "github_prepare_pr": (GitHubPreparePRArgs, "Inspect local git status/branch and propose a pull request without pushing."),
    "github_create_pr": (GitHubCreatePRArgs, "Push branch and create a GitHub PR after explicit user confirmation."),
    "file_read": (FileReadArgs, "Read text content from a file inside allowed roots."),
    "file_list": (FileListArgs, "List entries in a directory inside allowed roots."),
    "file_search": (FileSearchArgs, "Search for files by name inside allowed roots."),
    "file_write": (FileWriteArgs, "Create a file atomically inside allowed roots (refuses unconfirmed overwrite)."),
    "file_append": (FileAppendArgs, "Append text to an existing file inside allowed roots."),
    "file_edit": (FileEditArgs, "Replace a unique exact text fragment inside a file."),
    "file_move": (FileMoveArgs, "Move a file within allowed roots."),
    "file_rename": (FileRenameArgs, "Rename a file within its current allowed directory."),
    "file_copy": (FileCopyArgs, "Copy a file within allowed roots."),
    "file_delete": (FileDeleteArgs, "Delete a file after explicit user confirmation."),
    "research_topic": (ResearchTopicArgs, "Research a topic using local SearXNG across multiple sources and cite URLs."),
    "system_open_app": (SystemOpenAppArgs, "Discover and open an installed Windows application safely."),
    "system_find_file": (SystemFindFileArgs, "Search local allowed directories for files and handle ambiguous matches."),
    "vision_analyze_screen": (VisionAnalyzeScreenArgs, "Capture screen and ask local moondream model a visual question."),
    "memory_search": (MemorySearchArgs, "Search local long-term semantic memory for relevant notes or discussions."),
    "task_complete": (TaskCompleteArgs, "Finish the active task and provide a concise summary."),
    "ask_user": (AskUserArgs, "Ask the user a clarifying question or request a choice."),
}


def validate_tool_call(raw_call: Dict[str, Any]) -> Tuple[Optional[ValidatedToolCall], Optional[str]]:
    """
    Validate a proposed tool call dict of shape {"tool": ..., "arguments": {...}}.
    Rejects unknown tool names and unknown/invalid arguments.
    Returns (ValidatedToolCall, None) on success or (None, error_message) on failure.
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

    schema_cls, _ = TOOL_REGISTRY[tool_name]
    try:
        parsed_args = schema_cls.model_validate(arguments)
    except ValidationError as exc:
        return None, f"Invalid arguments for '{tool_name}': {exc.errors()}"

    return ValidatedToolCall(tool=tool_name, arguments=parsed_args.model_dump()), None


def build_ollama_tools(tool_names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Export registered tools in Ollama chat tool-calling format."""
    names = tool_names if tool_names is not None else list(TOOL_REGISTRY.keys())
    tools: List[Dict[str, Any]] = []
    for name in names:
        if name not in TOOL_REGISTRY:
            continue
        schema_cls, description = TOOL_REGISTRY[name]
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": schema_cls.model_json_schema(),
                },
            }
        )
    return tools
