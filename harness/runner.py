"""Run only a copy of the chosen source file in a disposable Docker container."""

from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

from .errors import ThorError
from .workspace import Workspace

IMAGE = "python:3.12-slim"


@dataclass(frozen=True)
class RunResult:
    output: str
    exit_code: int
    timed_out: bool = False


def run_program(workspace: Workspace, arguments: list[str], timeout: int = 20) -> RunResult:
    source = workspace.read()
    if source is None:
        raise ThorError("No source file exists yet. Generate it with chat first.")
    docker = shutil.which("docker")
    if docker is None:
        raise ThorError("Docker is required to run generated code. Install and start Docker Desktop.")
    name = f"thor-{uuid.uuid4().hex}"
    with tempfile.TemporaryDirectory(prefix="thor-run-") as folder:
        if "," in folder:
            raise ThorError("Docker staging directory cannot contain a comma. Choose another TEMP directory.")
        Path(folder).chmod(0o755)
        staged = Path(folder, workspace.filename)
        staged.write_bytes(source)
        staged.chmod(0o644)
        command = [
            docker, "run", "--rm", "--pull=never", "--name", name,
            "--network=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--user=65534:65534",
            "--memory=256m", "--cpus=1", "--pids-limit=64",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=16m,mode=1777",
            "--mount", f"type=bind,source={folder},target=/workspace,readonly",
            "--workdir=/workspace", IMAGE,
            "python", "-I", "-B", f"/workspace/{workspace.filename}", *arguments,
        ]
        # Only the chosen source is staged. No host environment variables or other
        # workspace files (including .env files) are passed into the container.
        try:
            with tempfile.TemporaryFile() as log:
                timed_out = False
                try:
                    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False)
                    exit_code = result.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    exit_code = 124
                finally:
                    # Killing the Docker client alone does not stop its container.
                    subprocess.run([docker, "rm", "-f", name], capture_output=True, timeout=10, check=False)
                log.seek(0)
                raw = log.read(64 * 1024 + 1)
                output = raw[:64 * 1024].decode("utf-8", errors="replace")
                if len(raw) > 64 * 1024:
                    output += "\n[Output truncated at 64 KiB]\n"
                return RunResult(output, exit_code, timed_out)
        except (OSError, subprocess.TimeoutExpired):
            raise ThorError("Docker could not run or clean up the container. Check Docker Desktop and remove any remaining thor container.") from None
