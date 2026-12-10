#!/bin/bash
# New-project payload, not a replacement for maintained project launchers.
# Within an approved Slurm allocation: bash this-file -- command [args...]
# Caller scheduler options own account, partition and ALL resources; no submit/retry.
# Required absolute paths: RIS_WORK_DIR (existing input), RIS_OUTPUT_DIR (NEW leaf
# under existing parent), RIS_APPTAINER (executable), RIS_IMAGE (reviewed local SIF).
# RIS_GPU=0 (default) or 1 (--nv); existing TMPDIR (default /tmp) hosts private scratch.
# Results stay in RIS_OUTPUT_DIR: stdout.log, stderr.log, exit-code. Failure retains
# scratch with its path/reason in stderr.log; success removes only owned scratch.
set -euo pipefail
umask 077

die() { printf 'payload: %s\n' "$*" >&2; exit 2; }
safe_path() {
    case "$1" in /*) ;; *) die 'paths must be absolute';; esac
    case "$1" in *:*|*,*|*$'\n'*|*$'\r'*) die 'unsafe path delimiter';; esac
}
directory() {
    safe_path "$1"
    [[ -d "$1" ]] || die "directory must already exist: $1"
    (cd -P -- "$1" && pwd -P)
}

[[ ${SLURM_JOB_ID-} =~ ^[1-9][0-9]*$ ]] || die 'requires an approved Slurm allocation (SLURM_JOB_ID)'
[[ $# -ge 2 && $1 == -- && -n $2 && $2 != -* ]] || die 'usage: payload -- command [args...]'
shift
work=$(directory "${RIS_WORK_DIR-}")
safe_path "$work"
safe_path "${RIS_OUTPUT_DIR-}"
leaf=${RIS_OUTPUT_DIR##*/}
case "$leaf" in ''|.|..) die 'RIS_OUTPUT_DIR must name a new leaf';; esac
parent=${RIS_OUTPUT_DIR%/*}
parent=$(directory "${parent:-/}")
output="${parent%/}/$leaf"
safe_path "$output"
case "$output/" in "${work%/}/"*) die 'input/output overlap';; esac
case "$work/" in "$output/"*) die 'input/output overlap';; esac
[[ ! -e "$output" && ! -L "$output" ]] || die 'RIS_OUTPUT_DIR already exists (including symlink)'
safe_path "${RIS_APPTAINER-}"
[[ -f "$RIS_APPTAINER" && -x "$RIS_APPTAINER" ]] || die 'RIS_APPTAINER must be an executable file'
safe_path "${RIS_IMAGE-}"
[[ -f "$RIS_IMAGE" && -r "$RIS_IMAGE" ]] || die 'RIS_IMAGE must be an existing readable SIF file'
case "${RIS_GPU-0}" in 0|1) ;; *) die 'RIS_GPU must be 0 or 1';; esac
base=$(directory "${TMPDIR-/tmp}")
safe_path "$base"
case "$base/" in "${work%/}/"*|"$output/"*) die 'scratch parent overlaps input/output';; esac

mkdir -m 700 -- "$output" || die 'cannot exclusively create RIS_OUTPUT_DIR'
scratch=
finish() {
    rc=$?
    trap - EXIT
    if ! printf '%s\n' "$rc" > "$output/exit-code"; then
        printf 'payload: cannot write exit-code; results retained at %s\n' "$output" >&2
        [[ $rc -ne 0 ]] || rc=1
    fi
    if [[ -n "$scratch" && $rc -eq 0 ]]; then
        if [[ ! -d "$scratch" || -L "$scratch" || ! -O "$scratch" ]] || ! rm -rf -- "$scratch"; then
            printf 'payload: scratch cleanup failed\n' >&2
            rc=1
            printf '1\n' > "$output/exit-code" || printf 'payload: cannot update exit-code\n' >&2
        fi
    fi
    if [[ -n "$scratch" && $rc -ne 0 ]]; then
        printf 'payload: retaining remaining scratch at %s (exit %s); inspect before manual removal\n' "$scratch" "$rc" >&2
    fi
    exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
exec > "$output/stdout.log" 2> "$output/stderr.log"
scratch=$(mktemp -d "${base%/}/ris-job.XXXXXXXX") || die 'cannot allocate private scratch'
mkdir -m 700 -- "$scratch/home" "$scratch/tmp" "$scratch/cache"
runtime=("$RIS_APPTAINER" exec --cleanenv --containall --no-eval
    --no-mount hostfs,bind-paths,cwd --home "$scratch/home:$scratch/home")
[[ ${RIS_GPU-0} == 0 ]] || runtime+=(--nv)
runtime+=(--bind "$work:$work:ro" --bind "$output:$output:rw"
          --bind "$scratch:$scratch:rw" --pwd "$work" -- "$RIS_IMAGE" "$@")
# env -i also strips inherited APPTAINER*/SINGULARITY* options and env injection.
# Retain allocation device visibility, never expand the approved GPU selection.
runtime_env=(PATH=/usr/bin:/bin "HOME=$scratch/home" "TMPDIR=$scratch/tmp"
    "APPTAINER_CACHEDIR=$scratch/cache" "APPTAINER_TMPDIR=$scratch/tmp"
    "APPTAINERENV_TMPDIR=$scratch/tmp"
    "APPTAINERENV_RIS_WORK_DIR=$work" "APPTAINERENV_RIS_OUTPUT_DIR=$output")
for key in CUDA_VISIBLE_DEVICES NVIDIA_VISIBLE_DEVICES; do
    if [[ ${!key+x} ]]; then
        runtime_env+=("$key=${!key}" "APPTAINERENV_$key=${!key}")
    fi
done
cd -- "$work"
env -i "${runtime_env[@]}" "${runtime[@]}"
