"""用 Swift 实际编解码手机票据和 Mac 报告，检查新旧协议的身份、复拍与批次统计。"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Tools"))
import common
import ticket_protocol
import workflow


def verify():
    with tempfile.TemporaryDirectory(prefix="LoopLab Protocol ") as folder:
        work = Path(folder).resolve()
        binary = work / "ProtocolChecks"
        compiler = ["xcrun", "--sdk", "macosx", "swiftc"] if sys.platform == "darwin" else ["swiftc"]
        subprocess.run([*compiler, "-swift-version", "5", "-warnings-as-errors", "-parse-as-library",
                        "-module-cache-path", work / "Modules", ROOT / "Shared/Wire.swift",
                        ROOT / "Tests/ProtocolChecks.swift", "-o", binary], cwd=work, check=True, timeout=120)

        def exchange(payload):
            return json.loads(subprocess.check_output([binary], cwd=work, timeout=20,
                                                      input=json.dumps(payload, ensure_ascii=False).encode()))

        uid, build, send = (common.identifier() for _ in range(3))
        old = dict(identifier="llobjc." + "a" * 20, site="1234567890abcdef",
                   label="价格", rect=[0, 0, 1, 1], role="UIKit · 重复实例")
        ticket = dict(id=uid, note="价格改成蓝色", kind="fix", created=1, sent=True,
                      screen="商品", context="", installID=common.identifier(), rect=old["rect"], elements=[old])
        report = dict(id=uid, state="waiting", message="待复拍", sendID=send, rounds=[
            dict(number=1, request=ticket["note"], reply="已改", result="fixed", installID=build, sendID=send)])
        # 旧版决定不含安装号，只做解码兼容性对照，不能用于结束等待。
        legacy = dict(id=uid, number=1, action="accept", comment="")
        assert workflow.valid_ticket(ticket, uid) and ticket_protocol.needs_reselection(ticket)
        assert ticket_protocol.creation(old)
        reply = exchange(dict(ticket=ticket, report=report, decision=legacy))
        # unknown 是 Swift 界面遇到不认识的字符串时的本地占位值，不允许进入协议集合。
        for group in ("states", "busy", "terminal", "reviewable"):
            assert set(reply["stages"][group]) == getattr(ticket_protocol, group.upper()), group
        assert reply["report"] == report and workflow.valid_ticket(reply["ticket"], uid)
        elements = reply["ticket"]["elements"]
        assert elements[0] == old
        assert [(ticket_protocol.creation(e), ticket_protocol.ambiguous(e)) for e in elements] == [
            (True, True), (True, False), (False, True), (False, False), (False, False)]
        decision = reply["decision"]
        assert decision == dict(legacy, action="abandon", installID=build)
        ticket_protocol.abandon(reply, decision["number"], decision["installID"])
        assert reply["report"]["state"] == "unverified"
        try:
            workflow.decide(reply, "accept", 1)
        except common.Problem:
            pass
        else:
            raise AssertionError("未验证的修改不能标记为已接受")
        # 将 Python 更新后的实际报告交还 Swift，确保不会显示虚构的复拍图或验收数。
        checked = exchange(reply)
        assert checked["report"]["state"] == "unverified" and checked["ticket"] == reply["ticket"]
        assert checked["decision"] == decision
        print("Swift ↔ Python 票据互通通过。状态集合与新旧身份一致，结束复拍后计入未验证，已接受数为零。")


if __name__ == "__main__":
    verify()
