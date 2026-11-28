# Per-task lock shared by an array task and the pack runner (common/, identical in every lab pipeline).
# Source it, then:
#   task_lock <lock dir> <item> || { echo "being processed by another live job"; exit 0; }
# The lock is the directory <lock dir>/<item> with the owner's job id in <lock dir>/<item>/owner. The owner is
# LOCK_OWNER when set (a slot of a pack job sets it to the pack job id), otherwise the task's own job id, which a
# requeued task keeps, so a requeued task takes its own lock back. A lock whose owner is no longer queued or running is
# taken over. An empty owner file means another task is creating the lock this instant: treated as busy.
task_lock(){
  local d="$1/$2" me="${LOCK_OWNER:-${SLURM_JOB_ID:-$$}}" o
  mkdir -p "$1"
  if ! mkdir "$d" 2>/dev/null; then
    o=$(cat "$d/owner" 2>/dev/null || true)
    [ -z "$o" ] && return 1
    if [ "$o" != "$me" ] && job_alive "$o"; then return 1; fi
  fi
  echo "$me" > "$d/owner"
  TASK_LOCK_DIR=$d
}
# task_unlock: drop the lock taken by task_lock in this shell (a lock left behind is harmless: its owner ends).
task_unlock(){ [ -n "${TASK_LOCK_DIR:-}" ] && rm -rf "$TASK_LOCK_DIR"; TASK_LOCK_DIR=; }
# job_alive <job id>: 0 if the job is queued or running. squeue prints the job's own id with %A; %i prints an array
# task as <array id>_<index>, so comparing %i with the id an array task stores judged every live array task dead and
# a pack took its row over (2026-11-09, ExampleStudy rows 1614-1619). If squeue fails for any reason other than an unknown
# job id, the job counts as alive: a lock is never taken over on a scheduler hiccup.
job_alive(){
  local out
  out=$(squeue -h -j "$1" -o '%A' 2>&1) || { grep -qi "invalid job id" <<< "$out" && return 1; return 0; }
  grep -qx "$1" <<< "$out"
}
