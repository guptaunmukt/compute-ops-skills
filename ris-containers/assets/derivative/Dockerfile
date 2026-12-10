# Adapt in a disposable reviewed context: supply one nonempty file payload/probe.py
# (e.g. the CPU smoke asset). No payload is bundled; missing input must fail.
# Caller selects an already suitable base with Python 3, /bin/sh and any required
# runtime (CUDA/PyTorch for GPU). No dependencies are installed or upgraded here.
# BASE_IMAGE must be repository[:tag]@sha256:<64 lowercase hex digits>, no default.
# Validate it BEFORE an authorized build too: FROM resolves before the RUN guard.
# Runtime: pass --output <new file in an existing mounted writable directory>.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG BASE_IMAGE
RUN python3 -c 'import re,sys; sys.exit(0 if re.fullmatch(r"[^\s@]+@sha256:[0-9a-f]{64}", sys.argv[1]) else "BASE_IMAGE must be pinned with @sha256:<64 lowercase hex digits>")' "${BASE_IMAGE}"
COPY ["payload/probe.py", "/opt/ris-payload/probe.py"]
RUN test -f /opt/ris-payload/probe.py && test -s /opt/ris-payload/probe.py
ENTRYPOINT ["python3", "-B", "/opt/ris-payload/probe.py"]
CMD []
