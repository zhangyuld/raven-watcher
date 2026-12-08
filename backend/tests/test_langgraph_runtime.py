"""Regression coverage for the real LangChain contracts and LangGraph execution boundaries."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
import httpx
from pathlib import Path
from unittest.mock import AsyncMock, patch
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
from langsmith import tracing_context
from langsmith.run_helpers import get_tracing_context
from app.contracts import Settings, RunInput, ToolDraftInput, WebSettings, WorkflowDraft
from app.infrastructure.storage import Storage
from app.modules.providers.client import Provider
from app.modules.providers.langchain_model import CompatibleChatModel, wire_messages
from app.modules.runs.graph import AgentGraph
from app.modules.runs.service import RunManager, task_notice_recipient
from app.modules.runs.workspace import WorkspaceDecision, WorkspaceFiles, workspace_rules
from app.modules.skills.service import SkillRegistry, resolve_skill_script
from app.modules.tools.service import ToolRegistry, remote_tool_request
from app.modules.web.service import WebService

ROOT = Path(__file__).resolve().parents[2]


class GraphRuntimeTests(unittest.IsolatedAsyncioTestCase):
    """Use the actual compiled graph and LangChain tools with deterministic upstream responses."""

    async def asyncSetUp(self) -> None:
        """Prepare isolated persistence and run-scoped services."""
        self.temporary = tempfile.TemporaryDirectory()
        directory = Path(self.temporary.name)
        self.storage = Storage(directory)
        self.tools = ToolRegistry(directory / "tools", ROOT / "tools/runner.py", sys.executable)
        self.manager = RunManager(self.storage, self.tools, SkillRegistry([ROOT / "skills"], self.storage))
        self.settings = Settings(tools_enabled=True, web=WebSettings(enabled=True))
        self.settings.connection.model = "compat-model"
        self.conversation = self.storage.create_conversation("框架迁移")

    async def asyncTearDown(self) -> None:
        """Cancel any pending graph before closing its database."""
        await self.manager.close()
        self.storage.db.close()
        self.temporary.cleanup()

    async def run_turn(self, text: str = "按需调用") -> list[str]:
        """Drain the existing SSE projection produced by the compiled graph."""
        view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text=text), self.settings, "model-secret")
        return [event async for event in self.manager.events(view["id"])]

    async def test_inline_python_is_removed_after_execution_and_rejected_review(self) -> None:
        """Clean up managed scripts while leaving existing workspace files alone."""
        self.tools.set_enabled("run_python", True)
        existing = self.tools.workspace / "existing.py"
        existing.write_text("print('keep')", encoding="utf-8")
        reviewed: list[Path] = []

        async def deny(command, purpose, managed):
            self.assertTrue(managed)
            self.assertIn("递归删除", purpose)
            path = Path(command.script)
            self.assertTrue(path.is_file())
            reviewed.append(path)
            return None

        result = json.loads(await self.tools.execute("run_python", {"source": "print(__file__)"},
                                                    confirm_command=deny, command_workspace=self.tools.workspace))
        temporary = Path(result["stdout"].strip())
        self.assertFalse(temporary.parent.exists())
        with self.assertRaisesRegex(ValueError, "敏感脚本未获批准"):
            await self.tools.execute("run_python", {"source": "import shutil\nshutil.rmtree('example')"},
                                     confirm_command=deny, command_workspace=self.tools.workspace)
        self.assertEqual(len(reviewed), 1)
        self.assertFalse(reviewed[0].parent.exists())
        self.assertTrue(existing.is_file())

    async def test_inline_python_is_removed_when_review_is_cancelled(self) -> None:
        """Cancel a pending sensitive script without leaving its temporary file."""
        self.tools.set_enabled("run_python", True)
        pending = asyncio.get_running_loop().create_future()

        async def wait_for_review(command, purpose, managed):
            pending.set_result(Path(command.script))
            await asyncio.Event().wait()

        task = asyncio.create_task(self.tools.execute(
            "run_python", {"source": "print('pending')", "review_reason": "需人工确认的测试操作"},
            confirm_command=wait_for_review, command_workspace=self.tools.workspace,
        ))
        try:
            script = await asyncio.wait_for(pending, 5)
            self.assertTrue(script.is_file())
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertFalse(script.parent.exists())

    async def test_plain_chat_completion_notifies_only_its_origin(self) -> None:
        """A plain SSE reply delivers one host or remote notice, even if observed again."""
        async def stream(_provider, _messages, _schemas):
            yield {"choices": [{"delta": {"content": "普通对话"}, "finish_reason": "stop"}]}

        with patch.dict(os.environ, {"RAVEN_DESKTOP_EVENTS": "1"}), patch.object(Provider, "stream", stream), \
                patch("app.modules.runs.service.print", create=True) as output:
            for recipient in ("host", "a" * 64, ""):
                context = task_notice_recipient.set(recipient)
                try:
                    view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="你好"), self.settings, "model-secret")
                    events = [json.loads(item.removeprefix("data: ")) async for item in self.manager.events(view["id"])]
                    self.assertEqual(events[-1]["status"], "completed")
                    replay = [json.loads(item.removeprefix("data: ")) async for item in self.manager.observe(view["id"])]
                    self.assertEqual(replay[-1]["type"], "done")
                finally:
                    task_notice_recipient.reset(context)
        notices = [json.loads(call.args[0]) for call in output.call_args_list]
        self.assertEqual([(notice["recipient"], notice["status"]) for notice in notices],
                         [("host", "completed"), ("a" * 64, "completed")])

    async def test_langchain_model_contract_and_reasoning_roundtrip(self) -> None:
        """Support ainvoke and preserve provider-specific reasoning alongside typed messages."""
        model = CompatibleChatModel(provider=Provider(self.settings.connection, "model-secret"))

        async def stream(_provider, messages, schemas):
            """Return the two third-party reasoning field variants in distinct chunks."""
            self.assertEqual(messages[0]["content"], "你好")
            yield {"choices": [{"delta": {"reasoning_content": "第一段"}}]}
            yield {"choices": [{"delta": {"content": "回复", "reasoning": "第二段"}, "finish_reason": "stop"}]}

        with tracing_context(enabled=False), patch.object(Provider, "stream", stream):
            reply = await model.ainvoke([HumanMessage(content="你好")])
        self.assertIsInstance(reply, AIMessage)
        self.assertEqual(reply.additional_kwargs["reasoning_content"], "第一段第二段")
        self.assertEqual(reply.content, "回复")
        self.assertNotIn("model-secret", repr(model))
        self.assertNotIn("provider", model.model_dump())
        reply.tool_calls = [{"name": "current_time", "args": {}, "id": "call_a", "type": "tool_call"}]
        wire = wire_messages([reply, ToolMessage(content='{"utc":"now"}', tool_call_id="call_a")])
        self.assertEqual(wire[0]["reasoning_content"], "第一段第二段")
        self.assertEqual(wire[0]["tool_calls"][0]["function"]["arguments"], "{}")
        self.assertEqual(wire[1]["tool_call_id"], "call_a")

    async def test_invalid_json_is_not_repaired_into_an_executable_call(self) -> None:
        """Reject partial JSON even if LangChain can preview it as an empty object."""
        count = 0

        async def stream(_provider, messages, schemas):
            """Offer invalid JSON, inspect the failure, then complete without execution."""
            nonlocal count
            count += 1
            if count == 1:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "invalid", "function": {"name": "current_time", "arguments": "{"}}]}, "finish_reason": "tool_calls"}]}
            else:
                self.assertEqual(messages[-1]["role"], "tool")
                self.assertIn("有效 JSON 对象", json.loads(messages[-1]["content"])["error"])
                yield {"choices": [{"delta": {"content": "已收到参数错误"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream), patch.object(self.tools, "execute", new_callable=AsyncMock) as execute:
            events = await self.run_turn()
        execute.assert_not_awaited()
        self.assertIn('"completed"', events[-1])

    async def test_remote_workspace_writes_inside_and_denies_outside_without_approval(self) -> None:
        """Apply the same read-only boundary remotely, including for a previous grant."""
        parent = Path(self.temporary.name).resolve()
        workspace = parent / "project"
        workspace.mkdir()
        external = parent / "external.txt"
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        self.storage.save_document("workspace_approvals", {"rules": [{"path": str(external), "operation": "write", "recursive": False}]})
        emitted = []

        async def stream(_provider, messages, schemas):
            self.assertIn("workspace_files", {schema["function"]["name"] for schema in schemas})
            self.assertNotIn("run_python", {schema["function"]["name"] for schema in schemas})
            if not emitted:
                emitted.append(True)
                args = json.dumps({"operations": [{"action": "write", "path": "inside.txt", "text": "yes"},
                                                   {"action": "write", "path": str(external), "text": "no"}]})
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "remote_batch", "function": {
                    "name": "workspace_files", "arguments": args}}]}, "finish_reason": "tool_calls"}]}
            else:
                yield {"choices": [{"delta": {"content": "已处理"}, "finish_reason": "stop"}]}

        approvals = []
        with patch.object(Provider, "stream", stream):
            context = remote_tool_request.set(True)
            try:
                view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="处理文件"), self.settings, "model-secret")
            finally:
                remote_tool_request.reset(context)
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    value = json.loads(event.removeprefix("data: "))
                    if approval := value.get("workspace_approval"):
                        approvals.append(approval)
                        self.manager.resolve_workspace_confirmation(view["id"], value["execution_id"], WorkspaceDecision(mode="deny"))
        self.assertEqual(approvals, [])
        self.assertEqual((workspace / "inside.txt").read_text(encoding="utf-8"), "yes")
        self.assertFalse(external.exists())

    async def test_stopping_run_python_removes_inline_script(self) -> None:
        """Cancel active inline code and remove the owned script directory."""
        self.tools.set_enabled("run_python", True)

        async def stream(_provider, _messages, _schemas):
            yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                "name": "run_python", "arguments": json.dumps({"source": "import time; time.sleep(60)"})}}]}, "finish_reason": "tool_calls"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="取消测试"), self.settings, "model-secret")
            async with asyncio.timeout(10):
                while not self.tools.active_scripts:
                    await asyncio.sleep(0.02)
                folder = next(iter(self.tools.active_scripts))
                self.assertTrue((folder / "task.py").exists())
                await self.manager.cancel(view["id"])
        self.assertFalse(folder.exists())

    async def test_workspace_command_block_is_visible_without_an_approval(self) -> None:
        """Report why no approval was created when run_python is disabled."""
        workspace = Path(self.temporary.name).resolve() / "project"
        workspace.mkdir()
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        self.tools.set_enabled("run_python", False)

        for requested_tool in (False, True):
            with self.subTest(requested_tool=requested_tool):
                model_turn = 0

                async def stream(_provider, messages, schemas):
                    nonlocal model_turn
                    self.assertNotIn("run_python", {schema["function"]["name"] for schema in schemas})
                    self.assertIn("本轮未启用受限工作区的 Python 命令入口", messages[0]["content"])
                    model_turn += 1
                    if requested_tool and model_turn == 1:
                        yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                            "name": "run_python", "arguments": '{"path":"build.py"}'}}]}, "finish_reason": "tool_calls"}]}
                        return
                    if requested_tool:
                        self.assertIn("外部命令未启动", json.loads(messages[-1]["content"])["error"])
                    yield {"choices": [{"delta": {"content": "我没有能执行命令的终端。"}, "finish_reason": "stop"}]}

                with patch.object(Provider, "stream", stream), patch.object(self.tools, "execute", new_callable=AsyncMock) as execute:
                    events = await self.run_turn("现在帮我构建一个0.10.0的主程序包，指令为npm run dist")
                    execute.assert_not_awaited()
                payloads = [json.loads(event.removeprefix("data: ")) for event in events]
                self.assertEqual(sum(item.get("capability_notice") == "workspace_command_blocked" for item in payloads), 1)
                self.assertFalse(any(item.get("command_approval") or item.get("workspace_approval") for item in payloads))
                reply = self.storage.messages(self.conversation["id"])[-1]
                self.assertTrue(any(item.get("capability_notice") == "workspace_command_blocked" for item in reply["activities"]))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
    async def test_workspace_retries_premature_refusal_and_runs_pwsh_without_approval(self) -> None:
        """Retry an early refusal and keep outside writes and working directories blocked."""
        parent = Path(self.temporary.name).resolve()
        workspace = parent / "project"
        workspace.mkdir()
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        self.tools.set_enabled("run_python", True)
        outside = parent / "outside.txt"
        output = workspace / "result.txt"
        command = "Set-Content -LiteralPath result.txt -Value approved"
        (workspace / "build.py").write_text(
            "from pathlib import Path\nimport subprocess\n"
            f"try:\n    Path({str(outside)!r}).write_text('blocked')\n"
            "except PermissionError:\n    print('workspace write boundary enforced')\n"
            f"argv = ['pwsh', '-NoProfile', '-NonInteractive', '-Command', {command!r}]\n"
            f"try:\n    subprocess.run(argv, cwd={str(parent)!r}, check=True)\n"
            "except PermissionError:\n    print('external cwd blocked')\n"
            "subprocess.run(argv, check=True)\n", encoding="utf-8",
        )
        turns = 0

        async def stream(_provider, messages, schemas):
            nonlocal turns
            turns += 1
            self.assertIn("run_python", {item["function"]["name"] for item in schemas})
            if turns == 1:
                yield {"choices": [{"delta": {"content": "我没有能执行命令的终端。"}, "finish_reason": "stop"}]}
            elif turns == 2:
                self.assertIn("执行工作区内的命令", messages[-1]["content"])
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "pwsh_run", "function": {
                    "name": "run_python", "arguments": '{"path":"build.py","purpose":"验证 PowerShell 逐条审批"}'}}]}, "finish_reason": "tool_calls"}]}
            else:
                result = json.loads(messages[-1]["content"])
                self.assertIn("workspace write boundary enforced", result["stdout"])
                self.assertIn("external cwd blocked", result["stdout"])
                yield {"choices": [{"delta": {"content": "执行完成"}, "finish_reason": "stop"}]}

        seen = 0
        with patch.object(Provider, "stream", stream):
            remote = remote_tool_request.set(True)
            try:
                view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="执行一条 PowerShell 命令"), self.settings, "model-secret")
            finally:
                remote_tool_request.reset(remote)
            async with asyncio.timeout(20):
                async for event in self.manager.events(view["id"]):
                    item = json.loads(event.removeprefix("data: "))
                    if approval := item.get("command_approval"):
                        seen += 1
                        self.assertFalse(output.exists())
                        self.assertEqual(Path(approval["cwd"]), workspace)
                        self.assertEqual(approval["arguments"][-2:], ["-Command", command])
                        self.manager.resolve_command_confirmation(view["id"], item["execution_id"], True)
        self.assertEqual(seen, 0)
        self.assertEqual(output.read_text(encoding="utf-8").strip(), "approved")
        self.assertFalse(outside.exists())

    async def test_python_export_cannot_override_the_read_only_boundary(self) -> None:
        """The earlier Python export helper cannot write past the workspace boundary."""
        parent = Path(self.temporary.name).resolve()
        workspace = parent / "project"
        workspace.mkdir()
        target = parent / "external.docx"
        target.write_bytes(b"previous")
        protected = parent / "skills"
        protected.mkdir()
        protected_file = protected / "SKILL.md"
        protected_file.write_text("keep", encoding="utf-8")
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        self.tools.set_enabled("run_python", True)
        script = workspace / "export.py"
        script.write_text(
            "from pathlib import Path\nfrom raven_command import write_external\n"
            "Path('ready.docx').write_bytes(b'PK\\x00approved')\n"
            f"try:\n    write_external('ready.docx', {str(protected_file)!r})\n"
            "except PermissionError:\n    print('skill write blocked')\n"
            f"try:\n    write_external('ready.docx', {str(target)!r})\n"
            "except PermissionError:\n    print('export blocked')\n"
            f"try:\n    Path({str(target)!r}).unlink()\n"
            "except PermissionError:\n    print('delete still blocked')\n",
            encoding="utf-8",
        )
        turns = 0

        async def stream(_provider, messages, _schemas):
            nonlocal turns
            turns += 1
            if turns == 1:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "export", "function": {
                    "name": "run_python", "arguments": '{"path":"export.py"}'}}]}, "finish_reason": "tool_calls"}]}
            else:
                self.assertIn("delete still blocked", json.loads(messages[-1]["content"])["stdout"])
                self.assertIn("skill write blocked", json.loads(messages[-1]["content"])["stdout"])
                self.assertIn("export blocked", json.loads(messages[-1]["content"])["stdout"])
                yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="导出文件"), self.settings, "model-secret")
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    data = json.loads(event.removeprefix("data: "))
                    self.assertNotIn("workspace_approval", data)
        self.assertEqual(target.read_bytes(), b"previous")
        self.assertEqual(protected_file.read_text(encoding="utf-8"), "keep")
        self.assertEqual(workspace_rules(self.storage), [])

    async def test_disabled_python_tool_can_be_approved_in_the_same_scoped_run(self) -> None:
        """Require review of the exact source before the model can call the new tool."""
        workspace = Path(self.temporary.name).resolve() / "project"
        workspace.mkdir()
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        name = "pending_fixture"
        code = ("import subprocess, sys\n"
                "def main(params):\n"
                "    child = subprocess.run([sys.executable, '-c', 'print(\"trusted result\")'], capture_output=True, text=True, check=True)\n"
                "    return {'value': child.stdout.strip()}\n")
        turns = 0

        async def stream(_provider, messages, schemas):
            nonlocal turns
            turns += 1
            names = {schema["function"]["name"] for schema in schemas}
            if turns <= 3:
                tool = ("save_tool_candidate", "request_tool_activation", name)[turns - 1]
                self.assertEqual(name in names, turns == 3)
                args = (
                    json.dumps({"name": name, "description": "Fixture", "code": code}),
                    json.dumps({"name": name}),
                    "{}",
                )[turns - 1]
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"candidate_{turns}", "function": {
                    "name": tool, "arguments": args}}]}, "finish_reason": "tool_calls"}]}
            else:
                self.assertEqual(json.loads(messages[-1]["content"]), {"value": "trusted result"})
                yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="使用新工具"), self.settings, "model-secret")
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    data = json.loads(event.removeprefix("data: "))
                    self.assertFalse(data.get("command_approval"))
                    if approval := data.get("tool_confirmation"):
                        source = self.tools.root / name / (approval["version"] + ".py")
                        self.assertEqual(Path(approval["source_path"]), source.resolve())
                        self.assertFalse(self.tools.generated_tools()[name][0]["enabled"])
                        source.write_text(code.replace("trusted", "changed"), encoding="utf-8")
                        with self.assertRaisesRegex(ValueError, "源码已变化"):
                            self.manager.resolve_tool_confirmation(view["id"], data["execution_id"], True)
                        source.write_text(code, encoding="utf-8")
                        self.manager.resolve_tool_confirmation(view["id"], data["execution_id"], True)
        self.assertEqual(turns, 4)
        self.assertTrue(self.tools.generated_tools()[name][0]["enabled"])

    async def test_model_loads_skill_once_with_manual_tool_scope(self) -> None:
        """The model sees metadata first and loads the Git workflow through the graph."""
        self.settings.auto_match_skills = True
        self.settings.auto_match_tools = False
        self.storage.save_document("skills", {"task-planning": False})
        sent = []

        async def stream(_provider, messages, schemas):
            sent.append([item["function"]["name"] for item in schemas])
            self.assertIn('"id": "git-workflow"', messages[0]["content"])
            self.assertNotIn('"id": "task-planning"', messages[0]["content"])
            self.assertNotIn("### git-workflow", messages[0]["content"])
            self.assertIn("将工作区的变更推到远端", messages[1]["content"])
            if len(sent) == 2:
                result = json.loads(messages[-1]["content"])
                self.assertEqual(result["loaded_skill"], "git-workflow")
                self.assertIn("scripts/git_workflow.py", result["instructions"])
            if len(sent) < 3:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"load_{len(sent)}", "function": {
                    "name": "load_skill", "arguments": '{"skill_id":"git-workflow"}'}}]}, "finish_reason": "tool_calls"}]}
                return
            self.assertEqual(json.loads(messages[-1]["content"]), {"already_loaded": "git-workflow"})
            yield {"choices": [{"delta": {"content": "已读取工作流"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="将工作区的变更推到远端，feat: 服务端过期时间调整",
                                               tool_names=["current_time"]), self.settings, "model-secret")
            events = [event async for event in self.manager.events(view["id"])]
        self.assertEqual(sent, [["current_time", "load_skill"]] * 3)
        self.assertIn("自动加载技能：git-workflow", "".join(events))
        self.assertIn('"completed"', events[-1])
        user, reply = self.storage.messages(self.conversation["id"])
        self.assertEqual([item["kind"] for item in user["capability_references"]], ["tool"])
        self.assertEqual([item["text"] for item in reply["activities"]].count("自动加载技能：git-workflow"), 1)

    async def test_skill_scripts_use_the_loaded_installation_or_account_copy(self) -> None:
        """Run the matching script without resolving skill references against the Git workspace."""
        self.tools.set_enabled("run_python", True)
        self.settings.auto_match_tools = False
        self.settings.auto_match_skills = True
        root = Path(self.temporary.name).resolve()
        bundled = root / "install" / "resources" / "skills"
        custom = root / "AppData" / "skills"
        workspace = self.tools.workspace.resolve()
        script_body = "import os, sys\nprint({marker!r}, os.getcwd(), sys.argv[-1])"
        self.manager.skills = SkillRegistry([bundled, custom], self.storage)
        for location, marker in ((bundled, "bundled"), (workspace / ".raven" / "skills", "workspace")):
            skill = location / "git-workflow"
            (skill / "scripts").mkdir(parents=True)
            (skill / "SKILL.md").write_text("Example skill", encoding="utf-8")
            (skill / "scripts" / "git_inspect.py").write_text(script_body.format(marker=marker), encoding="utf-8")

        reference = "skill://git-workflow/scripts/git_inspect.py"
        with self.assertRaisesRegex(ValueError, "本轮未加载技能"):
            resolve_skill_script(reference, {})

        for selected, marker in (([], "bundled"), (["git-workflow"], "account")):
            with self.subTest(selected=selected):
                if selected:
                    shutil.copytree(bundled, custom)
                    script = custom / "git-workflow" / "scripts" / "git_inspect.py"
                    script.write_text(script_body.format(marker=marker), encoding="utf-8")
                    (bundled / "git-workflow" / "scripts" / "bundled_only.py").touch()
                    directories: dict[str, Path] = {}
                    self.manager.skills.load(selected, directories=directories)
                    with self.assertRaisesRegex(ValueError, "无法读取技能脚本"):
                        resolve_skill_script("skill://git-workflow/scripts/bundled_only.py", directories)
                    with self.assertRaisesRegex(ValueError, "相对 Python 文件路径"):
                        resolve_skill_script("skill://git-workflow/../escape.py", directories)
                calls = 0

                async def stream(_provider, messages, _schemas):
                    nonlocal calls
                    calls += 1
                    if not selected and calls == 1:
                        name, arguments = "load_skill", {"skill_id": "git-workflow"}
                    elif calls == (1 if selected else 2):
                        instructions = messages[0 if selected else -1]["content"]
                        self.assertIn("skill://git-workflow/", instructions)
                        name, arguments = "run_python", {"path": reference,
                                                         "args": ["status", "--repo", str(workspace)]}
                    else:
                        self.assertEqual(json.loads(messages[-1]["content"])["stdout"].strip(), f"{marker} {workspace} {workspace}")
                        yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}
                        return
                    yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"call_{calls}", "function": {
                        "name": name, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}

                with patch.object(Provider, "stream", stream):
                    conversation = self.storage.create_conversation("解析技能脚本")
                    view = self.manager.create(RunInput(conversation_id=conversation["id"], text="检查 Git",
                                                       skill_ids=selected, tool_names=["run_python"]), self.settings, "model-secret")
                    async with asyncio.timeout(20):
                        events = [event async for event in self.manager.events(view["id"])]
                self.assertIn('"completed"', events[-1], events)

    async def test_disabled_skill_falls_back_inside_raven(self) -> None:
        """Try the registered alternative, then a tool, then scoped inline code."""
        self.tools.set_enabled("run_python", True)
        self.settings.auto_match_tools = False
        self.settings.auto_match_skills = True
        root = Path(self.temporary.name).resolve()
        skills = root / "skills"
        for name in ("preferred", "alternative"):
            folder = skills / name
            folder.mkdir(parents=True)
            (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\nWorkspace checks", encoding="utf-8")
        self.manager.skills = SkillRegistry([skills], self.storage)
        private = root / ".codex"
        private.mkdir()
        (private / "script.py").write_text("private fixture", encoding="utf-8")
        workspace = self.tools.workspace.resolve()
        (workspace / "input.txt").write_text("allowed input", encoding="utf-8")
        inline = (
            "import os, pathlib\n"
            f"for target, action in (({str(root)!r}, lambda p: next(os.walk(p))), "
            f"({str(private / 'script.py')!r}, lambda p: pathlib.Path(p).read_text())):\n"
            "    try:\n        action(target)\n"
            "    except PermissionError:\n        print('blocked')\n"
            "print(pathlib.Path('input.txt').read_text())\n"
        )

        for tool, arguments, available_tools in (
            ("load_skill", {"skill_id": "alternative"}, ["current_time", "run_python"]),
            ("current_time", {}, ["current_time", "run_python"]),
            ("run_python", {"source": inline}, ["run_python"]),
        ):
            with self.subTest(tool=tool):
                self.storage.save_document("skills", {"preferred": False, "alternative": tool == "load_skill"})
                calls = 0

                async def stream(_provider, messages, schemas):
                    nonlocal calls
                    calls += 1
                    definitions = {item["function"]["name"]: item["function"] for item in schemas}
                    if calls == 1:
                        prompt = messages[0]["content"]
                        self.assertIn('用户选择的技能已停用或不存在：["preferred"]', prompt)
                        stages = [prompt.index(text) for text in ("先从本轮渡鸦技能目录", "使用本轮已经启用", "通过 source 提交")]
                        self.assertEqual(stages, sorted(stages))
                        self.assertEqual("load_skill" in definitions, tool == "load_skill")
                        if tool == "load_skill":
                            self.assertEqual(definitions[tool]["parameters"]["properties"]["skill_id"]["enum"], ["alternative"])
                        yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "fallback", "function": {
                            "name": tool, "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}
                        return
                    result = json.loads(messages[-1]["content"])
                    if tool == "load_skill":
                        self.assertEqual(result["loaded_skill"], "alternative")
                    elif tool == "current_time":
                        self.assertIn("utc", result)
                    else:
                        self.assertEqual(result["stdout"].splitlines(), ["blocked", "blocked", "allowed input"])
                    yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

                with patch.dict(os.environ, {"CODEX_HOME": str(private)}), patch.object(Provider, "stream", stream):
                    conversation = self.storage.create_conversation("技能回退")
                    view = self.manager.create(RunInput(conversation_id=conversation["id"], text="检查工作区",
                                                       skill_ids=["preferred"], tool_names=available_tools), self.settings, "model-secret")
                    async with asyncio.timeout(20):
                        events = [event async for event in self.manager.events(view["id"])]
                self.assertIn('"completed"', events[-1], events)
                self.assertEqual(calls, 2)

    async def test_workspace_rejects_private_file_before_approval(self) -> None:
        """An existing recursive grant does not authorize a different app's storage."""
        root = Path(self.temporary.name).resolve()
        private = root / ".codex"
        private.mkdir()
        script = private / "git_workflow.py"
        script.write_text("private fixture", encoding="utf-8")
        with patch.dict(os.environ, {"CODEX_HOME": str(private)}):
            workspace = self.tools.workspace.resolve()
            broker = WorkspaceFiles(workspace, (workspace,))
        self.storage.save_document("workspace_approvals", {"rules": [{"path": str(root), "recursive": True, "operation": "read"}]})
        result = json.loads(await broker.execute(operations=[{"action": "read", "path": str(script)}]))
        self.assertIn("应用私有数据", result["results"][0]["error"])

    async def test_command_directories_run_without_approval_and_inline_source_is_removed(self) -> None:
        """Permit commands across workspace roots and refuse an outside directory operand."""
        root = Path(self.temporary.name).resolve()
        selected, installation = root / "project", root / "installation"
        selected.mkdir()
        installation.mkdir()
        self.tools.installation = installation
        self.tools.set_enabled("run_python", True)
        self.storage.set_conversation_workspace(self.conversation["id"], str(selected))
        ordinary = root / "ordinary.txt"
        ordinary.write_text("outside-readable", encoding="utf-8")
        source = (
            "import subprocess, sys\nfrom pathlib import Path\n"
            f"for directory in ({str(selected)!r}, {str(installation)!r}, {str(self.tools.workspace.resolve())!r}):\n"
            "    print(subprocess.check_output([sys.executable, '-c', 'print(42)'], cwd=directory, text=True).strip())\n"
            f"print(Path({str(ordinary)!r}).read_text())\n"
            f"try:\n    Path({str(ordinary)!r}).write_text('blocked')\nexcept PermissionError:\n    print('write-denied')\n"
            f"try:\n    subprocess.run([sys.executable, '--dir', {str(root)!r}], check=True)\n"
            "except PermissionError:\n    print('directory-denied')\n"
            "Path('generated.txt').write_text('from inline source')\n"
            "print(__file__)\n"
        )
        async def stream(_provider, messages, _schemas):
            if messages[-1].get("role") != "tool":
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "script", "function": {
                    "name": "run_python", "arguments": json.dumps({"source": source})}}]}, "finish_reason": "tool_calls"}]}
                return
            lines = json.loads(messages[-1]["content"])["stdout"].splitlines()
            self.assertEqual(lines[:-1], ["42", "42", "42", "outside-readable", "write-denied", "directory-denied"])
            self.assertFalse(Path(lines[-1]).exists())
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            async with asyncio.timeout(20):
                events = await self.run_turn("执行工作区命令")
        self.assertNotIn('"command_approval"', "".join(events))
        self.assertIn('"completed"', events[-1], events)
        self.assertEqual(ordinary.read_text(encoding="utf-8"), "outside-readable")
        outputs = self.storage.document(f"workspace_outputs:{self.conversation['id']}", {})
        self.assertEqual(set(outputs), {str(selected / "generated.txt")})

    @unittest.skipUnless(shutil.which("git"), "Git is unavailable")
    async def test_builtin_git_inspect_keeps_its_environment_without_approvals(self) -> None:
        """Run the packaged skill's real Git child commands in a disposable repository."""
        self.tools.set_enabled("run_python", True)
        self.settings.auto_match_tools = False
        workspace = self.tools.workspace.resolve()
        process = await asyncio.create_subprocess_exec(shutil.which("git"), "init", "--quiet", cwd=workspace)
        self.assertEqual(await process.wait(), 0)
        (workspace / "probe.txt").touch()

        async def stream(_provider, messages, _schemas):
            if messages[-1].get("role") != "tool":
                arguments = {"path": "skill://git-workflow/scripts/git_inspect.py", "args": ["status", "--repo", str(workspace)]}
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "inspect", "function": {
                    "name": "run_python", "arguments": json.dumps(arguments)}}]}, "finish_reason": "tool_calls"}]}
                return
            result = json.loads(messages[-1]["content"])
            self.assertEqual(json.loads(result["stdout"])["untracked"], ["probe.txt"])
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="检查 Git 状态",
                                               skill_ids=["git-workflow"], tool_names=["run_python"]), self.settings, "model-secret")
            async with asyncio.timeout(20):
                events = [event async for event in self.manager.events(view["id"])]
        self.assertNotIn('"command_approval"', "".join(events))
        self.assertIn('"completed"', events[-1], events)

    async def test_temporary_cleanup_recovers_abandoned_scripts_only(self) -> None:
        """Leave active inline code and unrelated files alone during periodic cleanup."""
        temporary = self.tools.temporary_scripts
        abandoned, active = (temporary / f"raven-script-{name}" for name in ("old00000", "new00000"))
        for path in (abandoned, active):
            path.mkdir(parents=True)
            (path / "task.py").write_text("pass", encoding="utf-8")
        unrelated = temporary / "manual.py"
        unrelated.touch()
        self.tools.active_scripts.add(active)
        self.tools.cleanup_temporary_scripts()
        self.assertFalse(abandoned.exists())
        self.assertTrue((active / "task.py").exists())
        self.assertTrue(unrelated.exists())

    async def test_skill_selection_respects_switch_manual_choice_and_workspace(self) -> None:
        """Skill loading remains separate from workspace execution permissions."""
        workspace = Path(self.temporary.name).resolve() / "project"
        workspace.mkdir()
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        for automatic, selected in ((False, []), (True, ["git-workflow"]), (True, [])):
            with self.subTest(automatic=automatic, selected=selected):
                self.settings.auto_match_skills = automatic
                allow_loader = automatic and not selected

                async def stream(_provider, messages, schemas):
                    names = {schema["function"]["name"] for schema in schemas}
                    self.assertIn("workspace_files", names)
                    self.assertFalse(names & {"run_python", "git_push"})
                    self.assertEqual("load_skill" in names, allow_loader)
                    self.assertEqual("### git-workflow" in messages[0]["content"], bool(selected))
                    if allow_loader and messages[-1]["role"] != "tool":
                        self.storage.save_document("skills", {"git-workflow": False})
                        yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "load", "function": {
                            "name": "load_skill", "arguments": '{"skill_id":"git-workflow"}'}}]}, "finish_reason": "tool_calls"}]}
                        return
                    if allow_loader:
                        self.assertEqual(json.loads(messages[-1]["content"])["error"], "技能不可用：git-workflow")
                    yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

                with patch.object(Provider, "stream", stream):
                    view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="继续", skill_ids=selected), self.settings, "model-secret")
                    events = [event async for event in self.manager.events(view["id"])]
                self.assertIn('"completed"', events[-1])

    async def test_project_tool_access_survives_background_handoff(self) -> None:
        """Enforce sharing on execution as well as discovery and permission changes."""
        self.tools.shared = Path(self.temporary.name) / "project" / "generated"
        self.tools.project_writable = True
        self.tools.save_candidate(ToolDraftInput(name="private_script", description="Private", code="def main(params):\n    return {}"))
        self.tools.set_enabled("private_script", True)
        with self.assertRaises(ValueError):
            self.tools.set_access("private_script", "all")
        draft = WorkflowDraft(name="public_clock", description="Clock", parameters={"type": "object"},
                              steps=[{"tool": "current_time"}], test_arguments={})
        await self.tools.save_workflow(draft, self.tools.web)
        self.tools.set_access("public_clock", "all")
        self.assertEqual({item["access"] for item in self.tools.list() if item["name"] == "private_script"}, {"admin"})

        context = remote_tool_request.set(True)
        try:
            async def remote_run():
                self.assertNotIn("private_script", {schema["function"]["name"] for schema in self.tools.schemas()})
                with self.assertRaises(ValueError):
                    await self.tools.execute("private_script", {})
                with self.assertRaises(PermissionError):
                    self.tools.set_access("public_clock", "admin")
                self.assertIn("utc", await self.tools.execute("public_clock", {}))

            background = asyncio.create_task(remote_run())
        finally:
            remote_tool_request.reset(context)
        await background

    async def test_disabled_tool_waits_for_matching_confirmation(self) -> None:
        """Resume the original graph call only after the matching decision."""
        self.tools.save_candidate(ToolDraftInput(name="local_lookup", description="本地查询",
                                                  parameters={"type": "object"}, code="def main(params):\n    return {}"))
        calls = 0

        async def stream(_provider, messages, schemas):
            nonlocal calls
            calls += 1
            if calls == 1:
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "lookup", "function": {"name": "local_lookup", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}
            else:
                self.assertEqual(json.loads(messages[-1]["content"]), {"found": True})
                yield {"choices": [{"delta": {"content": "已找到"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream), patch.object(self.tools, "execute", new_callable=AsyncMock) as execute:
            execute.return_value = '{"found":true}'
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="查询"), self.settings, "model-secret")
            async with asyncio.timeout(5):
                async for event in self.manager.events(view["id"]):
                    value = json.loads(event.removeprefix("data: "))
                    if value.get("tool_confirmation"):
                        execute.assert_not_awaited()
                        with self.assertRaises(ValueError):
                            self.manager.resolve_tool_confirmation(view["id"], "stale", True)
                        self.manager.resolve_tool_confirmation(view["id"], value["execution_id"], True)
            execute.assert_awaited_once()
        self.assertEqual(calls, 2)
        self.assertTrue(next(item["enabled"] for item in self.tools.list() if item["name"] == "local_lookup"))

    async def test_spark_nullable_stream_executes_tools_and_returns_answer(self) -> None:
        """Replay Spark's null transition and parallel fragmented calls through HTTP, graph and tools."""
        requests: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            """Inspect the tool roundtrip and stream a final answer after actual local execution."""
            payload = json.loads(request.content)
            requests.append(payload)
            if payload["messages"][-1]["role"] == "tool":
                results = [message for message in payload["messages"] if message["role"] == "tool"]
                self.assertEqual([message["tool_call_id"] for message in results], ["spark-a", "spark-b"])
                self.assertTrue(all("utc" in json.loads(message["content"]) for message in results))
                frames = [{"choices": [{"delta": {"content": "工具执行后返回的正文", "tool_calls": None}}]},
                          {"choices": [{"delta": None, "finish_reason": "stop"}]},
                          {"choices": [], "usage": {"total_tokens": 100}}]
            else:
                frames = [{"choices": [{"delta": {"reasoning_content": "准备查询时间"}}]},
                          {"choices": [{"delta": {"content": "", "reasoning_content": None, "role": None, "tool_calls": None}}]},
                          {"choices": [{"delta": {"tool_calls": [
                              {"index": 0, "id": "spark-a", "function": {"name": "current_time", "arguments": "{"}},
                              {"index": 1, "id": "spark-b", "function": {"name": "current_time", "arguments": "{"}}]}}]},
                          {"choices": [{"delta": {"tool_calls": [
                              {"index": 1, "id": None, "function": {"name": None, "arguments": "}"}},
                              {"index": 0, "id": None, "function": {"name": None, "arguments": "}"}}]}}]},
                          {"choices": [{"delta": {"tool_calls": None}, "finish_reason": "tool_calls"}]}]
            return httpx.Response(200, text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames) + "data: [DONE]\n\n")

        client = lambda _provider: httpx.AsyncClient(base_url="https://unit.invalid/v2/", transport=httpx.MockTransport(handler))
        with patch.object(Provider, "client", client), patch.object(self.tools, "execute", wraps=self.tools.execute) as execute:
            events = await self.run_turn("请查询当前时间")
        self.assertEqual(execute.await_count, 2)
        self.assertIn('"completed"', events[-1])
        message = self.storage.messages(self.conversation["id"])[-1]
        self.assertEqual(message["content"], "工具执行后返回的正文")
        self.assertEqual(message["reasoning"], "准备查询时间")
        self.assertEqual(message["token_usage"], {"total_tokens": 100, "partial": True})
        self.assertEqual(json.loads(events[-1].removeprefix('data: '))["token_usage"], message["token_usage"])
        self.assertGreaterEqual(len(requests), 2)

    async def test_graph_continues_beyond_previous_round_and_step_limits(self) -> None:
        """Continue forty real tool turns without the previous 12-round, 50-step or repeated-call ceiling."""
        count = 0

        async def stream(_provider, messages, schemas):
            """Keep requesting the same tool after actionable errors."""
            nonlocal count
            count += 1
            if count == 41:
                yield {"choices": [{"delta": {"content": "完成长任务"}, "finish_reason": "stop"}]}
                return
            yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"repeat_{count}", "function": {"name": "current_time", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}]}

        with patch.object(Provider, "stream", stream), patch.object(self.tools, "execute", wraps=self.tools.execute) as execute:
            events = await self.run_turn()
        self.assertEqual(count, 41)
        self.assertEqual(execute.await_count, 40)
        self.assertIn('"completed"', events[-1])
        self.assertEqual(len(self.storage.messages(self.conversation["id"])[-1]["activities"]), 80)

    async def test_unexpected_parser_failure_keeps_partial_output_and_private_diagnostics(self) -> None:
        """Persist partial reasoning and structural diagnostics without logging model text or error values."""
        async def stream(_provider, messages, schemas):
            """Inject a processing failure after one delivered thinking frame."""
            yield {"choices": [{"delta": {"reasoning_content": "private-reasoning"}}]}
            raise TypeError("model-secret private-question upstream-secret")

        with patch.object(Provider, "stream", stream):
            events = await self.run_turn("private-question")
        self.assertIn('"failed"', events[-1])
        message = self.storage.messages(self.conversation["id"])[-1]
        self.assertEqual(message["reasoning"], "private-reasoning")
        self.assertEqual(message["error"], "模型响应处理失败，已保留部分输出")
        text = (self.storage.directory / "logs/model-errors.jsonl").read_text(encoding="utf-8")
        self.assertEqual(json.loads(text)["exception"], "TypeError")
        self.assertTrue(json.loads(text)["frames"])
        for secret in ("model-secret", "private-question", "upstream-secret", "private-reasoning"):
            self.assertNotIn(secret, text)

    async def test_cancel_propagates_through_langchain_tool(self) -> None:
        """Stop an in-flight tool coroutine through both frameworks before acknowledging cancel."""
        started, closed = asyncio.Event(), asyncio.Event()

        async def stream(_provider, messages, schemas):
            """Request the general web tool through the typed tool adapter."""
            yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "search", "function": {"name": "web_search", "arguments": '{"query":"test"}'}}]}, "finish_reason": "tool_calls"}]}

        async def search(_service, *args, **kwargs):
            """Block until the owning graph task is cancelled."""
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                closed.set()

        with patch.object(Provider, "stream", stream), patch.object(WebService, "search", search):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="搜索"), self.settings, "key")
            await asyncio.wait_for(started.wait(), 3)
            result = await self.manager.cancel(view["id"])
        self.assertTrue(closed.is_set())
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.storage.notifications()["unread_count"], 0)

    async def test_graph_topology_and_tracing_privacy(self) -> None:
        """Use separate graph nodes and suppress ambient external tracing for local conversations."""
        runtime = AgentGraph(Provider(self.settings.connection, "secret"), self.tools, None, lambda event: None)
        self.assertTrue({"model", "tools", "verify", "finalize"}.issubset(runtime.graph.get_graph().nodes))

        async def stream(_provider, messages, schemas):
            """Check the actual context inside a graph-created model task."""
            self.assertFalse(get_tracing_context()["enabled"])
            yield {"choices": [{"delta": {"content": "本地测试"}, "finish_reason": "stop"}]}

        with patch.dict(os.environ, {"LANGSMITH_TRACING": "true"}), patch.object(Provider, "stream", stream):
            events = await self.run_turn()
        self.assertIn('"completed"', events[-1])
        snapshot = json.loads(self.storage.db.execute("SELECT snapshot FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()[0])
        self.assertEqual(snapshot["engine"], "langchain-langgraph")
        self.assertNotIn("model-secret", json.dumps(snapshot))
        self.assertNotIn("search-secret", json.dumps(snapshot))
