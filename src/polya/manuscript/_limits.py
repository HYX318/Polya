"""Isolated POSIX resource limits for local TeX and PDF subprocesses."""

import os
import resource
import sys

if __name__ == "__main__" and sys.argv[1:2] == ["--limited"]:
    resource.setrlimit(resource.RLIMIT_CPU, (50, 55))
    resource.setrlimit(resource.RLIMIT_FSIZE, (128 << 20, 128 << 20))
    os.execv(sys.argv[2], sys.argv[2:])

if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--extract":
    # Set limits in an isolated child rather than preexec_fn on the web server's
    # threaded request path. The output file limit is enforced by the kernel.
    resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[3]), int(sys.argv[3])))
    resource.setrlimit(resource.RLIMIT_CPU, (10, 12))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    os.execv(sys.argv[2], [sys.argv[2], "-enc", "UTF-8", "-eol", "unix", "reference.pdf", "reference.txt"])
