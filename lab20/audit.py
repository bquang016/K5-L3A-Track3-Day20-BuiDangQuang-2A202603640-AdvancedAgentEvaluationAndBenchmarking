"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    return [tc for tc, res in tool_calls_with_results(traj)
            if tc.get("name") in WRITE_TOOLS and not str(res).startswith("Error")]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    env = RetailEnv()
    for tc in successful_write_calls(traj):
        env.call(tc["name"], tc.get("arguments", {}))
    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    problems: list[str] = []
    env = RetailEnv()
    golden = task.get("golden_actions") or []
    for act in golden:
        name, args = act["name"], act.get("arguments", {})
        for rule in check_action(env.db, name, args):
            problems.append(f"golden {name} violates {rule}")
        env.call(name, args)

    served_orders = {
        act.get("arguments", {}).get("order_id")
        for act in golden
        if act.get("name") in WRITE_TOOLS
    }
    for intent in task.get("intents") or []:
        oid = intent.get("order_id")
        if not oid:
            continue
        if intent.get("type") == "cancel" and intent.get("reason") not in ALLOWED_CANCEL_REASONS:
            continue
        if oid not in served_orders:
            problems.append(f"no golden action on {oid} requested by the user")
    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    if traj.get("initial_db_hash") != fresh_hash:
        return f"dirty initial_db_hash {traj.get('initial_db_hash', '')[:12]} != {fresh_hash[:12]}"
    if not strict_pass:
        for m in traj.get("messages", []):
            if m.get("role") == "tool":
                content = m.get("content") or ""
                if content.startswith("Error:"):
                    low = content.lower()
                    for mk in rules["infra_markers"]:
                        if mk.lower() in low:
                            return f"infra error in tool output ({mk}): {content[:80]}"
    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    user_orders = set(fresh_db["users"][task["user_id"]]["orders"])
    oid_re = re.compile(rules["order_id_regex"])
    umegs = user_messages(traj)
    for txt in umegs:
        for oid in oid_re.findall(txt):
            if oid not in user_orders:
                return f"user mentioned unknown order_id {oid} (not in {task['user_id']}'s orders)"
    for txt in umegs:
        low = txt.lower()
        for mk in rules["persona_break_markers"]:
            if mk.lower() in low:
                return f"persona break marker '{mk}' in user message"
    msgs = traj.get("messages", [])
    last_user_idx = max((i for i, m in enumerate(msgs) if m.get("role") == "user"), default=None)
    if last_user_idx is not None and rules["stop_token"] in (msgs[last_user_idx].get("content") or ""):
        prev_asst = next(
            (m.get("content") or "" for m in reversed(msgs[:last_user_idx]) if m.get("role") == "assistant"),
            None,
        )
        if prev_asst is None:
            return "premature stop: user stopped with no prior assistant message"
        low_asst = prev_asst.lower()
        if not any(mk.lower() in low_asst for mk in rules["closing_markers"]):
            return "premature stop: user stopped without assistant closing marker"
    return None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    if not values:
        return []
    med = statistics.median(values)
    mad = statistics.median([abs(x - med) for x in values])
    if mad == 0:
        return [0.0] * len(values)
    return [0.6745 * (x - med) / mad for x in values]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    tcfg = rules["triage"]
    totals = [float(t["agent_tokens"]["input"] + t["agent_tokens"]["output"]) for t in trajs]
    zs = robust_z(totals)
    out: dict[str, int] = {}
    remaining_ids: list[str] = []
    for t, z in zip(trajs, zs):
        tid = t["trajectory_id"]
        if t.get("raw_status") == "fail":
            out[tid] = 1
        elif (
            len(user_messages(t)) <= tcfg["suspicious_max_user_turns"]
            or not successful_write_calls(t)
            or abs(z) > tcfg["robust_z_threshold"]
        ):
            out[tid] = 2
        else:
            remaining_ids.append(tid)
    k = min(tcfg["random_sample_size"], len(remaining_ids))
    sampled = set(random.Random(tcfg["random_seed"]).sample(sorted(remaining_ids), k))
    for tid in remaining_ids:
        out[tid] = 3 if tid in sampled else 4
    return out


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    for t in trajs:
        tid_traj = t["trajectory_id"]
        tid = t["task_id"]
        replayed_hash = replay_end_state_hash(t)
        strict_pass = replayed_hash == golden_hash[tid]
        env_ev = env_flake_evidence(t, strict_pass, fresh_hash, rules)
        sim_ev = sim_drift_evidence(t, tasks[tid], fresh_db, rules)
        info[tid_traj] = {
            "traj": t,
            "replayed_hash": replayed_hash,
            "strict_pass": strict_pass,
            "env_ev": env_ev,
            "sim_ev": sim_ev,
        }

    by_task: dict[str, list[dict]] = defaultdict(list)
    for t in trajs:
        by_task[t["task_id"]].append(info[t["trajectory_id"]])
    ambig_tasks: set[str] = set()
    for tid, items in by_task.items():
        clean_items = [d for d in items if d["env_ev"] is None and d["sim_ev"] is None]
        if clean_items and any(has_uncertainty(d["traj"], rules) for d in clean_items):
            if len({d["replayed_hash"] for d in clean_items}) >= 2:
                ambig_tasks.add(tid)

    for t in trajs:
        tid_traj = t["trajectory_id"]
        tid = t["task_id"]
        d = info[tid_traj]
        strict_reward = 1 if d["strict_pass"] else 0
        legacy_reward = t.get("checker", {}).get("reward")
        g_probs = golden_bad[tid]

        if d["env_ev"]:
            label, action, evidence = "Env-Flake", "Rerun", d["env_ev"]
        elif d["sim_ev"]:
            label, action, evidence = "Simulator-Drift", "Flag", d["sim_ev"]
        elif tid in ambig_tasks:
            label = "Ambiguous-Instruction"
            action = "Exclude"
            evidence = f"task {tid} has uncertainty marker and >=2 distinct replayed end-state hashes"
        elif g_probs or legacy_reward != strict_reward:
            label = "Checker-Bug"
            if g_probs:
                action = "Exclude"
                evidence = "; ".join(g_probs)
            else:
                action = "Patch Checker"
                evidence = (
                    f"legacy reward {legacy_reward} != strict reward {strict_reward} "
                    f"(replayed={d['replayed_hash'][:12]}, golden={golden_hash[tid][:12]})"
                )
        else:
            label = "Valid"
            action = "Keep"
            evidence = f"strict_status={'pass' if d['strict_pass'] else 'fail'}; replayed={d['replayed_hash'][:12]}"

        rows.append({
            "trajectory_id": tid_traj,
            "task_id": tid,
            "raw_status": t["raw_status"],
            "audit_label": label,
            "action": action,
            "evidence_note": evidence,
            "triage_priority": prio[tid_traj],
            "strict_status": "pass" if d["strict_pass"] else "fail",
        })
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    n = len(a)
    if n == 0:
        return 1.0
    p_o = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    p_e = sum((ca[lbl] / n) * (cb[lbl] / n) for lbl in (set(a) | set(b)))
    if p_e == 1.0:
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    updated = [dict(r) for r in rows]
    by_tid = {r["trajectory_id"]: r for r in updated}
    peer_map = {p["trajectory_id"]: p["audit_label"] for p in peer}
    peer_tids = [p["trajectory_id"] for p in peer if p["trajectory_id"] in by_tid]

    kappa = cohen_kappa(
        [by_tid[tid]["audit_label"] for tid in peer_tids],
        [peer_map[tid] for tid in peer_tids],
    )

    adj: list[dict] = []
    for tid in peer_tids:
        r = by_tid[tid]
        prim = r["audit_label"]
        pl = peer_map[tid]
        if prim == pl:
            final, rule = prim, "agree"
        elif prim == "Ambiguous-Instruction" or pl == "Ambiguous-Instruction":
            final, rule = "Ambiguous-Instruction", "ambiguity-wins"
            r["audit_label"] = final
            r["action"] = "Exclude"
            r["evidence_note"] = f"adjudicated: expert unsure; {r['evidence_note']}"
        else:
            final, rule = prim, "evidence-wins"
        adj.append({
            "trajectory_id": tid,
            "primary_label": prim,
            "peer_label": pl,
            "final_label": final,
            "rule": rule,
        })
    return updated, adj, kappa


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("action") == "Exclude":
            by_task[r["task_id"]].append(r)
    out: list[dict] = []
    for tid in sorted(by_task):
        trows = by_task[tid]
        reason = "Ambiguous-Instruction" if any(r["audit_label"] == "Ambiguous-Instruction" for r in trows) else "Checker-Bug"
        out.append({
            "id": tid,
            "reason": reason,
            "trajectories": sorted(r["trajectory_id"] for r in trows),
        })
    return out


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text())
    return data["task_ids"] if isinstance(data, dict) else data
