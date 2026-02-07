"""
Provider abstraction for LLM backends (Claude SDK and OpenRouter).

Environment variables:
- RADIANT_PROVIDER: "claude" (default) or "openrouter"
- RADIANT_PLANNER_MODEL: Model for the planner agent
- RADIANT_WORKER_MODEL: Model for worker agents
- OPENROUTER_API_KEY: API key for OpenRouter (required if using openrouter provider)
"""

import os
import json
import asyncio
import httpx
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from glob import glob as glob_files


@dataclass
class ToolCall:
    """Represents a tool call from the LLM."""
    id: str
    name: str
    input: dict


@dataclass
class Message:
    """Represents a message from the LLM."""
    role: str
    content: list  # List of text blocks and tool use blocks


@dataclass
class TextBlock:
    """A text content block."""
    type: str = "text"
    text: str = ""


@dataclass
class ToolUseBlock:
    """A tool use content block."""
    type: str = "tool_use"
    id: str = ""
    name: str = ""
    input: dict = None

    def __post_init__(self):
        if self.input is None:
            self.input = {}


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    @abstractmethod
    async def query(self, prompt: str, tools: list[dict], cwd: str) -> list[Message]:
        """Send a query to the LLM and return messages with tool calls."""
        pass


class ClaudeSDKProvider(LLMProvider):
    """Provider using the Claude Agent SDK."""

    def __init__(self, model: str | None = None, mcp_server=None):
        self.model = model
        self.mcp_server = mcp_server

    async def query(self, prompt: str, tools: list[dict], cwd: str) -> list[Message]:
        from claude_agent_sdk import (
            ClaudeAgentOptions,
            ClaudeSDKClient,
        )

        options = ClaudeAgentOptions(
            mcp_servers={"radiant": self.mcp_server} if self.mcp_server else {},
            tools={"type": "preset", "preset": "claude_code"},
            allowed_tools=[
                # Custom task management tools
                "mcp__radiant__submit_plan",
                "mcp__radiant__delegate_task",
                "mcp__radiant__set_phase",
                "mcp__radiant__ask_user",
                "mcp__radiant__respond_to_user",
                "mcp__radiant__task_complete",
                "mcp__radiant__task_error",
                # Standard Claude Code tools
                "Read", "Write", "Edit", "Bash", "Glob", "Grep",
            ],
            permission_mode="bypassPermissions",
            cwd=cwd,
        )

        # Add model if specified
        if self.model:
            options.model = self.model

        messages = []
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for message in client.receive_response():
                messages.append(message)

        return messages


# Tool implementations for OpenRouter
def _tool_read_file(path: str, cwd: str) -> str:
    """Read a file's contents."""
    try:
        full_path = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        if not full_path.exists():
            return f"Error: File not found: {path}"
        return full_path.read_text()
    except Exception as e:
        return f"Error reading file: {e}"


def _tool_write_file(path: str, content: str, cwd: str) -> str:
    """Write content to a file."""
    try:
        full_path = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content)
        return f"Successfully wrote to {path}"
    except Exception as e:
        return f"Error writing file: {e}"


def _tool_list_files(path: str, cwd: str) -> str:
    """List files in a directory."""
    try:
        full_path = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        if not full_path.exists():
            return f"Error: Directory not found: {path}"
        if not full_path.is_dir():
            return f"Error: Not a directory: {path}"
        files = list(full_path.iterdir())
        return "\n".join(str(f.relative_to(full_path)) for f in files)
    except Exception as e:
        return f"Error listing files: {e}"


def _tool_glob(pattern: str, cwd: str) -> str:
    """Find files matching a glob pattern."""
    try:
        full_pattern = str(Path(cwd) / pattern)
        matches = glob_files(full_pattern, recursive=True)
        # Make paths relative to cwd
        rel_matches = [str(Path(m).relative_to(cwd)) for m in matches]
        return "\n".join(rel_matches) if rel_matches else "No matches found"
    except Exception as e:
        return f"Error in glob: {e}"


def _tool_grep(pattern: str, path: str, cwd: str) -> str:
    """Search for a pattern in files."""
    import re
    try:
        full_path = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        results = []

        if full_path.is_file():
            files = [full_path]
        elif full_path.is_dir():
            files = list(full_path.rglob("*"))
        else:
            return f"Error: Path not found: {path}"

        regex = re.compile(pattern)
        for file in files:
            if not file.is_file():
                continue
            try:
                content = file.read_text()
                for i, line in enumerate(content.splitlines(), 1):
                    if regex.search(line):
                        rel_path = file.relative_to(cwd)
                        results.append(f"{rel_path}:{i}: {line.strip()}")
            except (UnicodeDecodeError, PermissionError):
                continue

        return "\n".join(results[:100]) if results else "No matches found"
    except Exception as e:
        return f"Error in grep: {e}"


def _tool_bash(command: str, cwd: str) -> str:
    """Execute a bash command."""
    import subprocess
    try:
        result = subprocess.run(
            command,
            shell=True,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=120,
        )
        output = result.stdout
        if result.stderr:
            output += f"\nSTDERR:\n{result.stderr}"
        if result.returncode != 0:
            output += f"\nExit code: {result.returncode}"
        return output or "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Command timed out after 120 seconds"
    except Exception as e:
        return f"Error executing command: {e}"


def _tool_edit_file(path: str, old_text: str, new_text: str, cwd: str) -> str:
    """Edit a file by replacing text."""
    try:
        full_path = Path(cwd) / path if not Path(path).is_absolute() else Path(path)
        if not full_path.exists():
            return f"Error: File not found: {path}"
        content = full_path.read_text()
        if old_text not in content:
            return f"Error: Text to replace not found in {path}"
        new_content = content.replace(old_text, new_text, 1)
        full_path.write_text(new_content)
        return f"Successfully edited {path}"
    except Exception as e:
        return f"Error editing file: {e}"


# OpenRouter tool definitions
OPENROUTER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "Read",
            "description": "Read a file's contents. Returns the file content as text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the file to read (relative to project root or absolute)"
                    }
                },
                "required": ["file_path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "Write",
            "description": "Write content to a file. Creates parent directories if needed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the file to write"
                    },
                    "content": {
                        "type": "string",
                        "description": "Content to write to the file"
                    }
                },
                "required": ["file_path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "Edit",
            "description": "Edit a file by replacing specific text with new text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to the file to edit"
                    },
                    "old_string": {
                        "type": "string",
                        "description": "Text to find and replace"
                    },
                    "new_string": {
                        "type": "string",
                        "description": "Text to replace with"
                    }
                },
                "required": ["file_path", "old_string", "new_string"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "ListFiles",
            "description": "List files in a directory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory path to list"
                    }
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "Glob",
            "description": "Find files matching a glob pattern (e.g., '**/*.py').",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Glob pattern to match files"
                    }
                },
                "required": ["pattern"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "Grep",
            "description": "Search for a regex pattern in files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Regex pattern to search for"
                    },
                    "path": {
                        "type": "string",
                        "description": "File or directory to search in"
                    }
                },
                "required": ["pattern", "path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "Bash",
            "description": "Execute a bash command. Use for git, npm, make, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The bash command to execute"
                    }
                },
                "required": ["command"]
            }
        }
    },
    # Task management tools (matching the MCP tools from Claude SDK)
    {
        "type": "function",
        "function": {
            "name": "submit_plan",
            "description": "Submit an implementation plan with subtasks for user approval",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Brief summary of what will be accomplished"
                    },
                    "subtasks": {
                        "type": "array",
                        "description": "Array of subtask objects with description, files_to_read, files_to_modify, order",
                        "items": {
                            "type": "object",
                            "properties": {
                                "description": {"type": "string"},
                                "files_to_read": {"type": "array", "items": {"type": "string"}},
                                "files_to_modify": {"type": "array", "items": {"type": "string"}},
                                "order": {"type": "integer"}
                            }
                        }
                    }
                },
                "required": ["summary", "subtasks"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_task",
            "description": "Create a subtask and assign it to a worker",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_description": {
                        "type": "string",
                        "description": "Description of the task to delegate"
                    },
                    "order": {
                        "type": "integer",
                        "description": "Execution order (lower runs first)"
                    }
                },
                "required": ["task_description", "order"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "set_phase",
            "description": "Move the task to a new phase",
            "parameters": {
                "type": "object",
                "properties": {
                    "phase": {
                        "type": "string",
                        "description": "New phase: planning, implementation, testing, review, pr, finished"
                    },
                    "review_summary": {
                        "type": "string",
                        "description": "Summary of why the phase is changing"
                    }
                },
                "required": ["phase", "review_summary"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": "Ask the user a clarifying question",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question to ask"
                    }
                },
                "required": ["question"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "respond_to_user",
            "description": "Send final response and complete the task",
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "Final message to the user"
                    }
                },
                "required": ["message"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "task_complete",
            "description": "Mark current subtask as complete with structured result",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Brief summary of what was done"
                    },
                    "details": {
                        "type": "string",
                        "description": "Detailed description of the work"
                    }
                },
                "required": ["summary", "details"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "task_error",
            "description": "Mark current subtask as failed with structured error",
            "parameters": {
                "type": "object",
                "properties": {
                    "error": {
                        "type": "string",
                        "description": "Error description"
                    },
                    "reason": {
                        "type": "string",
                        "description": "Reason for the failure"
                    }
                },
                "required": ["error", "reason"]
            }
        }
    },
]


class OpenRouterProvider(LLMProvider):
    """Provider using the OpenRouter API."""

    def __init__(self, model: str, api_key: str | None = None):
        self.model = model
        self.api_key = api_key or os.environ.get("OPENROUTER_API_KEY")
        if not self.api_key:
            raise ValueError("OPENROUTER_API_KEY environment variable is required for OpenRouter provider")
        self.base_url = "https://openrouter.ai/api/v1"

    def _execute_tool(self, name: str, args: dict, cwd: str) -> str:
        """Execute a tool and return the result."""
        if name == "Read":
            return _tool_read_file(args.get("file_path", ""), cwd)
        elif name == "Write":
            return _tool_write_file(args.get("file_path", ""), args.get("content", ""), cwd)
        elif name == "Edit":
            return _tool_edit_file(
                args.get("file_path", ""),
                args.get("old_string", ""),
                args.get("new_string", ""),
                cwd
            )
        elif name == "ListFiles":
            return _tool_list_files(args.get("path", "."), cwd)
        elif name == "Glob":
            return _tool_glob(args.get("pattern", ""), cwd)
        elif name == "Grep":
            return _tool_grep(args.get("pattern", ""), args.get("path", "."), cwd)
        elif name == "Bash":
            return _tool_bash(args.get("command", ""), cwd)
        else:
            # Task management tools - return simple acknowledgment
            # The actual handling is done in the Planner
            return f"Tool {name} executed with args: {json.dumps(args)}"

    async def query(self, prompt: str, tools: list[dict], cwd: str) -> list[Message]:
        """Send a query to OpenRouter and handle tool calls."""
        messages = [{"role": "user", "content": prompt}]
        all_response_messages = []

        async with httpx.AsyncClient(timeout=300.0) as client:
            while True:
                # Make the API call
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "HTTP-Referer": "https://github.com/radiant",
                        "X-Title": "Radiant Task Runner",
                    },
                    json={
                        "model": self.model,
                        "messages": messages,
                        "tools": OPENROUTER_TOOLS,
                        "tool_choice": "auto",
                    },
                )

                if response.status_code != 200:
                    error_text = response.text
                    raise Exception(f"OpenRouter API error: {response.status_code} - {error_text}")

                data = response.json()
                choice = data.get("choices", [{}])[0]
                assistant_message = choice.get("message", {})

                # Build our Message object
                content_blocks = []

                # Add text content if present
                if assistant_message.get("content"):
                    content_blocks.append(TextBlock(text=assistant_message["content"]))

                # Process tool calls
                tool_calls = assistant_message.get("tool_calls", [])
                if tool_calls:
                    for tc in tool_calls:
                        func = tc.get("function", {})
                        tool_name = func.get("name", "")
                        try:
                            tool_args = json.loads(func.get("arguments", "{}"))
                        except json.JSONDecodeError:
                            tool_args = {}

                        content_blocks.append(ToolUseBlock(
                            id=tc.get("id", ""),
                            name=tool_name,
                            input=tool_args,
                        ))

                # Create message with content
                msg = Message(role="assistant", content=content_blocks)
                all_response_messages.append(msg)

                # Add assistant message to conversation
                messages.append(assistant_message)

                # If there are tool calls, execute them and continue
                if tool_calls:
                    tool_results = []
                    for tc in tool_calls:
                        func = tc.get("function", {})
                        tool_name = func.get("name", "")
                        try:
                            tool_args = json.loads(func.get("arguments", "{}"))
                        except json.JSONDecodeError:
                            tool_args = {}

                        # Execute the tool
                        result = self._execute_tool(tool_name, tool_args, cwd)

                        tool_results.append({
                            "role": "tool",
                            "tool_call_id": tc.get("id", ""),
                            "content": result,
                        })

                        # Check if this is a task management tool that should stop the loop
                        if tool_name in ("submit_plan", "delegate_task", "set_phase",
                                         "ask_user", "respond_to_user", "task_complete", "task_error"):
                            # Add tool results and return
                            messages.extend(tool_results)
                            return all_response_messages

                    # Add tool results to conversation and continue
                    messages.extend(tool_results)
                else:
                    # No tool calls, we're done
                    break

        return all_response_messages


def get_provider(
    provider_type: str | None = None,
    model: str | None = None,
    mcp_server=None,
) -> LLMProvider:
    """
    Get an LLM provider instance.

    Args:
        provider_type: "claude" or "openrouter". Defaults to RADIANT_PROVIDER env var or "claude".
        model: Model to use. Defaults to provider-specific env var.
        mcp_server: MCP server for Claude SDK provider.

    Returns:
        LLMProvider instance.
    """
    provider_type = provider_type or os.environ.get("RADIANT_PROVIDER", "claude")

    if provider_type == "openrouter":
        default_model = "anthropic/claude-sonnet-4"
        model = model or os.environ.get("OPENROUTER_MODEL", default_model)
        return OpenRouterProvider(model=model)
    else:
        # Default to Claude SDK
        return ClaudeSDKProvider(model=model, mcp_server=mcp_server)


def get_planner_provider(mcp_server=None) -> LLMProvider:
    """Get provider configured for the planner agent."""
    provider_type = os.environ.get("RADIANT_PROVIDER", "claude")

    if provider_type == "openrouter":
        model = os.environ.get("RADIANT_PLANNER_MODEL") or os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4")
    else:
        model = os.environ.get("RADIANT_PLANNER_MODEL")

    return get_provider(provider_type=provider_type, model=model, mcp_server=mcp_server)


def get_worker_provider(mcp_server=None) -> LLMProvider:
    """Get provider configured for worker agents."""
    provider_type = os.environ.get("RADIANT_PROVIDER", "claude")

    if provider_type == "openrouter":
        model = os.environ.get("RADIANT_WORKER_MODEL") or os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4")
    else:
        model = os.environ.get("RADIANT_WORKER_MODEL")

    return get_provider(provider_type=provider_type, model=model, mcp_server=mcp_server)
