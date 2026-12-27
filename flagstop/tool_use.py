"""Collect recent tool names and link provider events to chat rows."""
import re

from .tool_history import ToolHistory, arguments, target

NAME = re.compile(r"[\w.-][\w.:-]{0,127}")
PLUGIN_COMMAND = re.compile(r"<command-name>/([\w.-]+:[\w.:-]+)</command-name>")
SKILL_PATH = re.compile(r"(?:^|[/\\])skills[/\\](?:\.system[/\\])?([\w.-]+)[/\\]SKILL\.md$")
PLUGIN_PATH = re.compile(r"[/\\]plugins[/\\]cache[/\\][^/\\]+[/\\]([\w.-]+)[/\\][^/\\]+[/\\]skills[/\\]")
CODEX_CALLS = {"web_search_call": "web_search", "local_shell_call": "shell",
               "image_generation_call": "image_generation", "tool_search_call": "tool_search"}
CODEX_ITEMS = {"CommandExecution": "exec_command", "FileChange": "apply_patch",
               "WebSearch": "web_search", "ImageView": "view_image", "ImageGeneration": "image_generation"}


def valid(name):
    return isinstance(name, str) and NAME.fullmatch(name) is not None


class ToolUse:
    def __init__(self, newest_first=False):
        self.groups = {}
        self.history = ToolHistory(newest_first)
        self.newest_first = newest_first

    def add(self, group, name):
        if valid(name):
            names = self.groups.setdefault(group, {})
            if self.newest_first:
                if len(names) < 32:
                    names[name] = None
                return
            names.pop(name, None)
            names[name] = None
            if len(names) > 32:
                del names[next(iter(names))]

    def summary(self):
        return {group: list(names if self.newest_first else reversed(names))
                for group, names in self.groups.items()}

    def plugin(self, item):
        plugin = item.get("plugin_id") or item.get("pluginId")
        if isinstance(plugin, str):
            self.add("plugins", plugin.split("@", 1)[0])

    def skill(self, name, path=None):
        if isinstance(path, str):
            folder = SKILL_PATH.search(path)
            if folder:
                name = name or folder[1]
                plugin = PLUGIN_PATH.search(path)
                if plugin:
                    self.add("plugins", plugin[1])
        if valid(name):
            self.add("skills", name)
            if ":" in name:
                self.add("plugins", name.split(":", 1)[0])
            return name

    def claude_command(self, body):
        # Plain slash commands can also be built-ins. Only attribute plugin commands.
        if body.startswith(("<command-name>", "<command-message>")):
            match = PLUGIN_COMMAND.search(body[:512])
            if match:
                self.skill(match[1])
                self.history.record(None, "Skill", match[1])

    def claude_result(self, part, summary):
        error = part.get("is_error")
        content = part.get("content")
        if isinstance(content, dict):
            error = error or str(content.get("type")).endswith("_error")
        result = {"success": not error}
        if isinstance(summary, dict):
            counts = summary.get("file", summary)
            if isinstance(counts, dict):
                result.update(numFiles=counts.get("numFiles"), numLines=counts.get("numLines"))
        self.history.record(part["tool_use_id"], None, result=result)

    def server(self, name, tool=None):
        if valid(name):
            self.add("mcp", name)
            if valid(tool):
                self.add("tools", name + "." + tool)
            plugin = re.fullmatch(r"plugin_([^_]+)_.+", name)
            if plugin:
                self.add("plugins", plugin[1])

    def call(self, name, args=None, namespace=None, key=None, result=None, detail=""):
        if not valid(name):
            return
        if valid(namespace) and namespace.startswith("mcp__") and not name.startswith("mcp__"):
            name = namespace + "__" + name
        if name.startswith("mcp__"):
            server, sep, tool = name[5:].partition("__")
            if sep and valid(server) and valid(tool):
                self.server(server, tool)
                self.history.record(key, server + "." + tool, result=result)
            return
        self.add("tools", name)
        args = arguments(args)
        skill = None
        if name == "Skill":
            self.skill(args.get("skill"))
        elif name == "Read":
            skill = self.skill(None, args.get("file_path"))
        elif name in ("exec_command", "shell_command"):
            # Only recognize direct reads, not a path mentioned in code or prose.
            cmd = args.get("cmd") or args.get("command")
            if isinstance(cmd, str):
                match = re.fullmatch(r"""\s*cat\s+['"]?([^\s'";|&<>]+[/\\]SKILL\.md)['"]?\s*""", cmd)
                if match:
                    skill = self.skill(None, match[1])
        elif name in ("read_mcp_resource", "list_mcp_resources", "list_mcp_resource_templates"):
            self.server(args.get("server"))
            if valid(args.get("server")):
                detail = args["server"]
        if skill:
            detail = skill + "/SKILL.md"
        self.history.record(key, name, detail or target(name, args), result)

    def codex(self, record_type, payload):
        kind = payload.get("type")
        key = payload.get("call_id") or payload.get("id")
        if record_type == "response_item":
            if kind in ("function_call_output", "custom_tool_call_output", "tool_search_output"):
                self.history.record(key, None, result=payload)
                return
            if kind in ("function_call", "custom_tool_call"):
                # Completion of the generated request alone says nothing about execution.
                args = payload if kind == "custom_tool_call" else payload.get("arguments")
                self.call(payload.get("name"), args, payload.get("namespace"), key)
                self.plugin(payload)
            elif isinstance(kind, str) and kind in CODEX_CALLS:
                result = payload if payload.get("status") else None
                self.call(CODEX_CALLS[kind], payload.get("action"), key=key, result=result)
            elif (kind == "message" and payload.get("role") == "user"
                  and isinstance(payload.get("content"), list)):
                # Codex injects explicitly selected skills as separate input blocks.
                for part in payload["content"]:
                    text = part.get("text") if isinstance(part, dict) else None
                    if isinstance(text, str) and text.startswith("<skill>"):
                        match = re.match(r"<skill>\s*<name>([^<]+)</name>\s*<path>([^<]+/SKILL\.md)</path>", text)
                        if match:
                            self.skill(match[1], match[2])
                            if valid(match[1]):
                                self.history.record(key, "Skill", match[1], {"success": True})
            return
        if record_type != "event_msg":
            return
        if kind in ("task_complete", "turn_complete", "turn_aborted", "task_aborted"):
            self.history.end_turn()
            return
        started = {"status": "running"}
        if kind in ("exec_command_begin", "exec_command_end", "patch_apply_begin", "patch_apply_end"):
            name = "exec_command" if kind.startswith("exec") else "apply_patch"
            self.call(name, payload, key=key, result=payload if kind.endswith("_end") else started)
            return
        if kind in ("mcp_tool_call_begin", "mcp_tool_call_end"):
            item = payload.get("invocation")
            result = payload if kind.endswith("_end") else started
        elif kind in ("item_started", "item_completed"):
            item = payload.get("item")
            result = item if kind == "item_completed" else started
        else:
            return
        if not isinstance(item, dict):
            return
        key = item.get("call_id") or item.get("callId") or item.get("id") or key
        item_type = item.get("type")
        if kind.startswith("mcp_") or item_type in ("McpToolCall", "mcpToolCall"):
            server = item.get("server")
            if valid(server):
                self.call(item.get("tool"), namespace="mcp__" + server, key=key, result=result)
        elif item_type in ("DynamicToolCall", "CollabAgentToolCall"):
            self.call(item.get("tool"), item.get("arguments"), item.get("namespace"), key, result)
        elif item_type == "UserMessage" and isinstance(item.get("content"), list):
            for part in item["content"]:
                if isinstance(part, dict) and part.get("type") == "skill":
                    self.skill(part.get("name"), part.get("path"))
        elif isinstance(item_type, str) and item_type in CODEX_ITEMS:
            self.call(CODEX_ITEMS[item_type], item, key=key, result=result)
        else:
            return
        self.plugin(item)
