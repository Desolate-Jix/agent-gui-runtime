"""Real x86/x64 process identity queries and the native uninstall transaction."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from scripts.build_component_installer import CSC
from tests.test_component_installer import package, run


pytestmark = pytest.mark.skipif(os.name != "nt" or not CSC.is_file(), reason="Windows .NET compiler required")
FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


@pytest.fixture(scope="module")
def process_tools(tmp_path_factory):
    directory = tmp_path_factory.mktemp("installer-native-process")
    setup = package(directory)
    command = json.loads((setup.parent / "build-result.json").read_text(encoding="utf-8"))["command"]
    waiter = directory / "Waiter.cs"
    waiter.write_text('using System; class Waiter { static void Main() { Console.WriteLine(Environment.Is64BitProcess); Console.Out.Flush(); Console.ReadLine(); } }')
    probe = directory / "ProcessProbe.cs"
    probe.write_text('''using System;
using System.Diagnostics;
using System.Reflection;
using System.Web.Script.Serialization;
class ProcessProbe {
 static void Main(string[] args) {
  Console.OutputEncoding=new System.Text.UTF8Encoding(false);
  Console.SetError(new System.IO.StreamWriter(Console.OpenStandardError(),new System.Text.UTF8Encoding(false)){AutoFlush=true});
  var flags=BindingFlags.NonPublic|BindingFlags.Static|BindingFlags.Instance;
  var type=Assembly.LoadFile(args[0]).GetType("ComponentInstaller");
  int pid=int.Parse(args[1]);
  try {
   if(args[2]=="query") {
    var nativeType=type.GetNestedType("NativeProcess",BindingFlags.NonPublic);
    var native=nativeType.GetMethod("Open",flags).Invoke(null,new object[]{pid});
    try {
     string image=(string)nativeType.GetMethod("Image",flags).Invoke(native,null);
     long ticks=(long)nativeType.GetProperty("StartTicks",flags).GetValue(native,null);
     Console.WriteLine(new JavaScriptSerializer().Serialize(new {image=image,ticks=ticks,
      expected_ticks=Process.GetProcessById(pid).StartTime.ToUniversalTime().Ticks,observer64=Environment.Is64BitProcess}));
    } finally {((IDisposable)native).Dispose();}
   } else {
    var wait=type.GetMethod("WaitOriginalProcess",flags);
    var code=wait.Invoke(null,new object[]{pid,long.Parse(args[3]),args[4],uint.Parse(args[5])});
    Console.WriteLine(new JavaScriptSerializer().Serialize(new {code=code}));
   }
  } catch(TargetInvocationException error) {
   Console.Error.WriteLine(error.InnerException.ToString());Environment.ExitCode=1;
  }
 }
}''', encoding="utf-8")
    tools = {"directory": directory}
    for architecture in ("x86", "x64"):
        variant = directory / ("Installer-" + architecture + ".exe")
        compile_command = ["/platform:" + architecture if arg.startswith("/platform:") else
                           "/out:" + str(variant) if arg.startswith("/out:") else arg for arg in command]
        compiled = subprocess.run(compile_command, capture_output=True, timeout=30, creationflags=FLAGS)
        assert compiled.returncode == 0, compiled.stdout + compiled.stderr
        for source, name in ((waiter, "waiter"), (probe, "probe")):
            executable = directory / (name + "-" + architecture + ".exe")
            compiled = subprocess.run([str(CSC), "/nologo", "/target:exe", "/platform:" + architecture,
                "/reference:System.Web.Extensions.dll", "/out:" + str(executable), str(source)],
                capture_output=True, timeout=30, creationflags=FLAGS)
            assert compiled.returncode == 0, compiled.stdout + compiled.stderr
            tools[name + "-" + architecture] = executable
        tools["installer-" + architecture] = variant
    return tools


def start_waiter(path):
    process = subprocess.Popen([str(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, creationflags=FLAGS)
    assert process.stdout.readline().strip() in {"True", "False"}
    return process


def stop_waiter(process):
    process.stdin.close()
    process.wait(timeout=10)


def invoke(tools, reader, process, mode="query", *arguments):
    return subprocess.run([str(tools["probe-" + reader]), str(tools["installer-" + reader]),
        str(process.pid), mode, *map(str, arguments)], capture_output=True, text=True,
        encoding="utf-8", timeout=10, creationflags=FLAGS)


@pytest.mark.parametrize("reader,target", [("x86", "x64"), ("x64", "x86")])
def test_kernel_image_query_crosses_bitness_without_module_enumeration(process_tools, reader, target):
    process = start_waiter(process_tools["waiter-" + target])
    try:
        result = invoke(process_tools, reader, process)
        assert result.returncode == 0, result.stderr
        identity = json.loads(result.stdout)
        assert Path(identity["image"]) == process_tools["waiter-" + target]
        assert identity["ticks"] == identity["expected_ticks"]
        assert identity["observer64"] is (reader == "x64")
    finally:
        stop_waiter(process)


@pytest.mark.parametrize("architecture", ["x86", "x64"])
def test_native_uninstall_cleans_worker_for_both_installer_architectures(process_tools, tmp_path, architecture):
    setup = process_tools["installer-" + architecture]
    target = tmp_path / "check"
    assert run(setup, "--check-install", target).returncode == 0
    result = run(setup, "--check-uninstall", target)
    assert result.returncode == 0, result.stdout + result.stderr
    evidence = json.loads(result.stdout)
    assert evidence["worker_cleanup_complete"] is True
    assert not Path(evidence["worker_path"]).exists()
    assert not (target / "AgentLearningWorkbenchPreview").exists()


def test_wrong_identity_and_live_timeout_do_not_wait_an_unrelated_process(process_tools):
    process = start_waiter(process_tools["waiter-x64"])
    try:
        identity = json.loads(invoke(process_tools, "x86", process).stdout)
        for ticks, image, reason in [
            (identity["ticks"] + 1, identity["image"], "identity changed"),
            (identity["ticks"], identity["image"] + ".foreign", "identity changed"),
            (identity["ticks"], identity["image"], "bounded wait")]:
            result = invoke(process_tools, "x86", process, "wait", ticks, image, 50)
            assert result.returncode != 0 and reason in result.stderr
            assert process.poll() is None
        ticks, image = identity["ticks"], identity["image"]
    finally:
        stop_waiter(process)
    # The retained original process object is already terminated. No module
    # image read or live-PID assumption is needed to observe its final state.
    result = invoke(process_tools, "x86", process, "wait", ticks, image, 50)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["code"] in (None, 0)


def test_x86_installer_detects_x64_process_inside_root_and_ignores_neighbor(process_tools, tmp_path):
    import shutil
    setup = process_tools["installer-x86"]
    target = tmp_path / "check"
    assert run(setup, "--check-install", target).returncode == 0
    root = target / "AgentLearningWorkbenchPreview"
    image = root / "fixture-waiter.exe"
    shutil.copyfile(process_tools["waiter-x64"], image)
    process = start_waiter(image)
    original = (root / ".component-install.json").read_bytes()
    try:
        for command in ("--check-install", "--check-uninstall"):
            result = run(setup, command, target)
            assert result.returncode != 0 and "Component is running" in result.stderr
            assert (root / ".component-install.json").read_bytes() == original
            assert process.poll() is None
    finally:
        stop_waiter(process)
    neighbor = root.with_name(root.name + "-neighbor")
    neighbor.mkdir()
    adjacent = neighbor / "fixture-waiter.exe"
    shutil.copyfile(process_tools["waiter-x64"], adjacent)
    process = start_waiter(adjacent)
    try:
        result = run(setup, "--check-install", target)
        assert result.returncode == 0, result.stderr
        assert process.poll() is None
    finally:
        stop_waiter(process)
