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

    async def test_workspace_batches_pause_and_separate_write_from_delete(self) -> None:
        """Exercise the compiled graph, persistence and independent operation grants."""
        root = Path(self.temporary.name).resolve()
        workspace = root / "project"
        workspace.mkdir()
        external = root / "outside.txt"
        skipped = root / "skipped.txt"
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        batches = [
            [{"action": "write", "path": str(external), "text": "first"}, {"action": "write", "path": str(skipped), "text": "no"}],
            [{"action": "write", "path": str(external), "text": "updated"}],
            [{"action": "delete", "path": str(external)}],
        ]
        observed = []
        events = []
        turn = 0

        async def stream(_provider, messages, schemas):
            nonlocal turn
            names = {schema["function"]["name"] for schema in schemas}
            self.assertIn("workspace_files", names)
            self.assertNotIn("run_python", names)
            if turn < len(batches):
                args = json.dumps({"operations": batches[turn]})
                turn += 1
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": f"batch_{turn}", "function": {
                    "name": "workspace_files", "arguments": args}}]}, "finish_reason": "tool_calls"}]}
            else:
                yield {"choices": [{"delta": {"content": "已完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="批量修改"), self.settings, "model-secret")
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    value = json.loads(event.removeprefix("data: "))
                    events.append(value)
                    approval = value.get("workspace_approval")
                    if not approval:
                        continue
                    observed.append([target["operation"] for target in approval["targets"]])
                    if len(observed) == 1:
                        self.assertFalse(external.exists())
                        decision = WorkspaceDecision(mode="remember", selected=[0])
                    else:
                        self.assertEqual(external.read_text(encoding="utf-8"), "updated")
                        decision = WorkspaceDecision(mode="deny")
                    self.manager.resolve_workspace_confirmation(view["id"], value["execution_id"], decision)
        self.assertEqual(observed, [["write", "write"], ["delete"]], events)
        self.assertEqual(external.read_text(encoding="utf-8"), "updated")
        self.assertFalse(skipped.exists())
        self.assertEqual([(rule["path"], rule["operation"]) for rule in workspace_rules(self.storage)], [(str(external), "write")])

    async def test_remote_workspace_uses_same_root_but_requires_its_own_external_approval(self) -> None:
        """Allow scoped remote file access without inheriting host-only grants."""
        parent = Path(self.temporary.name).resolve()
        workspace = parent / "project"
        workspace.mkdir()
        external = parent / "external.txt"
        self.storage.set_conversation_workspace(self.conversation["id"], str(workspace))
        broker = WorkspaceFiles(self.storage, workspace, AsyncMock(), lambda _text: None)
        self.storage.save_document("workspace_approvals", {"rules": [broker.grant(external, "write", False)]})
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
        self.assertEqual(len(approvals), 1)
        self.assertTrue(approvals[0]["remote"])
        self.assertEqual((workspace / "inside.txt").read_text(encoding="utf-8"), "yes")
        self.assertFalse(external.exists())

    async def test_run_python_requires_a_fresh_decision_for_every_command(self) -> None:
        """Exercise two real subprocess requests through the graph with opposite decisions."""
        self.tools.set_enabled("run_python", True)
        script = self.tools.workspace / "commands.py"
        marker = self.tools.workspace / "ran.txt"
        write_approved = f"from pathlib import Path; Path({str(marker)!r}).write_text('approved')"
        script.write_text(
            "import subprocess, sys\n"
            f"subprocess.run([sys.executable, '-c', {write_approved!r}], check=True)\n"
            "try:\n"
            f"    subprocess.run([sys.executable, '-c', {write_approved.replace('approved', 'denied')!r}], check=True)\n"
            "except PermissionError:\n"
            '    print("second denied")\n',
            encoding="utf-8",
        )
        decisions = []
        model_round = 0

        async def stream(_provider, messages, schemas):
            nonlocal model_round
            self.assertEqual([tool["function"]["name"] for tool in schemas].count("run_python"), 1)
            model_round += 1
            if model_round == 1:
                args = json.dumps({"path": "commands.py", "purpose": "验证逐条审批"})
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                    "name": "run_python", "arguments": args}}]}, "finish_reason": "tool_calls"}]}
                return
            self.assertIn("second denied", json.loads(messages[-1]["content"])["stdout"])
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="执行脚本"), self.settings, "model-secret")
            async with asyncio.timeout(15):
                async for event in self.manager.events(view["id"]):
                    value = json.loads(event.removeprefix("data: "))
                    if not (approval := value.get("command_approval")):
                        continue
                    identity = value["execution_id"]
                    self.assertEqual(approval["purpose"], "验证逐条审批")
                    self.assertEqual(Path(approval["script"]), script.resolve())
                    self.assertEqual(Path(approval["executable"]), Path(sys.executable).resolve())
                    self.assertEqual(Path(approval["cwd"]), self.tools.workspace.resolve())
                    if not decisions:
                        self.assertFalse(marker.exists())
                    else:
                        self.assertEqual(marker.read_text(encoding="utf-8"), "approved")
                        with self.assertRaisesRegex(ValueError, "审批已结束"):
                            self.manager.resolve_command_confirmation(view["id"], decisions[0], True)
                    self.manager.resolve_command_confirmation(view["id"], identity, not decisions)
                    decisions.append(identity)
        self.assertEqual(len(decisions), 2)
        self.assertEqual(marker.read_text(encoding="utf-8"), "approved")
        history = self.storage.messages(self.conversation["id"])[-1]["activities"]
        self.assertEqual(sum(bool(item.get("command_approval")) for item in history), 2)

    @unittest.skipUnless(shutil.which("git"), "Git is needed for subprocess approval coverage")
    async def test_workspace_git_runs_directly_while_destructive_commands_still_pause(self) -> None:
        """Queries and cached diffs execute inside the workspace; a hard reset still asks."""
        self.tools.set_enabled("run_python", True)
        git = str(Path(shutil.which("git")).resolve())
        script = self.tools.workspace / "queries.py"
        script.write_text(
            "import subprocess\n"
            f"git = {git!r}\n"
            "subprocess.run([git, '--version'], check=True)\n"
            "subprocess.run([git, 'status', '--short'], capture_output=True)\n"
            "subprocess.run([git, '-C', '.', 'diff', '--cached', '--stat'], capture_output=True)\n"
            "try:\n"
            "    subprocess.run([git, 'reset', '--hard'], capture_output=True)\n"
            "except PermissionError:\n"
            "    print('sensitive denied')\n", encoding="utf-8")

        async def stream(_provider, messages, _schemas):
            if not isinstance(messages[-1], dict) or messages[-1].get("role") != "tool":
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                    "name": "run_python", "arguments": '{"path":"queries.py"}'}}]}, "finish_reason": "tool_calls"}]}
                return
            self.assertIn("sensitive denied", json.loads(messages[-1]["content"])["stdout"])
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith(("GIT_", "NPM_CONFIG_", "NODE_OPTIONS"))}
        with patch.dict(os.environ, environment, clear=True), patch.object(Provider, "stream", stream), \
                patch.object(self.manager, "_notify_desktop") as notice:
            for _ in range(2):
                approvals, direct = [], []
                view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="检查 Git"), self.settings, "model-secret")
                async with asyncio.timeout(20):
                    async for event in self.manager.events(view["id"]):
                        value = json.loads(event.removeprefix("data: "))
                        if approval := value.get("command_approval"):
                            identity = value["execution_id"]
                            approvals.append((approval["arguments"], approval["task_scope"]))
                            if approval["task_scope"] is None:
                                with self.assertRaisesRegex(ValueError, "单次审批"):
                                    self.manager.resolve_command_confirmation(view["id"], identity, True, reuse=True)
                            self.manager.resolve_command_confirmation(view["id"], identity, False)
                        if str(value.get("text", "")).startswith("工作区内直接执行"):
                            direct.append(value["text"])
                self.assertEqual(approvals, [(["reset", "--hard"], None)])
                self.assertEqual(len(direct), 3)
            self.assertEqual([args[1] for args, _ in notice.call_args_list],
                             ["approval", "completed"] * 2)

    async def test_automatic_approval_is_silent_and_leaves_destructive_python_manual(self) -> None:
        """Exercise the toggle with real subprocesses and verify approval notifications."""
        self.tools.set_enabled("run_python", True)
        script = self.tools.workspace / "check_runtime.py"
        database = self.tools.workspace / "fixture.sqlite3"
        database.write_bytes(b"fixture")
        script.write_text(
            "import subprocess, sys\n"
            "subprocess.run([sys.executable, '--version'], check=True)\n"
            "try:\n"
            "    subprocess.run([sys.executable, '-c', "
            "'from pathlib import Path; Path(\"fixture.sqlite3\").unlink()'], check=True)\n"
            "except PermissionError:\n"
            "    print('destructive operation denied')\n",
            encoding="utf-8",
        )

        async def stream(_provider, messages, _schemas):
            if not isinstance(messages[-1], dict) or messages[-1].get("role") != "tool":
                yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                    "name": "run_python", "arguments": '{"path":"check_runtime.py"}'}}]}, "finish_reason": "tool_calls"}]}
                return
            self.assertIn("destructive operation denied", json.loads(messages[-1]["content"])["stdout"])
            yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        environment = {key: value for key, value in os.environ.items()
                       if not key.upper().startswith(("GIT_", "NPM_CONFIG_", "NODE_OPTIONS"))}
        with patch.dict(os.environ, environment, clear=True), patch.object(Provider, "stream", stream):
            for enabled in (True, False):
                with self.subTest(enabled=enabled), patch.object(self.manager, "_notify_desktop") as notice:
                    self.settings.auto_approve_safe_operations = enabled
                    view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="检查运行环境"), self.settings, "model-secret")
                    approvals, automatic, exit_ids = [], [], []
                    version_identity = None
                    async with asyncio.timeout(20):
                        async for event in self.manager.events(view["id"]):
                            value = json.loads(event.removeprefix("data: "))
                            if approval := value.get("command_approval"):
                                argument = approval["arguments"][0]
                                approvals.append(argument)
                                if argument == "--version":
                                    version_identity = value["execution_id"]
                                self.manager.resolve_command_confirmation(view["id"], value["execution_id"], argument == "--version")
                            if value.get("text", "").startswith("帮我审批已放行"):
                                automatic.append(value["text"])
                                self.assertTrue(value["execution_id"])
                                version_identity = value["execution_id"]
                                self.assertEqual(value["command_detail"]["arguments"], ["--version"])
                                self.assertEqual(Path(value["command_detail"]["script"]), script.resolve())
                            if value.get("text") == "命令已退出（退出码 0）":
                                exit_ids.append(value["execution_id"])
                    self.assertEqual(approvals, ["-c"] if enabled else ["--version", "-c"])
                    self.assertEqual(automatic, ["帮我审批已放行：Python 版本查询"] if enabled else [])
                    self.assertIsNotNone(version_identity)
                    self.assertEqual(exit_ids, [version_identity])
                    self.assertEqual([call.args[1] for call in notice.call_args_list],
                                     ["approval"] * len(approvals) + ["completed"])
                    self.assertTrue(database.exists())

    async def test_stopping_run_python_closes_pending_command(self) -> None:
        """Stopping while approval is pending denies the command and clears its live request."""
        self.tools.set_enabled("run_python", True)
        script = self.tools.workspace / "waiting.py"
        marker = self.tools.workspace / "unexpected.txt"
        attempted_write = f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')"
        script.write_text(f"import sys, subprocess\nsubprocess.run([sys.executable, '-c', {attempted_write!r}])", encoding="utf-8")

        async def stream(_provider, _messages, _schemas):
            yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "python", "function": {
                "name": "run_python", "arguments": '{"path":"waiting.py"}'}}]}, "finish_reason": "tool_calls"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="取消测试"), self.settings, "model-secret")
            identity = ""
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    value = json.loads(event.removeprefix("data: "))
                    if value.get("command_approval"):
                        identity = value["execution_id"]
                        stopped = await self.manager.cancel(view["id"])
                        self.assertEqual(stopped["status"], "cancelled")
                        break
            self.assertTrue(identity)
            with self.assertRaisesRegex(ValueError, "审批已结束"):
                self.manager.resolve_command_confirmation(view["id"], identity, True)
        self.assertFalse(marker.exists())

    async def test_workspace_approval_never_grants_skill_mutations(self) -> None:
        """Protect runtime skills even when the conversation opens their parent as a workspace."""
        root = Path(self.temporary.name).resolve()
        skills = root / 'skills'
        skills.mkdir()
        skill = skills / 'SKILL.md'
        skill.write_text('original', encoding='utf-8')
        source = root / 'ordinary.md'
        source.write_text('work', encoding='utf-8')
        approval = AsyncMock()
        broker = WorkspaceFiles(self.storage, root, approval, lambda _text: None, skill_roots=(skills,))
        for operation in (
            {'action': 'write', 'path': str(skill), 'text': 'replacement'},
            {'action': 'delete', 'path': str(skill)},
            {'action': 'move', 'path': str(source), 'destination': str(skills / 'new.md')},
            {'action': 'move', 'path': str(skill), 'destination': str(root / 'moved.md')},
        ):
            with self.assertRaisesRegex(ValueError, '技能目录只读'):
                await broker.execute(operations=[operation])
        result = json.loads(await broker.execute(operations=[{'action': 'read', 'path': str(skill)}]))
        self.assertEqual(result['results'][0]['text'], 'original')
        approval.assert_not_awaited()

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
    async def test_workspace_retries_premature_refusal_and_approves_pwsh_once(self) -> None:
        """Open the approval in a remote admin turn and verify ordinary Python cannot write outside."""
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
                self.assertIn("发起外部命令审批", messages[-1]["content"])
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
        self.assertEqual(seen, 1)
        self.assertEqual(output.read_text(encoding="utf-8").strip(), "approved")
        self.assertFalse(outside.exists())

    async def test_python_export_can_approve_one_binary_write_remotely(self) -> None:
        """The Python helper publishes an exact file without granting delete or directory access."""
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
            f"write_external('ready.docx', {str(target)!r})\n"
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
                yield {"choices": [{"delta": {"content": "完成"}, "finish_reason": "stop"}]}

        with patch.object(Provider, "stream", stream):
            view = self.manager.create(RunInput(conversation_id=self.conversation["id"], text="导出文件"), self.settings, "model-secret")
            async with asyncio.timeout(10):
                async for event in self.manager.events(view["id"]):
                    data = json.loads(event.removeprefix("data: "))
                    if approval := data.get("workspace_approval"):
                        self.assertTrue(approval["python_export"])
                        self.assertEqual(approval["targets"], [{"path": str(target), "operation": "write", "directory": str(parent)}])
                        self.assertEqual(target.read_bytes(), b"previous")
                        with self.assertRaisesRegex(ValueError, "一次性"):
                            self.manager.resolve_workspace_confirmation(view["id"], data["execution_id"], WorkspaceDecision(mode="remember", selected=[0]), remote=True)
                        self.manager.resolve_workspace_confirmation(view["id"], data["execution_id"], WorkspaceDecision(mode="task", selected=[0]), remote=True)
        self.assertEqual(target.read_bytes(), b"PK\x00approved")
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
                self.assertIn('"completed"', events[-1])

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
