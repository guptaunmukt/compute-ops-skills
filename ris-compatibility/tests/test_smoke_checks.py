"""Real CPU processes and mocked CUDA boundaries; no native GPU qualification."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest


ASSETS = Path(__file__).resolve().parents[1] / "assets"


@pytest.fixture
def fake_torch(monkeypatch):
    events = []
    device = SimpleNamespace(type="cuda", index=2)
    values = MagicMock(name="cuda_values")
    values.device = device
    product = values.__mul__.return_value
    product.device = device
    scalar = Mock(name="cuda_scalar", device=device)
    scalar.item.side_effect = lambda: events.append("item") or 30.0
    module = SimpleNamespace(
        __version__="fake-torch-test-only",
        version=SimpleNamespace(cuda="fake-cuda-build"),
        float32="fake-float32",
        tensor=Mock(return_value=values),
        sum=Mock(return_value=scalar),
        cuda=SimpleNamespace(
            is_available=Mock(return_value=True),
            current_device=Mock(return_value=2),
            get_device_name=Mock(return_value="fake-device-test-only"),
            get_device_capability=Mock(return_value=(8, 0)),
            synchronize=Mock(side_effect=lambda index: events.append("synchronize")),
        ),
        events=events,
    )
    monkeypatch.setitem(sys.modules, "torch", module)
    return module


def run_smoke(kind, args, monkeypatch, capsys, script=None):
    script = script or ASSETS / f"{kind}-smoke.py"
    assert script.is_file(), f"missing shipped smoke asset: {script}"
    if kind == "cpu":
        return subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(script), *map(str, args)],
            capture_output=True, text=True, timeout=10, check=False,
        )
    monkeypatch.setattr(sys, "argv", [str(script), *map(str, args)])
    with pytest.raises(SystemExit) as stopped:
        runpy.run_path(str(script), run_name="__main__")
    captured = capsys.readouterr()
    return SimpleNamespace(
        returncode=stopped.value.code, stdout=captured.out, stderr=captured.err,
    )


def read_evidence(process, output):
    def reject_non_json_number(value):
        pytest.fail(f"non-standard JSON number: {value}")

    assert len(process.stdout.splitlines()) == 1
    assert len(process.stdout) < 2048
    assert output.read_text() == process.stdout
    return json.loads(process.stdout, parse_constant=reject_non_json_number)


def test_cpu_real_process_checks_bounded_sum(tmp_path, monkeypatch, capsys):
    output = tmp_path / "result with spaces.json"
    process = run_smoke("cpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 0, process.stderr
    assert process.stderr == ""
    report = read_evidence(process, output)
    assert report["check"] == "cpu-arithmetic"
    assert report["scope"] == "compute-only"
    assert report["status"] == "pass"
    assert report["result"] == report["expected"] == 358438400
    assert report["terms"] == 1024
    assert report["python_version"]


def test_cpu_explicit_failure_propagates_and_leaves_failure_evidence(
    tmp_path, monkeypatch, capsys,
):
    output = tmp_path / "intentional-failure.json"
    process = run_smoke("cpu", ["--output", output, "--fail"], monkeypatch, capsys)
    assert process.returncode == 1
    report = read_evidence(process, output)
    assert report["status"] == "fail"
    assert "intentional" in report["error"].lower()


@pytest.mark.parametrize("kind", ["cpu", "gpu"])
@pytest.mark.parametrize("args", [[], ["--output"], ["--unknown"]])
def test_invalid_cli_does_not_run_work_or_write(
    kind, args, tmp_path, monkeypatch, capsys, fake_torch,
):
    monkeypatch.chdir(tmp_path)
    process = run_smoke(kind, args, monkeypatch, capsys)
    assert process.returncode == 2
    assert "usage:" in process.stderr
    assert process.stdout == ""
    assert list(tmp_path.iterdir()) == []
    fake_torch.tensor.assert_not_called()


@pytest.mark.parametrize("kind", ["cpu", "gpu"])
def test_arbitrary_code_input_is_not_an_interface(
    kind, tmp_path, monkeypatch, capsys, fake_torch,
):
    output = tmp_path / "must-not-exist.json"
    marker = tmp_path / "must-not-execute"
    expression = f"__import__('pathlib').Path({str(marker)!r}).touch()"
    process = run_smoke(
        kind, ["--output", output, "--expression", expression], monkeypatch, capsys,
    )
    assert process.returncode == 2
    assert "unrecognized arguments" in process.stderr
    assert not output.exists()
    assert not marker.exists()
    fake_torch.tensor.assert_not_called()


@pytest.mark.parametrize("kind", ["cpu", "gpu"])
@pytest.mark.parametrize("collision", ["file", "directory", "symlink", "dangling"])
def test_output_collision_preserves_existing_objects(
    kind, collision, tmp_path, monkeypatch, capsys, fake_torch,
):
    output = tmp_path / "occupied"
    target = tmp_path / "target"
    if collision == "file":
        output.write_text("original bytes\n")
    elif collision == "directory":
        output.mkdir()
        (output / "keep").write_text("original bytes\n")
    else:
        if collision == "symlink":
            target.write_text("original bytes\n")
        output.symlink_to(target)
    args = ["--output", output] + (["--fail"] if kind == "cpu" else [])
    process = run_smoke(kind, args, monkeypatch, capsys)
    assert process.returncode == 2
    assert "output" in process.stderr.lower()
    assert process.stdout == ""
    if collision == "file":
        assert output.read_text() == "original bytes\n"
    elif collision == "directory":
        assert [path.name for path in output.iterdir()] == ["keep"]
        assert (output / "keep").read_text() == "original bytes\n"
    else:
        assert output.is_symlink()
        assert os.readlink(output) == str(target)
        if collision == "symlink":
            assert target.read_text() == "original bytes\n"
        else:
            assert not target.exists()
    fake_torch.tensor.assert_not_called()
    fake_torch.cuda.is_available.assert_not_called()


@pytest.mark.parametrize("kind", ["cpu", "gpu"])
@pytest.mark.parametrize("parent_type", ["missing", "file"])
def test_output_parent_must_already_be_a_directory(
    kind, parent_type, tmp_path, monkeypatch, capsys, fake_torch,
):
    parent = tmp_path / "parent"
    if parent_type == "file":
        parent.write_text("keep\n")
    process = run_smoke(kind, ["--output", parent / "report.json"], monkeypatch, capsys)
    assert process.returncode == 2
    assert "output" in process.stderr.lower()
    assert process.stdout == ""
    if parent_type == "file":
        assert parent.read_text() == "keep\n"
    else:
        assert not parent.exists()
    fake_torch.tensor.assert_not_called()


def test_gpu_explicit_cuda_arithmetic_metadata_and_synchronization(
    tmp_path, monkeypatch, capsys, fake_torch,
):
    output = tmp_path / "gpu.json"
    process = run_smoke("gpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 0, process.stderr
    assert process.stderr == ""
    report = read_evidence(process, output)
    assert report["status"] == "pass"
    assert report["check"] == "gpu-arithmetic"
    assert report["scope"] == "cuda-compute-only"
    assert report["result"] == report["expected"] == 30.0
    assert report["device"] == "cuda:2"
    assert report["device_name"] == "fake-device-test-only"
    assert report["device_capability"] == [8, 0]
    assert report["torch_version"] == "fake-torch-test-only"
    assert report["torch_cuda_build_version"] == "fake-cuda-build"
    fake_torch.tensor.assert_called_once_with(
        [1.0, 2.0, 3.0, 4.0], dtype=fake_torch.float32, device="cuda:2",
    )
    values = fake_torch.tensor.return_value
    values.__mul__.assert_called_once_with(values)
    fake_torch.sum.assert_called_once_with(values.__mul__.return_value)
    fake_torch.cuda.synchronize.assert_called_once_with(2)
    assert fake_torch.events == ["synchronize", "item"]


@pytest.mark.parametrize("problem", ["missing-torch", "unavailable", "non-cuda-build"])
def test_gpu_requires_torch_and_cuda(
    problem, tmp_path, monkeypatch, capsys, fake_torch,
):
    if problem == "missing-torch":
        monkeypatch.setitem(sys.modules, "torch", None)
    elif problem == "unavailable":
        fake_torch.cuda.is_available.return_value = False
    else:
        fake_torch.version.cuda = None
    output = tmp_path / "unavailable.json"
    process = run_smoke("gpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 1
    report = read_evidence(process, output)
    assert report["status"] == "fail"
    assert "torch" in report["error"].lower() or "cuda" in report["error"].lower()
    fake_torch.tensor.assert_not_called()


@pytest.mark.parametrize("value", [0.0, 29.0, 31.0, float("nan"), float("inf"), -float("inf")])
def test_gpu_rejects_wrong_or_nonfinite_result(
    value, tmp_path, monkeypatch, capsys, fake_torch,
):
    fake_torch.sum.return_value.item.side_effect = None
    fake_torch.sum.return_value.item.return_value = value
    output = tmp_path / "bad-result.json"
    process = run_smoke("gpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 1
    report = read_evidence(process, output)
    assert report["status"] == "fail"
    assert "result" in report["error"].lower()
    fake_torch.cuda.synchronize.assert_called_once_with(2)


@pytest.mark.parametrize("tensor", ["input", "result"])
@pytest.mark.parametrize("device_type,index", [("cpu", None), ("cuda", 0)])
def test_gpu_refuses_cpu_fallback_or_wrong_device(
    tensor, device_type, index, tmp_path, monkeypatch, capsys, fake_torch,
):
    value = fake_torch.tensor.return_value if tensor == "input" else fake_torch.sum.return_value
    value.device = SimpleNamespace(type=device_type, index=index)
    output = tmp_path / "wrong-device.json"
    process = run_smoke("gpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 1
    report = read_evidence(process, output)
    assert report["status"] == "fail"
    assert "device" in report["error"].lower()


@pytest.mark.parametrize("phase", ["allocation", "synchronize"])
def test_gpu_runtime_failure_cannot_report_pass(
    phase, tmp_path, monkeypatch, capsys, fake_torch,
):
    operation = fake_torch.tensor if phase == "allocation" else fake_torch.cuda.synchronize
    operation.side_effect = RuntimeError(f"synthetic {phase} failure")
    output = tmp_path / "runtime-failure.json"
    process = run_smoke("gpu", ["--output", output], monkeypatch, capsys)
    assert process.returncode == 1
    report = read_evidence(process, output)
    assert report["status"] == "fail"
    assert f"synthetic {phase} failure" in report["error"]
    fake_torch.sum.return_value.item.assert_not_called()


@pytest.mark.parametrize("kind", ["cpu", "gpu"])
def test_standalone_asset_relocates_without_private_dependencies(
    kind, tmp_path, monkeypatch, capsys, fake_torch,
):
    source = ASSETS / f"{kind}-smoke.py"
    assert source.is_file(), f"missing shipped smoke asset: {source}"
    relocated = tmp_path / "probe.py"
    shutil.copyfile(source, relocated)
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "relocated.json"
    process = run_smoke(kind, ["--output", output], monkeypatch, capsys, script=relocated)
    assert process.returncode == 0, process.stderr
    assert read_evidence(process, output)["status"] == "pass"
