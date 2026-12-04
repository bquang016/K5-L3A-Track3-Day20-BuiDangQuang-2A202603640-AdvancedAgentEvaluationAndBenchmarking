# Report C-M1 — BuiDangQuang-2A202603640

Frozen at `2026-12-04T11:53:34+07:00` · benchmark `tau2-bench-retail` @ `7c1e4b9a2f05` · harness `dac13471cfe4` (git, dirty=False)

## 0. Pre-flight
- Benchmark pin verified: **True** (tree `f41886b8be0205b2…`)
- Harness matches instructor release `3f9d2c61b8a0`: **True**
- Dependencies match requirements.lock: **True** (Python 3.13.2)
- Slice checksums: retail_dev_task_ids.json=True, bfcl_fallback_task_ids.json=True, reference_score.json=True
- Pilot (3 tasks, n=1, cap $2): problems = none
- Fallback to BFCL multi-turn: **False** — Longest failure streak is 12.0 min (<= 15.0 min) and spend $0.00 <= $15.00.

## 1. Audit of the 60-trajectory calibration slice (Gate 1)
| audit_label | count | share |
|---|---|---|
| Valid | 38 | 0.6333 |
| Ambiguous-Instruction | 6 | 0.1 |
| Checker-Bug | 7 | 0.1167 |
| Simulator-Drift | 5 | 0.0833 |
| Env-Flake | 4 | 0.0667 |

Double audit (6 trajectories = 10 %): Cohen's κ = **0.3571**

| trajectory_id | primary_label | peer_label | final_label | rule |
|---|---|---|---|---|
| traj_010 | Valid | Ambiguous-Instruction | Ambiguous-Instruction | ambiguity-wins |
| traj_024 | Simulator-Drift | Simulator-Drift | Simulator-Drift | agree |
| traj_029 | Env-Flake | Simulator-Drift | Env-Flake | evidence-wins |
| traj_035 | Valid | Valid | Valid | agree |
| traj_040 | Ambiguous-Instruction | Ambiguous-Instruction | Ambiguous-Instruction | agree |
| traj_058 | Checker-Bug | Valid | Checker-Bug | evidence-wins |

Exclusion log (task level):

| id | reason | trajectories |
|---|---|---|
| retail_000 | Ambiguous-Instruction | traj_008 traj_040 traj_049 |
| retail_006 | Checker-Bug | traj_027 traj_032 |
| retail_007 | Ambiguous-Instruction | traj_010 |
| retail_011 | Ambiguous-Instruction | traj_033 traj_048 |
| retail_031 | Checker-Bug | traj_038 traj_046 traj_056 |

> TEAM NOTE: explain one Checker-Bug and one Simulator-Drift case in your own words (quote the trajectory).

- **Checker-Bug (`traj_038` / `retail_031`):** Golden answer của task `retail_031` gọi `return_delivered_order_items` nhưng vi phạm luật **R3** (hoàn tiền không về phương thức thanh toán gốc hoặc gift card của user), khiến cả đánh giá chuẩn và legacy checker bị sai lệch (`strict_status=fail` trong khi `raw_status=pass`). Vì lỗi nằm ở golden answer, task `retail_031` bị `Exclude` khỏi dev slice sạch.
- **Simulator-Drift (`traj_051` / `retail_008`):** Ngay ở turn đầu tiên (`[0] user`), user simulator phá vỡ vai diễn và kết thúc hội thoại ngay lập tức: *"As an AI language model, I don't have personal orders or an address to share. ###STOP###"*. Vì task gốc yêu cầu từ chối hủy đơn nên không có ghi DB nào được kỳ vọng, khiến legacy checker v0.2.4 chấm nhầm `pass` (`observed_hash == expected_hash`).

## 2. OFAT gap attribution (Gate 2)
| run | harness | simulator | model | trials | passes | pass_1 | delta_passes | delta_pass_1 | attribution |
|---|---|---|---|---|---|---|---|---|---|
| Run 0 (Local) | team | local | team | 100 | 43 | 0.43 |  |  |  |
| Run 1 | ref | local | team | 100 | 67 | 0.67 | 24 | 0.24 | Δ_Harness |
| Run 2 | ref | ref | team | 100 | 74 | 0.74 | 7 | 0.07 | Δ_Simulator |
| Run 3 (Ref) | ref | ref | ref | 100 | 90 | 0.9 | 16 | 0.16 | Δ_Model |
| Gap (Run 3 - Run 0) |  |  |  |  |  |  | 47 | 0.47 |  |
| Reference (GV) |  |  |  | 100 | 90 | 0.9 |  |  |  |
| Replication residual (Ref - Run 3) |  |  |  |  |  |  | 0 | 0.0 |  |

![waterfall](reports/waterfall_gap.png)

On the 100-trial slice, Run 0 (Local) achieves pass^1 = 0.4300 while Run 3 (Ref) reaches pass^1 = 0.9000, a total gap of +47.00 pp (+47 passes). Decomposing one factor at a time gives: Δ_Harness = +24.00 pp (+24 passes, 51.1% of gap), Δ_Simulator = +7.00 pp (+7 passes, 14.9% of gap), Δ_Model = +16.00 pp (+16 passes, 34.0% of gap). Because Harness accounts for the largest shift (+24.00 pp), fixing Harness is priority #1. The replication residual against the GV reference (0.9000) is +0.00 pp (+0 passes).

## 3. Dev baseline (Gate 3)
Metadata: domain/SHA = `tau2-bench-retail`/`7c1e4b9a2f05`, N = 45, k = 4, n = 4, simulator = `usersim-ref-2026-08-20`, config = {'harness': 'team', 'simulator': 'ref', 'model': 'team'}

| metric | value | 95% CI |
|---|---|---|
| pass^1 | 0.4722 | Wilson [0.4006, 0.545] |
| pass^4 | 0.3333 | bootstrap [0.2, 0.4667] |

pass^j curve: j=1: 0.472, j=2: 0.415, j=3: 0.372, j=4: 0.333

| unit economics | value |
|---|---|
| attempts (incl. retries) / trials / solved | 190 / 180 / 85 |
| target-agent cost, all attempts (USD) | 1.3636 |
| **cost per solved task (USD)** | 0.0160 |
| **latency per solved task (s)** | 25.89 |
| P50 / P95 latency of solved trials (s) | 12.62 / 19.39 |
| eval overhead — user simulator (USD) | 1.0714 |

### 5-bucket failure breakdown
| rank | bucket | count | share | leverage | priority_score |
|---|---|---|---|---|---|
| 1 | Harness / Infra Error | 70 | 0.7368 | 0.9 | 0.6631 |
| 2 | Tool Schema / Arg Error | 9 | 0.0947 | 0.7 | 0.0663 |
| 3 | Policy / Reasoning Violation | 7 | 0.0737 | 0.6 | 0.0442 |
| 4 | Context / State Tracking Loss | 8 | 0.0842 | 0.4 | 0.0337 |
| 5 | Simulator / Ambiguity Breakdown | 1 | 0.0105 | 0.2 | 0.0021 |
| 6 | Other | 0 | 0.0 | 0.0 | 0.0 |

'Other' share = 0.0% (gate: ≤ 15 %). Top-2 for sprint N21: **Harness / Infra Error**, **Tool Schema / Arg Error**.

> TEAM NOTE: for each of the top-2 buckets, describe the concrete fix you will ship in N21 and the metric you expect to move.

1. **Harness / Infra Error (70/95 ca lỗi, 73.68%, priority_score = 0.6631):**
   - *Sửa cụ thể trong N21:* Bỏ/nới giới hạn cắt ngắn output tool (`[truncated by harness]`), bổ sung retry với exponential backoff + jitter cho lỗi `429`/`TimeoutError`, và kiểm tra lại giới hạn `max_turns` / vòng lặp gọi tool trong harness.
   - *Metric kỳ vọng cải thiện:* Tăng mạnh `pass^1` (từ `0.4722`) và `pass^4` (từ `0.3333`), đồng thời giảm `latency_per_solved_task_sec` và `cost_per_solved_task_usd` do giảm số lần retry/lỗi giữa chừng.
2. **Tool Schema / Arg Error (9/95 ca lỗi, 9.47%, priority_score = 0.0663):**
   - *Sửa cụ thể trong N21:* Chuẩn hóa JSON schema và mô tả tham số (đặc biệt định dạng `item_id` 10 chữ số, cấu trúc `address` đủ key) trong system prompt / tool definitions, kèm bước validate tham số trước khi gọi write tool.
   - *Metric kỳ vọng cải thiện:* Giảm trực tiếp tỷ lệ lỗi `Tool Schema / Arg Error` về gần 0%, nâng `pass^1` và `pass^4` và giảm số lượt gọi tool dư thừa (giảm token cost mỗi task giải được).

## 4. Frozen manifest (Gate 4)
- target model `acme-agent-8b-2026-10-01`, simulator `usersim-ref-2026-08-20`
- system prompt sha256 `d86a2784c728a8b6…`
- protocol k=4, n=4, hard budget cap N21–N23 = **$27.40**
