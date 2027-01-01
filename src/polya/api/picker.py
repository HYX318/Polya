"""Open the platform's native file or directory dialog on explicit request."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from polya.core.errors import Problem


def choose_workspace_path(kind):
    titles = {
        "file": "选择 TeX 文件",
        "folder": "选择论文文件夹",
        "research-parent": "选择新课题的上级目录",
        "research-folder": "选择研究工作目录",
    }
    if kind not in titles:
        raise Problem(422, "请选择 TeX 文件或文件夹。")
    file_mode = kind == "file"
    title = titles[kind]
    if sys.platform == "darwin":
        script = """ObjC.import("AppKit");
function run(args) {
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    app.activateIgnoringOtherApps(true);
    const panel = $.NSOpenPanel.openPanel;
    const files = args[0] === "file";
    panel.canChooseFiles = files;
    panel.canChooseDirectories = !files;
    panel.canCreateDirectories = args[0] === "research-folder" || args[0] === "research-parent";
    if (panel.canCreateDirectories) panel.showsHiddenFiles = true;
    if (files) panel.allowedFileTypes = ["tex"];
    panel.allowsMultipleSelection = false;
    panel.message = args[1];
    panel.prompt = "选择";
    return panel.runModal === $.NSModalResponseOK ? ObjC.unwrap(panel.URL.path) : "";
}"""
        command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, kind, title]
    elif shutil.which("zenity"):
        option = "--file-filter=TeX | *.[tT][eE][xX]" if file_mode else "--directory"
        command = ["zenity", "--file-selection", option, "--title", title]
    elif shutil.which("kdialog"):
        command = [
            "kdialog",
            "--title",
            title,
            "--getopenfilename" if file_mode else "--getexistingdirectory",
            str(Path.home()),
        ]
        if file_mode:
            command.append("TeX (*.[tT][eE][xX])")
    else:
        raise Problem(503, "当前桌面没有可用的选择器，请使用路径打开。")
    try:
        result = subprocess.run(command, capture_output=True)
    except OSError as exc:
        raise Problem(503, "无法打开系统选择器，请使用路径打开。") from exc
    if result.returncode:
        if sys.platform != "darwin" and result.returncode == 1 and not result.stderr.strip():
            return None
        raise Problem(503, "系统选择器未能打开，请重试或使用路径打开。")
    return os.fsdecode(result.stdout.removesuffix(b"\n")) or None
